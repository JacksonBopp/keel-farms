import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import {
  addWeekPlanStop,
  approveWeekPlan,
  fetchAccountRecommendations,
  fetchPlanReview,
  fetchPlanWeeks,
  fetchProspectsOnTheWay,
  fetchReps,
  fetchWeekSetup,
  fetchWeekSuggestion,
  openWeekPlan,
  removeWeekPlanStop,
  reopenWeekPlan,
  reoptimizeWeekPlan,
  resetWeekPlan,
  restoreWeekPlanStop,
  saveAccountLocation,
  setAccountStatus,
  setRepWorkDay,
  updateWeekPlanStop,
} from '../api'
import { downloadCsv } from '../csv'
import { leafletMock } from '../test/leafletMock'
import type {
  OnTheWayProspect,
  PlanDay,
  PlanReview,
  PlanStop,
  PlanWeek,
  SuggestedStop,
  UnscheduledAccount,
  WeekPlan,
  WeekSetup,
  WeekSuggestion,
} from '../types'
import { WeekPlanView } from './WeekPlanView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))
vi.mock('../api')
vi.mock('../csv')

const mockedOpenWeekPlan = vi.mocked(openWeekPlan)
const mockedFetchPlanWeeks = vi.mocked(fetchPlanWeeks)
const mockedFetchSuggestion = vi.mocked(fetchWeekSuggestion)
const mockedFetchReps = vi.mocked(fetchReps)
const mockedFetchAccounts = vi.mocked(fetchAccountRecommendations)
const mockedAddStop = vi.mocked(addWeekPlanStop)
const mockedUpdateStop = vi.mocked(updateWeekPlanStop)
const mockedRemoveStop = vi.mocked(removeWeekPlanStop)
const mockedRestoreStop = vi.mocked(restoreWeekPlanStop)
const mockedApprove = vi.mocked(approveWeekPlan)
const mockedReopen = vi.mocked(reopenWeekPlan)
const mockedReoptimize = vi.mocked(reoptimizeWeekPlan)
const mockedReset = vi.mocked(resetWeekPlan)
const mockedDownloadCsv = vi.mocked(downloadCsv)
const mockedOnTheWay = vi.mocked(fetchProspectsOnTheWay)
const mockedReview = vi.mocked(fetchPlanReview)

function planReview(overrides: Partial<PlanReview> = {}): PlanReview {
  return {
    plan_id: 1,
    week_start: '2026-10-05',
    week_end: '2026-10-11',
    status: 'approved',
    data_through: '2026-10-02',
    coverage: 'none',
    by_rep: [],
    overall: { planned: 0, visited: 0, completion: null, off_plan_visits: 0, sales_logged: 0 },
    not_visited: [],
    ...overrides,
  }
}

function stop(overrides: Partial<PlanStop>): PlanStop {
  return {
    stop_id: 10,
    account_id: 1,
    account_name: 'Alpha Vineyard',
    city: 'Plant City',
    street_address: null,
    latitude: 28.1,
    longitude: -82.2,
    stop_order: 1,
    day: 1,
    day_date: '2026-10-05',
    day_label: 'Mon Oct 5',
    day_stop_order: 1,
    locked: false,
    manually_added: false,
    distance_from_previous_miles: 4.2,
    due_date: '2026-10-07',
    reason: 'Coming due in 2 days.',
    avg_sale_per_stop: 150,
    visited_this_week: false,
    no_longer_due: false,
    ...overrides,
  }
}

function suggestedStop(overrides: Partial<SuggestedStop>): SuggestedStop {
  return {
    account_id: 1,
    account_name: 'Suggested Alpha',
    city: 'Plant City',
    latitude: 28.1,
    longitude: -82.2,
    stop_order: 1,
    day: 1,
    day_date: '2026-10-05',
    day_label: 'Mon Oct 5',
    day_stop_order: 1,
    distance_from_previous_miles: 3.1,
    due_date: '2026-10-07',
    reason: 'Coming due in 2 days.',
    avg_sale_per_stop: 150,
    ...overrides,
  }
}

// The per-day summaries the backend sends alongside the stops, worked out
// from the stops so a test only has to describe its routes.
function daysFrom(
  routes: Record<string, SuggestedStop[]>,
  dayOverrides: Partial<PlanDay> = {},
): Record<string, PlanDay[]> {
  return Object.fromEntries(
    Object.entries(routes).map(([rep, stops]) => {
      const byDay = new Map<string | null, SuggestedStop[]>()
      for (const s of stops) byDay.set(s.day_date, [...(byDay.get(s.day_date) ?? []), s])
      const days = [...byDay.entries()].map(([dayDate, dayStops], index) => ({
        day: index + 1,
        day_date: dayDate,
        day_label: dayStops[0].day_label,
        stops: dayStops.length,
        miles: Math.round(dayStops.reduce((total, s) => total + s.distance_from_previous_miles, 0) * 10) / 10,
        est_revenue: dayStops.reduce((total, s) => total + (s.avg_sale_per_stop ?? 0), 0),
        usual_max_stops: 10,
        is_usual_work_day: true,
        route_geometry: null,
        ...dayOverrides,
      }))
      return [rep, days]
    }),
  )
}

const UNCHANGED = { added: 0, removed: 0, moved: 0 }
const EDITED = { added: 1, removed: 0, moved: 0 }

function weekPlan(overrides: Partial<WeekPlan> = {}): WeekPlan {
  const plan: Omit<WeekPlan, 'days_by_rep'> = {
    id: 1,
    week_start: '2026-10-05',
    week_end: '2026-10-11',
    as_of: '2026-10-05',
    status: 'draft',
    is_current: true,
    is_past: false,
    editable: true,
    created_at: '2026-10-05T09:00:00',
    updated_at: '2026-10-05T09:00:00',
    approved_at: null,
    routes: {
      'Rep A': [stop({})],
      'Rep B': [stop({ stop_id: 11, account_id: 2, account_name: 'Beta Farm', city: 'Dover' })],
    },
    route_geometry: { 'Rep A': null, 'Rep B': null },
    totals: {
      by_rep: {
        'Rep A': { stops: 1, miles: 4.2, est_revenue: 150 },
        'Rep B': { stops: 1, miles: 4.2, est_revenue: 150 },
      },
      overall: { stops: 2, miles: 8.4, est_revenue: 300 },
    },
    changes: UNCHANGED,
    removed_stops: [],
    newly_due: [],
    ...overrides,
  }
  return { ...plan, days_by_rep: overrides.days_by_rep ?? daysFrom(plan.routes) }
}

function weekSuggestion(overrides: Partial<WeekSuggestion> = {}): WeekSuggestion {
  const suggestion: Omit<WeekSuggestion, 'days_by_rep'> = {
    week_start: '2026-10-05',
    week_end: '2026-10-11',
    routes: {
      'Rep A': [suggestedStop({})],
      'Rep B': [suggestedStop({ account_id: 2, account_name: 'Suggested Beta', city: 'Dover' })],
    },
    route_geometry: { 'Rep A': null, 'Rep B': null },
    totals: {
      by_rep: {
        'Rep A': { stops: 1, miles: 3.1, est_revenue: 150 },
        'Rep B': { stops: 1, miles: 3.1, est_revenue: 150 },
      },
      overall: { stops: 2, miles: 6.2, est_revenue: 300 },
    },
    ...overrides,
  }
  return { ...suggestion, days_by_rep: overrides.days_by_rep ?? daysFrom(suggestion.routes) }
}

