import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  addPlanStop,
  approvePlan,
  createRoutePlan,
  fetchAccountRecommendations,
  fetchReps,
  removePlanStop,
  reoptimizePlan,
  updatePlanStop,
} from '../api'
import { leafletMock } from '../test/leafletMock'
import type { AccountRecommendation, RepInfo, RoutePlanDetail } from '../types'
import { PlanView } from './PlanView'

vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))
vi.mock('../api')

const mockedCreate = vi.mocked(createRoutePlan)
const mockedFetchReps = vi.mocked(fetchReps)
const mockedFetchAccounts = vi.mocked(fetchAccountRecommendations)
const mockedUpdateStop = vi.mocked(updatePlanStop)
const mockedRemoveStop = vi.mocked(removePlanStop)
const mockedAddStop = vi.mocked(addPlanStop)
const mockedReoptimize = vi.mocked(reoptimizePlan)
const mockedApprove = vi.mocked(approvePlan)

const REPS: RepInfo[] = [{ id: 1, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null, agent_code: null, is_active: true, needs_review: false }]

function account(overrides: Partial<AccountRecommendation> = {}): AccountRecommendation {
  return {
    account_id: 3,
    account_name: 'Gamma Store',
    city: 'Lakeland',
    latitude: 28.05,
    longitude: -82.05,
    rep_name: 'Rep A',
    avg_sale_per_stop: 100,
    zero_sale_rate: 0,
    avg_dwell_minutes: 10,
    visits_in_window: 5,
    recommendation: 'maintain',
    reason: '',
    recommended_visit_interval_days: 14,
    next_visit_due: '2026-09-10',
    override_interval_days: null,
    override_weekday: null,
    effective_interval_days: 14,
    override_weekday_enforced: false,
    street_address: null,
    last_year_sales: null,
    grade: 'C',
    grade_action: 'Monitor',
    service_frequency: 'Monthly',
    monthly_sales: 100,
    grade_reason: 'Grade C: $100/month.',
    grade_flag: null,
    ...overrides,
  }
}

function plan(overrides: Partial<RoutePlanDetail> = {}): RoutePlanDetail {
  return {
    id: 1,
    as_of: '2026-09-03',
    planning_days: 7,
    status: 'draft',
    created_at: '2026-09-03T00:00:00',
    approved_at: null,
    routes: {
      'Rep A': [
        {
          stop_id: 10,
          account_id: 1,
          account_name: 'Alpha Vineyard',
          city: 'Plant City',
          latitude: 28.1,
          longitude: -82.2,
          stop_order: 1,
          locked: false,
          manually_added: false,
          street_address: null,
        },
        {
          stop_id: 11,
          account_id: 2,
          account_name: 'Beta Farm',
          city: 'Dover',
          latitude: 28.2,
          longitude: -82.3,
          stop_order: 2,
          locked: false,
          manually_added: false,
          street_address: null,
        },
      ],
    },
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
  leafletMock.reset()
})

describe('PlanView', () => {
  it('shows a hint before any plan has been created', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    render(<PlanView />)
    expect(await screen.findByText(/create a plan/i)).toBeInTheDocument()
  })

  it('creates a plan and renders its stops grouped by rep', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    render(<PlanView />)

    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))

    expect(await screen.findByText('Alpha Vineyard')).toBeInTheDocument()
    expect(screen.getByText('Beta Farm')).toBeInTheDocument()
    expect(mockedCreate).toHaveBeenCalledWith(undefined, 7)
  })

  it('locks a stop', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    mockedUpdateStop.mockResolvedValue(plan({ routes: { 'Rep A': [{ ...plan().routes['Rep A'][0], locked: true }, plan().routes['Rep A'][1]] } }))
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    const lockButtons = screen.getAllByRole('button', { name: 'Lock' })
    await userEvent.click(lockButtons[0])

    await waitFor(() => {
      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { locked: true })
    })
  })

  it('moves a stop down', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    mockedUpdateStop.mockResolvedValue(plan())
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    const downButtons = screen.getAllByRole('button', { name: 'Down' })
    await userEvent.click(downButtons[0])

    await waitFor(() => {
      expect(mockedUpdateStop).toHaveBeenCalledWith(1, 10, { position: 2 })
    })
  })

  it('removes a stop only after a second confirming click', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    mockedRemoveStop.mockResolvedValue(plan({ routes: { 'Rep A': [plan().routes['Rep A'][1]] } }))
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    const removeButtons = screen.getAllByRole('button', { name: /remove/i })
    await userEvent.click(removeButtons[0])

    // First click only arms the confirmation -- nothing removed yet.
    expect(mockedRemoveStop).not.toHaveBeenCalled()
    const confirmButton = await screen.findByRole('button', { name: /confirm/i })
    await userEvent.click(confirmButton)

    await waitFor(() => {
      expect(mockedRemoveStop).toHaveBeenCalledWith(1, 10)
    })
  })

  it('adds a manual stop from the candidate account list', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([account()])
    mockedCreate.mockResolvedValue(plan())
    mockedAddStop.mockResolvedValue(
      plan({
        routes: {
          'Rep A': [
            ...plan().routes['Rep A'],
            {
              stop_id: 12,
              account_id: 3,
              account_name: 'Gamma Store',
              city: 'Lakeland',
              latitude: 28.05,
              longitude: -82.05,
              stop_order: 3,
              locked: false,
              manually_added: true,
              street_address: null,
            },
          ],
        },
      }),
    )
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    const selects = screen.getAllByRole('combobox')
    await userEvent.selectOptions(selects[selects.length - 1], '3')
    await userEvent.click(screen.getByRole('button', { name: /add stop/i }))

    await waitFor(() => {
      expect(mockedAddStop).toHaveBeenCalledWith(1, { rep_id: 1, account_id: 3 })
    })
  })

  it('re-optimizes the plan', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    mockedReoptimize.mockResolvedValue(plan())
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    await userEvent.click(screen.getByRole('button', { name: /re-optimize/i }))

    await waitFor(() => {
      expect(mockedReoptimize).toHaveBeenCalledWith(1)
    })
  })

  it('approves the plan and disables further edits', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockResolvedValue(plan())
    mockedApprove.mockResolvedValue(plan({ status: 'approved', approved_at: '2026-09-03T01:00:00' }))
    render(<PlanView />)
    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))
    await screen.findByText('Alpha Vineyard')

    await userEvent.click(screen.getByRole('button', { name: /approve plan/i }))
    expect(mockedApprove).not.toHaveBeenCalled()
    await userEvent.click(await screen.findByRole('button', { name: /confirm approve/i }))

    expect(await screen.findByText(/this plan is approved/i)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Lock' })[0]).toBeDisabled()
  })

  it('shows an error message when creating a plan fails', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchAccounts.mockResolvedValue([])
    mockedCreate.mockRejectedValue(new Error('Plan request failed (500)'))
    render(<PlanView />)

    await userEvent.click(screen.getByRole('button', { name: /create plan/i }))

    expect(await screen.findByText(/plan request failed/i)).toBeInTheDocument()
  })
})