const WEEKS: PlanWeek[] = [
  { week_start: '2026-10-05', week_end: '2026-10-11', plan_id: 1, status: 'draft', is_current: true, is_past: false },
  { week_start: '2026-10-12', week_end: '2026-10-18', plan_id: null, status: null, is_current: false, is_past: false },
  { week_start: '2026-10-19', week_end: '2026-10-25', plan_id: null, status: null, is_current: false, is_past: false },
]

const WEEK_DAYS = ['2026-10-05', '2026-10-06', '2026-10-07', '2026-10-08', '2026-10-09', '2026-10-10']

function weekSetup(overrides: { tuesdayOff?: boolean } = {}): WeekSetup {
  return {
    week_start: '2026-10-05',
    reps: [
      {
        rep_id: 7,
        rep_name: 'Grid Rep',
        stops_per_day: 10,
        capacity: overrides.tuesdayOff ? 40 : 50,
        days_estimated: true,
        stops_estimated: true,
        description: 'Works Mon/Tue/Wed/Thu/Fri this week, up to 10 stops a day.',
        days: WEEK_DAYS.map((day, i) => ({
          day_date: day,
          working: i < 5 && !(overrides.tuesdayOff && i === 1),
          start: '08:00',
          end: '17:00',
          source: overrides.tuesdayOff && i === 1 ? 'day_off' : i < 5 ? 'estimated' : null,
        })),
      },
    ],
  }
}

beforeEach(() => {
  mockedFetchReps.mockResolvedValue([])
  vi.mocked(fetchWeekSetup).mockResolvedValue({ week_start: '2026-10-05', reps: [] })
  mockedFetchPlanWeeks.mockResolvedValue(WEEKS)
  mockedFetchAccounts.mockResolvedValue([])
  mockedFetchSuggestion.mockResolvedValue(weekSuggestion())
  mockedReview.mockResolvedValue(planReview())
})

afterEach(() => {
  vi.clearAllMocks()
})

/** Renders a week whose plan shows first (edited unless overridden). */
async function renderPlanFirst(overrides: Partial<WeekPlan> = {}) {
  mockedOpenWeekPlan.mockResolvedValue(weekPlan({ changes: EDITED, ...overrides }))
  render(<WeekPlanView />)
  await screen.findByText('Alpha Vineyard')
}

describe('WeekPlanView', () => {
  describe('which view a week opens on', () => {
    it('opens an unedited week on its suggested route, with only Edit and Export', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)

      expect(await screen.findByText('Suggested Alpha')).toBeInTheDocument()
      expect(screen.queryByText('Alpha Vineyard')).not.toBeInTheDocument()
      expect(mockedOpenWeekPlan).toHaveBeenCalledWith(undefined)
      expect(mockedFetchSuggestion).toHaveBeenCalledWith('2026-10-05')
      expect(screen.getByText('Suggested')).toBeInTheDocument()
      expect(screen.getByText(/recalculated from the latest visits, not saved/i)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /^edit$/i })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /export csv/i })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /re-optimize/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /show suggested/i })).not.toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it('opens an edited week on its plan, with Edit, Show suggested and Export', async () => {
      await renderPlanFirst()

      expect(screen.queryByText('Suggested Alpha')).not.toBeInTheDocument()
      expect(screen.getByText('Edited')).toBeInTheDocument()
      expect(screen.getByText(/1 added vs\. the suggestion/)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /^edit$/i })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /show suggested/i })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /export csv/i })).toBeInTheDocument()
    })

    it('treats a locked stop as an edit', async () => {
      await renderPlanFirst({ changes: UNCHANGED, routes: { 'Rep A': [stop({ locked: true })] } })

      expect(screen.getByText('Locked:')).toBeInTheDocument()
    })

    it('opens an approved week on its plan, with Reopen and Show suggested but no Edit', async () => {
      await renderPlanFirst({ changes: UNCHANGED, status: 'approved', editable: false })

      expect(screen.getByText('Approved ✓')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /reopen for editing/i })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /show suggested/i })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
    })

    it('shows a past week read-only, with export only and no suggestion', async () => {
      await renderPlanFirst({
        changes: UNCHANGED,
        week_start: '2026-09-28',
        week_end: '2026-10-04',
        is_current: false,
        is_past: true,
        editable: false,
      })

      expect(mockedFetchSuggestion).not.toHaveBeenCalled()
      expect(screen.getByText(/this week is over/i)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /show suggested/i })).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /export csv/i })).toBeEnabled()
    })

    it('switches an edited plan to its suggestion and back', async () => {
      await renderPlanFirst()

      await userEvent.click(screen.getByRole('button', { name: /show suggested/i }))
      expect(screen.getByText('Suggested Alpha')).toBeInTheDocument()
      expect(screen.queryByText('Alpha Vineyard')).not.toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: /back to plan/i }))
      expect(screen.getByText('Alpha Vineyard')).toBeInTheDocument()
    })
  })

  describe('week picker', () => {
    it("moves to the next week and back, loading that week's suggestion", async () => {
      mockedOpenWeekPlan.mockResolvedValueOnce(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')
      expect(screen.getByRole('button', { name: /^previous$/i })).toBeDisabled()

      mockedOpenWeekPlan.mockResolvedValueOnce(
        weekPlan({ id: 2, week_start: '2026-10-12', week_end: '2026-10-18', is_current: false }),
      )
      mockedFetchSuggestion.mockResolvedValueOnce(
        weekSuggestion({ week_start: '2026-10-12', routes: { 'Rep A': [suggestedStop({ account_name: 'Gamma Store' })] } }),
      )
      await userEvent.click(screen.getByRole('button', { name: /^next$/i }))

      expect(await screen.findByText('Gamma Store')).toBeInTheDocument()
      expect(mockedOpenWeekPlan).toHaveBeenLastCalledWith('2026-10-12')
      expect(mockedFetchSuggestion).toHaveBeenLastCalledWith('2026-10-12')
      expect(screen.getByText('Next week')).toBeInTheDocument()

      mockedOpenWeekPlan.mockResolvedValueOnce(weekPlan())
      await userEvent.click(screen.getByRole('button', { name: /^this week$/i }))
      expect(await screen.findByText('Suggested Alpha')).toBeInTheDocument()
      expect(mockedOpenWeekPlan).toHaveBeenLastCalledWith(undefined)
    })

    it('stops at the last plannable week', async () => {
      mockedOpenWeekPlan.mockResolvedValue(
        weekPlan({ id: 3, week_start: '2026-10-19', week_end: '2026-10-25', is_current: false }),
      )
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      expect(screen.getByRole('button', { name: /^next$/i })).toBeDisabled()
    })

    it('filters route cards by the rep pill', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      expect(screen.getByRole('button', { name: 'All Reps' })).toHaveAttribute('aria-pressed', 'true')
      expect(screen.getByRole('button', { name: 'Rep B' })).toHaveAttribute('aria-pressed', 'false')
      await userEvent.click(screen.getByRole('button', { name: 'Rep B' }))

      expect(screen.queryByText('Suggested Alpha')).not.toBeInTheDocument()
      expect(screen.getByText('Suggested Beta')).toBeInTheDocument()
      // WCAG 4.1.2: the picked pill says so, not just its colour.
      expect(screen.getByRole('button', { name: 'Rep B' })).toHaveAttribute('aria-pressed', 'true')
      expect(screen.getByRole('button', { name: 'All Reps' })).toHaveAttribute('aria-pressed', 'false')
      for (const pill of within(screen.getByRole('group', { name: 'Day' })).getAllByRole('button')) {
        expect(pill).toHaveAttribute('aria-pressed')
      }
    })
  })

  describe('plan details', () => {
    it('shows totals and when it was last edited', async () => {
      await renderPlanFirst({ changes: { added: 1, removed: 2, moved: 0 } })

      expect(screen.getByText('8.4')).toBeInTheDocument()
      expect(screen.getByText('$300')).toBeInTheDocument()
      expect(screen.getByText(/1 added · 2 removed vs\. the suggestion/)).toBeInTheDocument()
      expect(screen.getByText(/last edited/i)).toBeInTheDocument()
    })

    it('flags visited, no-longer-due, and newly due accounts', async () => {
      await renderPlanFirst({
        routes: {
          'Rep A': [
            stop({ visited_this_week: true }),
            stop({ stop_id: 12, account_id: 3, account_name: 'Delta Bar', no_longer_due: true, stop_order: 2 }),
          ],
        },
        newly_due: [
          {
            account_id: 9,
            account_name: 'Omega Market',
            city: 'Brandon',
            rep_name: 'Rep A',
            due_date: '2026-10-08',
            reason: 'Coming due in 3 days.',
          },
        ],
      })

      expect(screen.getByText(/1 stop has already been visited this week/i)).toBeInTheDocument()
      expect(screen.getByText(/1 stop is no longer due this week/i)).toBeInTheDocument()
      expect(screen.getByText(/1 account has come due but isn't in this plan/i)).toBeInTheDocument()
      expect(screen.getByText('Omega Market')).toBeInTheDocument()
      expect(screen.getByText('Visited ✓')).toBeInTheDocument()
      expect(screen.getByText('No longer due')).toBeInTheDocument()
    })

    it('marks added stops and labels due dates', async () => {
      await renderPlanFirst({
        routes: {
          'Rep A': [
            stop({ due_date: '2026-09-30' }),
            stop({ stop_id: 12, account_id: 3, account_name: 'Delta Bar', manually_added: true, stop_order: 2 }),
          ],
        },
      })

      expect(screen.getByText('Added')).toBeInTheDocument()
      expect(screen.getByText(/· Overdue/)).toBeInTheDocument()
      expect(screen.getByText(/· Due Wed/)).toBeInTheDocument()
    })

    it('draws one route line per rep on the map', async () => {
      leafletMock.reset()
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      await waitFor(() => expect(leafletMock.polylineCalls).toHaveLength(2))
    })
  })

  describe('editing', () => {
    it("rebuilds an unedited plan from the suggestion shown, then edits it", async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      mockedReset.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

      expect(mockedReset).toHaveBeenCalledWith(1)
      expect(await screen.findByText('Alpha Vineyard')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /remove alpha vineyard/i })).toBeInTheDocument()
      for (const name of [/re-optimize/i, /reset to suggested/i, /approve/i, /^done$/i]) {
        expect(screen.getByRole('button', { name })).toBeInTheDocument()
      }
      expect(screen.queryByRole('button', { name: /export csv/i })).not.toBeInTheDocument()
    })

    it("edits an already-edited plan as it is, and Done leaves it showing", async () => {
      await renderPlanFirst()

      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      expect(mockedReset).not.toHaveBeenCalled()
      expect(screen.getByRole('button', { name: /remove alpha vineyard/i })).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: /^done$/i }))
      expect(screen.getByText('Alpha Vineyard')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /remove alpha vineyard/i })).not.toBeInTheDocument()
    })

    it('returns to the suggestion after Done if nothing was changed', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      mockedReset.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      await screen.findByText('Alpha Vineyard')
      await userEvent.click(screen.getByRole('button', { name: /^done$/i }))

      expect(screen.getByText('Suggested Alpha')).toBeInTheDocument()
    })

    it('locks a stop and shows the updated plan', async () => {
      await renderPlanFirst()
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockResolvedValue(weekPlan({ changes: EDITED, routes: { 'Rep A': [stop({ locked: true })] } }))

      await userEvent.click(screen.getAllByRole('button', { name: /^lock$/i })[0])

      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { locked: true })
      expect(await screen.findByText('Locked:')).toBeInTheDocument()
      // A locked stop can't be moved or removed until it's unlocked.
      expect(screen.getByRole('button', { name: /remove alpha vineyard/i })).toBeDisabled()
      expect(screen.getByRole('combobox', { name: /move alpha vineyard to another day/i })).toBeDisabled()
      expect(screen.getByRole('button', { name: /^unlock$/i })).toBeEnabled()
    })

    it('labels a stop as a delivery (S-4.10)', async () => {
      await renderPlanFirst()
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Activity for Alpha Vineyard' }), 'delivery')

      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { activity_type: 'delivery' })
    })

    it('shows a labeled stop on screen and in the export', async () => {
      await renderPlanFirst({ routes: { 'Rep A': [stop({ activity_type: 'brand_ambassador' })] } })

      expect(screen.getByText('Brand ambassador')).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))
      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        expect.any(String),
        [expect.objectContaining({ account_name: 'Alpha Vineyard', activity: 'Brand ambassador' })],
        expect.arrayContaining([{ key: 'activity', header: 'Activity' }]),
      )
    })

    it('moves a stop down one position', async () => {
      await renderPlanFirst({
        routes: {
          'Rep A': [stop({}), stop({ stop_id: 12, account_id: 3, account_name: 'Delta Bar', stop_order: 2 })],
        },
      })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      expect(screen.getByRole('button', { name: /move alpha vineyard up/i })).toBeDisabled()
      await userEvent.click(screen.getByRole('button', { name: /move alpha vineyard down/i }))

      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { position: 2 })
    })

    it('needs a second click to remove a stop', async () => {
      await renderPlanFirst()
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedRemoveStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.click(screen.getByRole('button', { name: /remove alpha vineyard/i }))
      expect(mockedRemoveStop).not.toHaveBeenCalled()
      await userEvent.click(screen.getByRole('button', { name: /remove alpha vineyard/i }))

      expect(mockedRemoveStop).toHaveBeenCalledWith(1, 10)
    })

    it('restores a removed stop', async () => {
      await renderPlanFirst({
        changes: { added: 0, removed: 1, moved: 0 },
        removed_stops: [
          { stop_id: 30, account_id: 5, account_name: 'Removed Co', city: 'Dover', rep_name: 'Rep A', manually_added: false },
        ],
      })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedRestoreStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      expect(screen.getByText('Removed stops')).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: /restore/i }))

      expect(mockedRestoreStop).toHaveBeenCalledWith(1, 30)
    })

    it('adds a stop to a rep from the dropdown', async () => {
      mockedFetchReps.mockResolvedValue([
        { id: 7, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null },
      ] as never)
      mockedFetchAccounts.mockResolvedValue([
        { account_id: 1, account_name: 'Alpha Vineyard', city: 'Plant City', latitude: 28.1, longitude: -82.2 },
        { account_id: 8, account_name: 'New Account', city: 'Brandon', latitude: 28.0, longitude: -82.3 },
      ] as never)
      await renderPlanFirst({ routes: { 'Rep A': [stop({})] } })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedAddStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      // Already in the plan, so not offered again.
      expect(screen.queryByRole('option', { name: /alpha vineyard/i })).not.toBeInTheDocument()
      await userEvent.selectOptions(screen.getByRole('combobox', { name: /account to add/i }), '8')
      await userEvent.click(screen.getByRole('button', { name: /add stop/i }))

      expect(mockedAddStop).toHaveBeenCalledWith(1, { rep_id: 7, account_id: 8 })
    })

    it('shows an error if a change fails to save', async () => {
      await renderPlanFirst()
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockRejectedValue(new Error('Plan is approved and can no longer be edited.'))

      await userEvent.click(screen.getAllByRole('button', { name: /^lock$/i })[0])

      expect(await screen.findByText(/couldn't save that change/i)).toBeInTheDocument()
    })
  })

  describe('plan actions (in edit mode)', () => {
    async function renderEditing() {
      await renderPlanFirst()
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    }

    it('approves after a confirming second click, then offers Reopen instead of Edit', async () => {
      await renderEditing()
      mockedApprove.mockResolvedValue(weekPlan({ changes: EDITED, status: 'approved', editable: false }))
      mockedFetchPlanWeeks.mockResolvedValue([{ ...WEEKS[0], status: 'approved' }, ...WEEKS.slice(1)])

      await userEvent.click(screen.getByRole('button', { name: /approve/i }))
      expect(mockedApprove).not.toHaveBeenCalled()
      await userEvent.click(screen.getByRole('button', { name: /confirm approve/i }))

      expect(mockedApprove).toHaveBeenCalledWith(1)
      expect(await screen.findByText('Approved ✓')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /re-optimize/i })).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /reopen for editing/i })).toBeInTheDocument()
      // The week picker's status refreshes too.
      expect(mockedFetchPlanWeeks).toHaveBeenCalledTimes(2)
    })

    it('reopens an approved plan back to draft', async () => {
      await renderPlanFirst({ status: 'approved', editable: false })
      mockedReopen.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.click(screen.getByRole('button', { name: /reopen for editing/i }))

      expect(mockedReopen).toHaveBeenCalledWith(1)
      expect(await screen.findByText('Edited')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /^edit$/i })).toBeInTheDocument()
    })

    it('re-optimizes and resets only after confirming', async () => {
      await renderEditing()
      mockedReoptimize.mockResolvedValue(weekPlan({ changes: EDITED }))
      mockedReset.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.click(screen.getByRole('button', { name: /re-optimize/i }))
      await userEvent.click(screen.getByRole('button', { name: /confirm re-optimize/i }))
      expect(mockedReoptimize).toHaveBeenCalledWith(1)

      await userEvent.click(screen.getByRole('button', { name: /reset to suggested/i }))
      expect(mockedReset).not.toHaveBeenCalled()
      await userEvent.click(screen.getByRole('button', { name: /confirm reset/i }))
      expect(mockedReset).toHaveBeenCalledWith(1)
    })
  })

  describe('road routing unavailable (S-N3.1)', () => {
    it('says a suggestion uses straight-line distances, and so does its export', async () => {
      mockedFetchSuggestion.mockResolvedValue(weekSuggestion({ distances: 'straight_line' }))
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)

      expect(
        await screen.findByText(/Road routing is unavailable, so miles and stop order use straight-line distances/),
      ).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))
      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(Array),
        expect.arrayContaining([
          { key: 'distance_from_previous_miles', header: 'Distance from Previous (straight-line mi)' },
        ]),
      )
      await expectNoA11yViolations()
    })

    it("says when a plan's stop order was worked out without roads, even once roads are back", async () => {
      await renderPlanFirst({ distances: 'road', stop_order_distances: 'straight_line' })

      expect(screen.getByText(/stop order was worked out with straight-line distances/)).toHaveTextContent(
        'Re-optimize to use roads.',
      )
      expect(screen.queryByText(/Road routing is unavailable/)).not.toBeInTheDocument()
    })

    it('says nothing when the miles and order are both by road', async () => {
      await renderPlanFirst({ distances: 'road', stop_order_distances: 'road' })
      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))

      expect(screen.queryByText(/straight-line distances/)).not.toBeInTheDocument()
      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(Array),
        expect.arrayContaining([{ key: 'distance_from_previous_miles', header: 'Distance from Previous (mi)' }]),
      )
    })
  })

  describe('export', () => {
    it('exports the suggested route when that is what is showing', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))

      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        'keel-farms-suggested-route-2026-10-05.csv',
        expect.arrayContaining([expect.objectContaining({ rep: 'Rep A', account_name: 'Suggested Alpha' })]),
        expect.any(Array),
      )
    })

    it("exports each stop's street address and ZIP", async () => {
      await renderPlanFirst({ routes: { 'Rep A': [stop({ street_address: '1 Example St', zip_code: '33563' })] } })

      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))

      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        expect.any(String),
        [expect.objectContaining({ account_name: 'Alpha Vineyard', address: '1 Example St', city: 'Plant City', zip_code: '33563' })],
        expect.arrayContaining([
          { key: 'address', header: 'Address' },
          { key: 'zip_code', header: 'ZIP' },
        ]),
      )
    })

    it('exports the plan when that is what is showing', async () => {
      await renderPlanFirst()

      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))

      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        'keel-farms-plan-2026-10-05.csv',
        expect.arrayContaining([expect.objectContaining({ rep: 'Rep A', account_name: 'Alpha Vineyard' })]),
        expect.any(Array),
      )
    })
  })

  describe('daily routes', () => {
    // Rep A drives Monday (Alpha) and Tuesday (Delta); Rep B only Monday.
    const TUESDAY = { day: 2, day_date: '2026-10-06', day_label: 'Tue Oct 6' }
    const twoDayRoutes = {
      'Rep A': [
        stop({}),
        stop({ stop_id: 12, account_id: 3, account_name: 'Delta Bar', stop_order: 2, ...TUESDAY }),
      ],
      'Rep B': [stop({ stop_id: 11, account_id: 2, account_name: 'Beta Farm', city: 'Dover' })],
    }

    it('lists each rep\'s stops under the day they are driven, with that day\'s totals', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })

      const tuesday = screen.getByRole('region', { name: 'Rep A, Tue Oct 6' })
      expect(within(tuesday).getByRole('heading', { name: /tue oct 6/i })).toBeInTheDocument()
      expect(within(tuesday).getByText('Delta Bar')).toBeInTheDocument()
      expect(within(tuesday).queryByText('Alpha Vineyard')).not.toBeInTheDocument()
      expect(within(tuesday).getByText(/1 stop · 4\.2 mi · est\. \$150/)).toBeInTheDocument()

      const monday = screen.getByRole('region', { name: 'Rep A, Mon Oct 5' })
      expect(within(monday).getByText('Alpha Vineyard')).toBeInTheDocument()
    })

    it('narrows the page to one day from the day pills', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })

      await userEvent.click(screen.getByRole('button', { name: 'Tue Oct 6' }))

      expect(screen.getByText('Delta Bar')).toBeInTheDocument()
      expect(screen.queryByText('Alpha Vineyard')).not.toBeInTheDocument()
      // Rep B is not driving on Tuesday, so that card drops out too.
      expect(screen.queryByText('Beta Farm')).not.toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: 'All days' }))
      expect(screen.getByText('Alpha Vineyard')).toBeInTheDocument()
      expect(screen.getByText('Beta Farm')).toBeInTheDocument()
    })

    it('exports just the chosen day, numbered the way a driver works it', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })
      await userEvent.click(screen.getByRole('button', { name: 'Tue Oct 6' }))

      await userEvent.click(screen.getByRole('button', { name: /export csv/i }))

      expect(mockedDownloadCsv).toHaveBeenCalledWith(
        'keel-farms-plan-2026-10-06.csv',
        [expect.objectContaining({ rep: 'Rep A', day: 'Tue Oct 6', stop_order: 1, account_name: 'Delta Bar' })],
        expect.arrayContaining([{ key: 'day', header: 'Day' }]),
      )
    })

    it('moves a stop to another day from its day list', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.selectOptions(
        screen.getByRole('combobox', { name: /move alpha vineyard to another day/i }),
        'Wed Oct 7',
      )

      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { day_date: '2026-10-07' })
    })

    it('keeps Up and Down inside a day', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

      // Delta is second in the week but first (and only) on Tuesday.
      expect(screen.getByRole('button', { name: /move delta bar up/i })).toBeDisabled()
      expect(screen.getByRole('button', { name: /move delta bar down/i })).toBeDisabled()
    })

    it('adds a stop on the day the manager picks', async () => {
      mockedFetchReps.mockResolvedValue([
        { id: 7, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null },
      ] as never)
      mockedFetchAccounts.mockResolvedValue([
        { account_id: 8, account_name: 'New Account', city: 'Brandon', latitude: 28.0, longitude: -82.3 },
      ] as never)
      await renderPlanFirst({ routes: { 'Rep A': [stop({})] } })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedAddStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      await userEvent.selectOptions(screen.getByRole('combobox', { name: /account to add/i }), '8')
      await userEvent.selectOptions(screen.getByRole('combobox', { name: /day to add it on/i }), 'Thu Oct 8')
      await userEvent.click(screen.getByRole('button', { name: /add stop/i }))

      expect(mockedAddStop).toHaveBeenCalledWith(1, { rep_id: 7, account_id: 8, day_date: '2026-10-08' })
    })

    it('flags a day loaded past what the rep usually does, or on a day they are usually off', async () => {
      const routes = { 'Rep A': [stop({})] }
      await renderPlanFirst({
        routes,
        days_by_rep: daysFrom(routes, { stops: 12, usual_max_stops: 10, is_usual_work_day: false }),
      })

      expect(screen.getByText('Heavy day: usually up to 10 stops')).toBeInTheDocument()
      expect(screen.getByText("Not one of the rep's work days this week")).toBeInTheDocument()
    })

    it('flags a day the rep was marked unavailable after the plan was made', async () => {
      const routes = { 'Rep A': [stop({})] }
      await renderPlanFirst({ routes, days_by_rep: daysFrom(routes, { rep_day_off: true }) })

      expect(screen.getByText('Rep marked unavailable: move these stops or reset')).toBeInTheDocument()
    })

    it("shows the day's hours, and flags a day an edit made run past the rep's end time (S-3.5)", async () => {
      const routes = { 'Rep A': [stop({})] }
      await renderPlanFirst({
        routes,
        days_by_rep: daysFrom(routes, { start: '8:00 am', end: '1:00 pm', back_at: '1:40 pm', runs_past_end: true }),
      })

      expect(screen.getByText(/8:00 am - back about 1:40 pm/)).toBeInTheDocument()
      expect(screen.getByText('Runs past 1:00 pm (back about 1:40 pm): move a stop or reset')).toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it("shows the day's round trip, and flags a day an edit made longer than the daily limit (S-3.6)", async () => {
      const routes = { 'Rep A': [stop({})] }
      await renderPlanFirst({
        routes,
        days_by_rep: daysFrom(routes, { loop_miles: 182.4, day_limit_miles: 160, over_day_limit: true }),
      })

      // In the day's header, and in the badge.
      expect(screen.getAllByText(/\(182.4 mi round trip\)/)).toHaveLength(2)
      expect(screen.getByText('Over 160 mi (182.4 mi round trip): move a stop or reset')).toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it('shows no overrun flag on a day that ends in time', async () => {
      const routes = { 'Rep A': [stop({})] }
      await renderPlanFirst({
        routes,
        days_by_rep: daysFrom(routes, { start: '8:00 am', end: '5:00 pm', back_at: '11:20 am', runs_past_end: false }),
      })

      expect(screen.getByText(/8:00 am - back about 11:20 am/)).toBeInTheDocument()
      expect(screen.queryByText(/Runs past/)).not.toBeInTheDocument()
      expect(screen.queryByText(/^Over \d+ mi/)).not.toBeInTheDocument()
    })

    it("shows each stop's planned arrival, and flags one an edit put outside its store's hours (S-3.11)", async () => {
      await renderPlanFirst({
        routes: {
          'Rep A': [
            stop({ arrival_time: '9:40 am', receiving_hours: '9:00 am - 2:00 pm' }),
            stop({
              stop_id: 12,
              account_id: 3,
              account_name: 'Delta Bar',
              day_stop_order: 2,
              stop_order: 2,
              arrival_time: '3:10 pm',
              receiving_hours: '9:00 am - 2:00 pm',
              restriction_broken: 'Arrives about 3:10 pm; store receives 9:00 am - 2:00 pm',
            }),
          ],
        },
      })

      expect(screen.getByText(/arrives ~9:40 am/)).toBeInTheDocument()
      expect(screen.getAllByText(/^· receives 9:00 am - 2:00 pm$/)).toHaveLength(2)
      expect(screen.getByText('Arrives about 3:10 pm; store receives 9:00 am - 2:00 pm')).toBeInTheDocument()
    })

    it('shows no flags on a normal day', async () => {
      await renderPlanFirst({ routes: twoDayRoutes })

      expect(screen.queryByText(/heavy day/i)).not.toBeInTheDocument()
      expect(screen.queryByText(/not a usual work day/i)).not.toBeInTheDocument()
    })
  })

  describe('sending a day to its rep', () => {
    const APPROVED = { changes: UNCHANGED, status: 'approved' as const, editable: false }
    const twoStops = {
      'Rep A': [
        stop({}),
        stop({ stop_id: 12, account_id: 3, account_name: 'Delta Bar', city: 'Lakeland', stop_order: 2, day_stop_order: 2, latitude: 28.05, longitude: -81.95 }),
      ],
    }

    it("copies an approved day's stops and Google Maps route for the rep", async () => {
      const user = userEvent.setup()
      await renderPlanFirst({ ...APPROVED, routes: twoStops })

      const monday = screen.getByRole('region', { name: 'Rep A, Mon Oct 5' })
      const mapLink = within(monday).getByRole('link', { name: 'Google Maps' })
      expect(mapLink).toHaveAttribute('target', '_blank')
      expect(mapLink.getAttribute('href')).toMatch(/^https:\/\/www\.google\.com\/maps\/dir\/\?api=1&/)

      await user.click(within(monday).getByRole('button', { name: 'Copy for rep: Rep A, Mon Oct 5' }))

      const copied = await navigator.clipboard.readText()
      expect(copied.split('\n').slice(0, 3)).toEqual([
        'Keel Farms route for Rep A, Mon Oct 5 (2 stops)',
        '1. Alpha Vineyard, Plant City',
        '2. Delta Bar, Lakeland',
      ])
      expect(copied).toContain(mapLink.getAttribute('href'))
      expect(within(monday).getByRole('status')).toHaveTextContent('Copied. Paste it into a text or email.')
      await expectNoA11yViolations()
    })

    it("starts each send button's name with the words it shows, for voice control (WCAG 2.5.3)", async () => {
      await renderPlanFirst({ ...APPROVED, routes: twoStops })

      const monday = screen.getByRole('region', { name: 'Rep A, Mon Oct 5' })
      const copy = within(monday).getByText('Copy for rep').closest('button')!
      expect(copy).toHaveAccessibleName('Copy for rep: Rep A, Mon Oct 5')
      // axe's label-content-name-mismatch rule can't decide this in jsdom
      // (it comes back incomplete), so check it directly.
      for (const button of within(monday).getAllByRole('button')) {
        const shown = button.textContent!.trim()
        expect(button).toHaveAccessibleName(expect.stringMatching(new RegExp(`^${shown.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`)))
      }
    })

    it('shows the message to copy by hand when the browser blocks the clipboard', async () => {
      const user = userEvent.setup()
      const blocked = vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
      // clearAllMocks doesn't undo an implementation; without this the
      // clipboard stays blocked for every later test.
      onTestFinished(() => blocked.mockRestore())
      await renderPlanFirst({ ...APPROVED, routes: twoStops })

      await user.click(screen.getByRole('button', { name: 'Copy for rep: Rep A, Mon Oct 5' }))

      const box = screen.getByRole('textbox', { name: 'Message for Rep A, Mon Oct 5' })
      expect((box as HTMLTextAreaElement).value).toMatch(/^Keel Farms route for Rep A, Mon Oct 5 \(2 stops\)\n/)
    })

    it("prints an approved week's route sheets, or one rep's day", async () => {
      const user = userEvent.setup()
      await renderPlanFirst({ ...APPROVED, routes: twoStops })

      await user.click(screen.getByRole('button', { name: 'Print route sheets' }))
      const dialog = screen.getByRole('dialog', { name: 'Print route sheets' })
      expect(within(dialog).getByRole('button', { name: 'Whole week', pressed: true })).toBeInTheDocument()
      await user.click(within(dialog).getByRole('button', { name: 'Close' }))
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: 'Print Mon Oct 5 for Rep A' }))
      const day = screen.getByRole('dialog', { name: 'Print route sheets' })
      expect(within(day).getByRole('button', { name: 'Rep A', pressed: true })).toBeInTheDocument()
      expect(within(day).getByRole('button', { name: 'Mon 5', pressed: true })).toBeInTheDocument()
      expect(within(day).getByText('1 rep · 1 page')).toBeInTheDocument()
    })

    it('keeps route sheets for approved weeks only', async () => {
      await renderPlanFirst({ routes: twoStops })

      const print = screen.getByRole('button', { name: 'Print route sheets' })
      expect(print).toBeDisabled()
      expect(print).toHaveAttribute('title', expect.stringMatching(/approve the week first/i))
      expect(screen.queryByRole('button', { name: /^print .* for /i })).not.toBeInTheDocument()
    })

    it('offers nothing to send until the week is approved', async () => {
      await renderPlanFirst({ routes: twoStops })

      expect(screen.queryByRole('button', { name: /^copy for rep/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('link', { name: /google maps/i })).not.toBeInTheDocument()
    })

    it('offers nothing to send from the suggested route or a past week', async () => {
      await renderPlanFirst({ ...APPROVED, routes: twoStops })
      await userEvent.click(screen.getByRole('button', { name: /show suggested/i }))
      expect(screen.queryByRole('button', { name: /^copy for rep/i })).not.toBeInTheDocument()
    })

    it('offers nothing to send for a week that is over', async () => {
      await renderPlanFirst({ ...APPROVED, routes: twoStops, is_past: true, is_current: false })

      expect(screen.queryByRole('button', { name: /^copy for rep/i })).not.toBeInTheDocument()
    })
  })

  describe('prospects on the way', () => {
    const routes = {
      'Rep A': [
        stop({ day_stop_order: 2, stop_order: 2, stop_id: 12, account_id: 3, account_name: 'Delta Bar', latitude: 28.2, longitude: -82.0 }),
        stop({}),
        stop({ stop_id: 13, account_id: 4, account_name: 'No Pin Pub', day_stop_order: 3, stop_order: 3, latitude: null, longitude: null }),
      ],
      'Rep B': [stop({ stop_id: 11, account_id: 2, account_name: 'Beta Farm', city: 'Dover' })],
    }
    const cornerBar: OnTheWayProspect = {
      prospect_id: 7,
      name: 'Corner Bar',
      account_type: 'bar',
      city: 'Lakeland',
      latitude: 28.15,
      longitude: -82.1,
      street_address: null,
      license_series: null,
      chain: null,
      miles_from_home: 6,
      nearby_high_performer_count: 2,
      nearest_existing_stop_miles: 0.5,
      tier: 'high_potential',
      reason: '2 bar accounts within 10mi are already grade A or B.',
      next_step: 'Ask for the bar manager.',
      extra_miles: 0.42,
      after_stop: 1,
    }

    it("asks for each rep's days, routable stops in driving order, and lists what it finds under each day", async () => {
      mockedOnTheWay.mockResolvedValue({ 'Rep A|2026-10-05': [cornerBar], 'Rep B|2026-10-05': [] })
      await renderPlanFirst({ routes })

      await userEvent.click(screen.getByRole('button', { name: 'Prospects on the way' }))

      expect(mockedOnTheWay).toHaveBeenCalledWith([
        { key: 'Rep A|2026-10-05', stops: [[28.1, -82.2], [28.2, -82.0]] },
        { key: 'Rep B|2026-10-05', stops: [[28.1, -82.2]] },
      ])
      const repA = screen.getByRole('region', { name: 'Rep A, Mon Oct 5' })
      expect(within(repA).getByText('Corner Bar')).toBeInTheDocument()
      expect(within(repA).getByText(/after stop 1 · about 0\.4 extra mi/)).toBeInTheDocument()
      expect(within(repA).getByText('High Potential')).toBeInTheDocument()
      const repB = screen.getByRole('region', { name: 'Rep B, Mon Oct 5' })
      expect(within(repB).getByText('No prospects within 2 extra miles of this day.')).toBeInTheDocument()

      await expectNoA11yViolations()
      await userEvent.click(screen.getByRole('button', { name: 'Hide prospects' }))
      expect(screen.queryByText('Corner Bar')).not.toBeInTheDocument()
    })

    it('drops the results once the route changes, instead of showing stale ones', async () => {
      mockedOnTheWay.mockResolvedValue({ 'Rep A|2026-10-05': [cornerBar] })
      await renderPlanFirst({ routes })
      await userEvent.click(screen.getByRole('button', { name: 'Prospects on the way' }))
      expect(screen.getByText('Corner Bar')).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedUpdateStop.mockResolvedValue(weekPlan({ changes: EDITED, routes }))
      await userEvent.click(screen.getAllByRole('button', { name: /^lock$/i })[0])

      await waitFor(() => expect(screen.queryByText('Corner Bar')).not.toBeInTheDocument())
      // Offered again (alongside Export) once editing is done.
      await userEvent.click(screen.getByRole('button', { name: 'Done' }))
      expect(screen.getByRole('button', { name: 'Prospects on the way' })).toBeInTheDocument()
    })

    it("adds the day's prospects to the message for the rep", async () => {
      const user = userEvent.setup()
      mockedOnTheWay.mockResolvedValue({ 'Rep A|2026-10-05': [cornerBar] })
      await renderPlanFirst({ changes: UNCHANGED, status: 'approved', editable: false, routes })
      await user.click(screen.getByRole('button', { name: 'Prospects on the way' }))

      await user.click(screen.getByRole('button', { name: 'Copy for rep: Rep A, Mon Oct 5' }))

      const copied = await navigator.clipboard.readText()
      expect(copied.split('\n').slice(-2)).toEqual([
        'If you have time, drop in with samples (not customers yet):',
        '- Corner Bar, Lakeland: after stop 1, about 0.4 extra mi',
      ])
    })

    it('says so when the lookup fails', async () => {
      mockedOnTheWay.mockRejectedValue(new Error('Failed to find prospects on the way (500)'))
      await renderPlanFirst({ routes })

      await userEvent.click(screen.getByRole('button', { name: 'Prospects on the way' }))

      expect(await screen.findByText('Failed to find prospects on the way (500)')).toBeInTheDocument()
    })
  })

  describe('how the week went', () => {
    const danaRow = {
      rep_name: 'Rep A',
      planned: 4,
      visited: 3,
      not_visited: 1,
      completion: 0.75,
      off_plan_visits: 1,
      off_plan_accounts: ['Corner Store'],
      visits_logged: 4,
      zero_sale_visits: 1,
      sales_logged: 640,
    }
    const missed = [{ account_id: 3, account_name: 'Delta Bar', city: 'Lakeland', rep_name: 'Rep A', day_label: 'Tue Oct 6' }]

    it("compares a past week's plan with the visits logged, and names the skipped stops", async () => {
      mockedReview.mockResolvedValue(
        planReview({
          coverage: 'complete',
          data_through: '2026-10-14',
          by_rep: [danaRow],
          overall: { planned: 4, visited: 3, completion: 0.75, off_plan_visits: 1, sales_logged: 640 },
          not_visited: missed,
        }),
      )
      await renderPlanFirst({ status: 'approved', editable: false, is_past: true, is_current: false })

      const panel = await screen.findByRole('region', { name: 'How the week went' })
      expect(mockedReview).toHaveBeenCalledWith(1)
      expect(within(panel).getByText('3 of 4 planned stops visited (75%)')).toBeInTheDocument()
      const row = within(panel).getByRole('row', { name: /rep a/i })
      expect(within(row).getByText('3 of 4 (75%)')).toBeInTheDocument()
      expect(within(row).getByText('$640')).toBeInTheDocument()
      expect(within(row).getByTitle('Corner Store')).toHaveTextContent('1')
      expect(within(panel).getByRole('columnheader', { name: 'Skipped' })).toBeInTheDocument()
      expect(within(panel).getByText(/^Skipped \(1\)$/)).toBeInTheDocument()
      expect(within(panel).getByText('Delta Bar')).toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it("says how far the data reaches mid-week, and doesn't call stops skipped yet", async () => {
      mockedReview.mockResolvedValue(
        planReview({ coverage: 'partial', data_through: '2026-10-07', by_rep: [danaRow], not_visited: missed }),
      )
      await renderPlanFirst()

      const panel = await screen.findByRole('region', { name: 'How the week went' })
      expect(within(panel).getByText(/data runs through Wed Oct 7/)).toBeInTheDocument()
      expect(within(panel).getByRole('columnheader', { name: 'Not visited yet' })).toBeInTheDocument()
      expect(within(panel).queryByText(/skipped/i)).not.toBeInTheDocument()
    })

    it('says when no visits are imported for the week yet', async () => {
      await renderPlanFirst()

      expect(
        await screen.findByText(/no Mobisoft visits imported for this week yet \(the data runs through Fri Oct 2\)/),
      ).toBeInTheDocument()
      expect(screen.queryByRole('region', { name: 'How the week went' })).not.toBeInTheDocument()
    })

    it("isn't checked for a week that hasn't started", async () => {
      await renderPlanFirst({ is_current: false })

      expect(mockedReview).not.toHaveBeenCalled()
    })

    it('flags an account skipped last week, among those come due', async () => {
      await renderPlanFirst({
        newly_due: [
          {
            account_id: 9,
            account_name: 'Omega Market',
            city: 'Brandon',
            rep_name: 'Rep A',
            due_date: '2026-10-01',
            reason: 'Overdue by 4 days.',
            skipped_last_week: true,
          },
        ],
      })

      expect(screen.getByText('Skipped last week')).toBeInTheDocument()
    })
  })

  describe("who's working this week (S-3.5, S-3.10)", () => {
    it("shows each rep's days and room, and a change reloads the suggestion", async () => {
      vi.mocked(fetchWeekSetup).mockResolvedValue(weekSetup())
      vi.mocked(setRepWorkDay).mockResolvedValue(weekSetup({ tuesdayOff: true }))
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)

      await userEvent.click(await screen.findByText("Who's working this week"))
      expect(await screen.findByText(/room for 50 stops, partly estimated from check-ins/)).toBeInTheDocument()
      expect(screen.getByText('Estimated from check-ins')).toBeInTheDocument()
      expect(vi.mocked(fetchWeekSetup)).toHaveBeenCalledWith('2026-10-05')

      const tuesday = screen.getAllByRole('checkbox', { name: /Grid Rep .*: working/ })[1]
      expect(tuesday).toBeChecked()
      const suggestionsBefore = mockedFetchSuggestion.mock.calls.length
      await userEvent.click(tuesday)

      expect(vi.mocked(setRepWorkDay)).toHaveBeenCalledWith(7, '2026-10-06', { working: false })
      expect(await screen.findByText(/room for 40 stops/)).toBeInTheDocument()
      expect(screen.getByText('Day off')).toBeInTheDocument()
      await waitFor(() => expect(mockedFetchSuggestion.mock.calls.length).toBeGreaterThan(suggestionsBefore))
      await expectNoA11yViolations()
    })

    it('saves changed hours when the field is left, and a set day goes back to standard', async () => {
      vi.mocked(fetchWeekSetup).mockResolvedValue(weekSetup({ tuesdayOff: true }))
      vi.mocked(setRepWorkDay).mockResolvedValue(weekSetup({ tuesdayOff: true }))
      mockedOpenWeekPlan.mockResolvedValue(weekPlan())
      render(<WeekPlanView />)
      await userEvent.click(await screen.findByText("Who's working this week"))

      const [mondayEnd] = await screen.findAllByLabelText(/Grid Rep .*: end/)
      await userEvent.clear(mondayEnd)
      await userEvent.type(mondayEnd, '13:00')
      await userEvent.tab()
      expect(vi.mocked(setRepWorkDay)).toHaveBeenCalledWith(7, '2026-10-05', { working: true, start: '08:00', end: '13:00' })

      await userEvent.click(screen.getByRole('button', { name: /back to the standard week/ }))
      expect(vi.mocked(setRepWorkDay)).toHaveBeenLastCalledWith(7, '2026-10-06', null)
    })

    it('is not shown for a week that is over', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan({ is_past: true, is_current: false, changes: EDITED }))
      render(<WeekPlanView />)
      await screen.findByText('Alpha Vineyard')

      expect(screen.queryByText("Who's working this week")).not.toBeInTheDocument()
    })
  })

  describe('due accounts not scheduled this week (S-3.2)', () => {
    function unscheduled(overrides: Partial<UnscheduledAccount>): UnscheduledAccount {
      return {
        account_id: 20,
        account_name: 'Crowded Out',
        city: 'Lakeland',
        rep_id: 7,
        rep_name: 'Rep A',
        grade: 'C',
        due_date: '2026-10-01',
        reason: 'over_capacity',
        reason_label: 'Over Capacity',
        detail: "The rep's week is full (28 stops); higher-priority accounts come first.",
        over_capacity_last_week: false,
        ...overrides,
      }
    }

    const LISTED: UnscheduledAccount[] = [
      unscheduled({ over_capacity_last_week: true }),
      unscheduled({
        account_id: 21,
        account_name: 'Far Store',
        city: 'Gainesville',
        reason: 'outside_service_area',
        reason_label: 'Outside service area',
        detail: '111 mi from Keel Farms (limit 80).',
      }),
      unscheduled({
        account_id: 22,
        account_name: 'Unplaced Store',
        reason: 'no_location',
        reason_label: 'No location',
        detail: "No map location -- its address couldn't be placed on the map.",
      }),
      unscheduled({
        account_id: 23,
        account_name: 'Orphaned Store',
        reason: 'rep_inactive',
        reason_label: 'Rep inactive',
        rep_name: 'Former Rep',
        detail: 'Its rep, Former Rep, is marked inactive -- assign the account to an active rep.',
      }),
    ]

    function section() {
      return screen.getByRole('region', { name: /not scheduled this week/i })
    }

    it('lists them grouped by reason, with the specifics', async () => {
      await renderPlanFirst({ unscheduled: LISTED })

      expect(within(section()).getByText('(4)')).toBeInTheDocument()
      for (const label of ['Over Capacity (1)', 'Outside service area (1)', 'No location (1)', 'Rep inactive (1)']) {
        expect(within(section()).getByText(label)).toBeInTheDocument()
      }
      expect(within(section()).getByText('111 mi from Keel Farms (limit 80).')).toBeInTheDocument()
      expect(within(section()).getByText('Also over capacity last week')).toBeInTheDocument()
      // Read-only until editing: nothing to add yet, but deactivating is offered.
      expect(within(section()).queryByRole('button', { name: /add/i })).not.toBeInTheDocument()
      expect(within(section()).getByRole('button', { name: /deactivate account/i })).toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it('distinguishes distance and time from the saved capacity reason', async () => {
      const entries = [
        LISTED[0],
        unscheduled({ account_id: 28, account_name: 'Long Trip', reason_label: 'Daily distance limit' }),
        unscheduled({ account_id: 29, account_name: 'Short Day', reason_label: 'Working hours' }),
      ]
      await renderPlanFirst({ unscheduled: entries })

      expect(within(section()).getByText('Over Capacity (1)')).toBeInTheDocument()
      expect(within(section()).getByText('Daily distance limit (1)')).toBeInTheDocument()
      expect(within(section()).getByText('Working hours (1)')).toBeInTheDocument()
    })

    it('shows the suggestion\'s list on an unedited week', async () => {
      mockedOpenWeekPlan.mockResolvedValue(weekPlan({ unscheduled: [] }))
      mockedFetchSuggestion.mockResolvedValue(weekSuggestion({ unscheduled: [LISTED[0]] }))
      render(<WeekPlanView />)
      await screen.findByText('Suggested Alpha')

      expect(within(section()).getByText('Crowded Out')).toBeInTheDocument()
    })

    it('adds an over-capacity or far account to the plan when editing, but not one that cannot be routed', async () => {
      mockedFetchReps.mockResolvedValue([
        { id: 7, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null },
      ] as never)
      await renderPlanFirst({ unscheduled: LISTED })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedAddStop.mockResolvedValue(weekPlan({ changes: EDITED }))

      const addButtons = within(section()).getAllByRole('button', { name: /^add to plan$|^add anyway$/i })
      expect(addButtons.map((b) => b.textContent)).toEqual(['Add to plan', 'Add anyway'])
      await userEvent.click(addButtons[0])

      expect(mockedAddStop).toHaveBeenCalledWith(1, { rep_id: 7, account_id: 20 })
    })

    it('deactivates a far account after a confirming click, and reloads the week without it', async () => {
      await renderPlanFirst({ unscheduled: LISTED })
      vi.mocked(setAccountStatus).mockResolvedValue({} as never)
      mockedOpenWeekPlan.mockResolvedValue(weekPlan({ changes: EDITED, unscheduled: LISTED.filter((u) => u.account_id !== 21) }))

      await userEvent.click(within(section()).getByRole('button', { name: /deactivate account/i }))
      expect(setAccountStatus).not.toHaveBeenCalled()
      await userEvent.click(within(section()).getByRole('button', { name: /confirm deactivate/i }))

      expect(setAccountStatus).toHaveBeenCalledWith(21, false)
      await waitFor(() => expect(screen.queryByText('Far Store')).not.toBeInTheDocument())
    })

    it('suggests another rep with room for an over-capacity account, added on the manager\'s click', async () => {
      const cover = {
        rep_id: 8,
        rep_name: 'Rep B',
        day_date: '2026-10-06',
        day_label: 'Tue Oct 6',
        day_position: 2,
        extra_miles: 6.4,
      }
      await renderPlanFirst({
        unscheduled: [
          unscheduled({ cover_suggestion: cover }),
          unscheduled({ account_id: 24, account_name: 'Nobody Free', cover_suggestion: null }),
        ],
      })

      expect(within(section()).getByText(/Suggested: Rep B · Tue Oct 6 · \+\s*6.4 mi/)).toBeInTheDocument()
      expect(within(section()).getByText(/no other rep has room nearby this week/i)).toBeInTheDocument()
      expect(within(section()).queryByRole('button', { name: /add to rep b/i })).not.toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
      mockedAddStop.mockResolvedValue(weekPlan({ changes: EDITED }))
      await userEvent.click(within(section()).getByRole('button', { name: 'Add to Rep B (Tue Oct 6)' }))

      expect(mockedAddStop).toHaveBeenCalledWith(1, {
        rep_id: 8,
        account_id: 20,
        day_date: '2026-10-06',
        day_position: 2,
      })
      await expectNoA11yViolations()
    })

    it('marks a stop another rep covers this week', async () => {
      await renderPlanFirst({ routes: { 'Rep B': [stop({ manually_added: true, covering_for: 'Rep A' })] } })

      expect(screen.getByText('Covering for Rep A')).toBeInTheDocument()
    })

    it('places a "No location" account right from the list (S-1.8)', async () => {
      await renderPlanFirst({ unscheduled: [LISTED[2]] })
      vi.mocked(saveAccountLocation).mockResolvedValue({
        name: 'Unplaced Store',
        miles_from_keel_farms: 6,
        outside_service_area: false,
      } as never)

      await userEvent.click(within(section()).getByRole('button', { name: 'Set location of Unplaced Store' }))
      const editor = within(section()).getByRole('group', { name: 'Location of Unplaced Store' })
      await userEvent.type(within(editor).getByRole('textbox', { name: 'Latitude' }), '28.01')
      await userEvent.type(within(editor).getByRole('textbox', { name: 'Longitude' }), '-82.15')
      await userEvent.click(within(editor).getByRole('button', { name: 'Save location' }))

      expect(saveAccountLocation).toHaveBeenCalledWith(22, {
        street_address: null,
        city: 'Lakeland',
        zip_code: null,
        latitude: 28.01,
        longitude: -82.15,
      })
      expect(await within(section()).findByText('Location saved -- reset the plan to route it.')).toBeInTheDocument()
      expect(within(section()).queryByRole('button', { name: /set location/i })).not.toBeInTheDocument()
    })

    it('asks for a reset on a plan saved before the list was recorded', async () => {
      await renderPlanFirst({ unscheduled: null })

      expect(screen.getByText(/saved before due accounts that don't fit were recorded/i)).toBeInTheDocument()
      expect(screen.queryByRole('region', { name: /not scheduled this week/i })).not.toBeInTheDocument()
    })

    it('flags a stop a manager added from outside the service area', async () => {
      await renderPlanFirst({
        routes: { 'Rep A': [stop({ manually_added: true, outside_service_area_miles: 111 })] },
      })

      expect(screen.getByText('Outside service area: 111 mi')).toBeInTheDocument()
    })

    it("doesn't offer to add a newly due account that can't be routed", async () => {
      await renderPlanFirst({
        newly_due: [
          {
            account_id: 9,
            account_name: 'Omega Market',
            city: 'Brandon',
            rep_name: 'Rep A',
            due_date: '2026-10-08',
            reason: 'Never visited -- add to route.',
            cannot_route: "No location: No map location -- its address couldn't be placed on the map.",
          },
        ],
      })
      await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

      expect(screen.getByText(/can't be routed: no location/i)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^add to plan$/i })).not.toBeInTheDocument()
    })
  })

  it('shows an error when the week fails to load', async () => {
    mockedOpenWeekPlan.mockRejectedValue(new Error('Plan request failed (500)'))
    render(<WeekPlanView />)

    expect(await screen.findByText(/could not load this week's plan/i)).toBeInTheDocument()
  })
})
