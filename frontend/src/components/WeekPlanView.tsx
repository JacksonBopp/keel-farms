import { useCallback, useEffect, useRef, useState } from 'react'
import {
  addWeekPlanStop,
  approveWeekPlan,
  fetchAccountRecommendations,
  fetchPlanReview,
  fetchPlanWeeks,
  fetchProspectsOnTheWay,
  fetchReps,
  fetchWeekSuggestion,
  openWeekPlan,
  removeWeekPlanStop,
  reopenWeekPlan,
  reoptimizeWeekPlan,
  resetWeekPlan,
  restoreWeekPlanStop,
  setAccountStatus,
  updateWeekPlanStop,
} from '../api'
import { downloadCsv } from '../csv'
import { REP_COLORS } from '../mapColors'
import {
  ACTIVITY_LABELS,
  dayRouteLinks,
  dropInPlace,
  extraMilesLabel,
  repDayMessage,
  type DropIn,
  type MessageStop,
} from '../routeMessage'
import type {
  AccountRecommendation,
  ActivityType,
  DistanceMode,
  OnTheWayProspect,
  PlanDay,
  PlanReview,
  PlanStop,
  PlanTotals,
  PlanWeek,
  RepInfo,
  RoutesByRep,
  SuggestedStop,
  UnscheduledAccount,
  WeekPlan,
  WeekSuggestion,
} from '../types'
import { LocationEditor } from './LocationEditor'
import { RepWeekSetup } from './RepWeekSetup'
import { RouteSheets } from './RouteSheets'
import { TierBadge } from './ProspectsView'
import { RouteMap } from './RouteMap'
import { Button } from './ui/Button'
import { ConfirmButton } from './ui/ConfirmButton'
import { EmptyState } from './ui/EmptyState'
import { Icon } from './ui/Icon'

// What the page draws: either the week's saved plan or its live
// suggestion. Plan-only details (stop ids, locks, flags) are optional.
type DisplayStop = SuggestedStop &
  Partial<
    Pick<
      PlanStop,
      | 'stop_id'
      | 'locked'
      | 'manually_added'
      | 'visited_this_week'
      | 'no_longer_due'
      | 'activity_type'
      | 'restriction_broken'
      | 'outside_service_area_miles'
      | 'covering_for'
    >
  >

type DisplayRoute = {
  week_start: string
  routes: Record<string, DisplayStop[]>
  days_by_rep: Record<string, PlanDay[]>
  route_geometry: Record<string, [number, number][] | null>
  totals: { by_rep: Record<string, PlanTotals>; overall: PlanTotals }
  distances?: DistanceMode
}

// Dates arrive as plain 'YYYY-MM-DD'. Appending a local midnight avoids
// the off-by-one-day bug where `new Date('2026-10-05')` parses as UTC and
// shows as the previous day in negative UTC offsets.
function parseDay(iso: string): Date {
  return new Date(`${iso}T00:00:00`)
}

const WEEKDAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

function toIsoDay(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

// 'Mon Oct 5' -- the same wording the backend uses for a day that has
// stops, so a day with none yet reads the same in the "move to" list.
function formatDay(iso: string): string {
  const date = parseDay(iso)
  return `${WEEKDAY_NAMES[date.getDay()]} ${MONTH_NAMES[date.getMonth()]} ${date.getDate()}`
}

// All seven dates of the week, Monday first.
function daysOfWeek(weekStart: string): string[] {
  return Array.from({ length: 7 }, (_, offset) => {
    const date = parseDay(weekStart)
    date.setDate(date.getDate() + offset)
    return toIsoDay(date)
  })
}

// 'all', or one day's date. A stop with no day (an old plan) only shows
// under 'all'.
type DayFilter = string

function matchesDay(dayDate: string | null, filter: DayFilter): boolean {
  return filter === 'all' || dayDate === filter
}

// Same limit as the backend (MAX_DETOUR_MILES in route_prospects.py).
const MAX_DETOUR_MILES = 2

// One rep's day, as the prospects-on-the-way request and response key it.
function dayKey(rep: string, dayDate: string): string {
  return `${rep}|${dayDate}`
}

// A day's stops that have a map pin, in driving order -- the route the
// prospects are measured against (the same stops the Maps links use).
function routableStops<T extends { latitude: number | null; longitude: number | null; day_stop_order: number }>(
  stops: T[],
): (T & { latitude: number; longitude: number })[] {
  return [...stops]
    .sort((a, b) => a.day_stop_order - b.day_stop_order)
    .filter((s): s is T & { latitude: number; longitude: number } => s.latitude !== null && s.longitude !== null)
}

function sumDays(days: PlanDay[]): PlanTotals {
  return {
    stops: days.reduce((total, day) => total + day.stops, 0),
    miles: Math.round(days.reduce((total, day) => total + day.miles, 0) * 10) / 10,
    est_revenue: days.reduce((total, day) => total + day.est_revenue, 0),
  }
}

function formatWeekRange(weekStart: string, weekEnd: string): string {
  const start = parseDay(weekStart)
  const end = parseDay(weekEnd)
  const startLabel = start.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  const endLabel =
    start.getMonth() === end.getMonth()
      ? end.toLocaleDateString(undefined, { day: 'numeric' })
      : end.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  return `${startLabel} – ${endLabel}`
}

function weekTag(week: PlanWeek, currentWeekStart: string | undefined): string {
  if (week.is_current) return 'This week'
  if (week.is_past) return 'Past week'
  if (currentWeekStart && parseDay(week.week_start).getTime() - parseDay(currentWeekStart).getTime() === 7 * 864e5) {
    return 'Next week'
  }
  return 'Upcoming'
}

function dueLabel(stop: DisplayStop, weekStart: string): string | null {
  if (!stop.due_date) return null
  if (stop.due_date < weekStart) return 'Overdue'
  return `Due ${parseDay(stop.due_date).toLocaleDateString(undefined, { weekday: 'short' })}`
}

// Backend timestamps are UTC but may arrive without a timezone suffix;
// without one, `new Date()` would read them as local time.
function formatTimestamp(iso: string): string {
  const withZone = /Z|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`
  return new Date(withZone).toLocaleString(undefined, {
    weekday: 'short',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function formatMoney(amount: number): string {
  return `$${Math.round(amount).toLocaleString()}`
}

// A plan counts as edited once a manager has changed anything about the
// suggestion it was built from -- including locking a stop.
function isEdited(plan: WeekPlan): boolean {
  const { added, removed, moved } = plan.changes
  return added + removed + moved > 0 || Object.values(plan.routes).some((stops) => stops.some((s) => s.locked))
}

// RouteMap draws RoutesByRep; every displayed stop carries what it reads.
// Stops without coordinates can't be plotted, same as everywhere else.
function toRoutesByRep(display: DisplayRoute, repNames: string[], dayFilter: DayFilter): RoutesByRep {
  const result: RoutesByRep = {}
  for (const rep of repNames) {
    // One day picked: use that day's own road path. The whole week: the
    // rep's full path. Either can be null, and the map then draws
    // straight lines, starting again from Keel Farms for each day.
    const geometry =
      dayFilter === 'all'
        ? display.route_geometry[rep]
        : display.days_by_rep[rep]?.find((d) => d.day_date === dayFilter)?.route_geometry
    result[rep] = {
      stops: display.routes[rep]
        .filter((s) => matchesDay(s.day_date, dayFilter))
        .filter((s): s is DisplayStop & { latitude: number; longitude: number } => s.latitude !== null && s.longitude !== null)
        .map((s) => ({
          account_id: s.account_id,
          account_name: s.account_name,
          city: s.city,
          // Not part of a suggested/planned stop -- RouteMap doesn't read
          // either field, it just needs the RouteStop shape to satisfy.
          street_address: null,
          grade: null,
          grade_action: '',
          latitude: s.latitude,
          longitude: s.longitude,
          days_since_last_visit: null,
          recommendation: s.locked ? 'locked' : 'planned',
          reason: s.reason,
          distance_from_previous_miles: s.distance_from_previous_miles,
          stop_order: s.stop_order,
          day: s.day,
          effective_interval_days: null,
          override_weekday: null,
          override_weekday_enforced: false,
        })),
      route_geometry: geometry ?? null,
    }
  }
  return result
}

function changesSummary(changes: WeekPlan['changes']): string | null {
  const parts = [
    changes.added && `${changes.added} added`,
    changes.removed && `${changes.removed} removed`,
    changes.moved && `${changes.moved} moved`,
  ].filter(Boolean)
  return parts.length > 0 ? `${parts.join(' · ')} vs. the suggestion` : null
}

type CsvRow = {
  rep: string
  day: string
  stop_order: number
  account_name: string
  address: string
  city: string
  zip_code: string
  distance_from_previous_miles: number
  due_date: string
  locked: string
  activity: string
  reason: string
}

// The miles header says when they're straight-line (S-N3.1), so an export
// read away from the app isn't taken for road miles.
function csvColumns(straightLine: boolean): { key: keyof CsvRow; header: string }[] {
  return [
    { key: 'rep', header: 'Rep' },
    { key: 'day', header: 'Day' },
    { key: 'stop_order', header: 'Stop #' },
    { key: 'account_name', header: 'Account' },
    { key: 'address', header: 'Address' },
    { key: 'city', header: 'City' },
    { key: 'zip_code', header: 'ZIP' },
    {
      key: 'distance_from_previous_miles',
      header: straightLine ? 'Distance from Previous (straight-line mi)' : 'Distance from Previous (mi)',
    },
    { key: 'due_date', header: 'Due' },
    { key: 'locked', header: 'Locked' },
    { key: 'activity', header: 'Activity' },
    { key: 'reason', header: 'Why' },
  ]
}

// One row per stop, in the order a driver works: by rep, then day, then
// the stop's number within that day.
function toCsvRows(display: DisplayRoute, repNames: string[], dayFilter: DayFilter): CsvRow[] {
  return repNames.flatMap((rep) =>
    display.routes[rep]
      .filter((s) => matchesDay(s.day_date, dayFilter))
      .map((s) => ({
      rep,
      day: s.day_label ?? '',
      stop_order: s.day_stop_order,
      account_name: s.account_name,
      address: s.street_address ?? '',
      city: s.city,
      zip_code: s.zip_code ?? '',
      distance_from_previous_miles: s.distance_from_previous_miles,
      due_date: s.due_date ?? '',
      locked: s.locked ? 'Yes' : '',
      activity: ACTIVITY_LABELS[s.activity_type ?? 'sales_visit'],
      reason: s.reason,
    })),
  )
}

function AddStopForm({
  candidates,
  weekDays,
  defaultDay,
  disabled,
  onAdd,
}: {
  candidates: AccountRecommendation[]
  weekDays: string[]
  // '' = let the backend pick the rep's lightest remaining work day.
  defaultDay: string
  disabled: boolean
  onAdd: (accountId: number, dayDate?: string) => void
}) {
  const [selected, setSelected] = useState<string>('')
  const [day, setDay] = useState<string>(defaultDay)

  if (candidates.length === 0) return null

  return (
    <div className="plan-add-stop">
      <select
        value={selected}
        onChange={(e) => setSelected(e.target.value)}
        disabled={disabled}
        aria-label="Account to add"
      >
        <option value="">Add a stop...</option>
        {candidates.map((a) => (
          <option key={a.account_id} value={a.account_id}>
            {a.account_name} ({a.city})
          </option>
        ))}
      </select>
      <select
        className="plan-add-stop-day"
        value={day}
        onChange={(e) => setDay(e.target.value)}
        disabled={disabled}
        aria-label="Day to add it on"
      >
        <option value="">Lightest day</option>
        {weekDays.map((iso) => (
          <option key={iso} value={iso}>
            {formatDay(iso)}
          </option>
        ))}
      </select>
      <Button
        variant="primary"
        disabled={disabled || !selected}
        onClick={() => {
          onAdd(Number(selected), day || undefined)
          setSelected('')
        }}
      >
        Add Stop
      </Button>
    </div>
  )
}

/** The Routes tab, one calendar week at a time. A week opens on its
 * suggested route until a manager edits or approves its saved plan; from
 * then on the plan shows first, with the suggestion one click away.
 */
export function WeekPlanView() {
  const [weeks, setWeeks] = useState<PlanWeek[]>([])
  const [plan, setPlan] = useState<WeekPlan | null>(null)
  const [suggestion, setSuggestion] = useState<WeekSuggestion | null>(null)
  const [reps, setReps] = useState<RepInfo[]>([])
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [repFilter, setRepFilter] = useState<string>('all')
  const [dayFilter, setDayFilter] = useState<DayFilter>('all')
  // null = whichever view the week opens on (see defaultView below).
  const [viewOverride, setViewOverride] = useState<'plan' | 'suggested' | null>(null)
  // Read-only until the manager chooses to edit -- keeps accidental
  // changes down. Only offered on plans the backend says are editable.
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [accounts, setAccounts] = useState<AccountRecommendation[]>([])
  // Prospects on the way, with the route they were found for: any edit or
  // switch replaces that route object, so stale results simply stop showing.
  // The print preview for route sheets, and what it opens on.
  const [sheets, setSheets] = useState<{ reps: string[]; day: string } | null>(null)
  const closeSheets = useCallback(() => setSheets(null), [])
  const [onTheWay, setOnTheWay] = useState<{ source: DisplayRoute; byDay: Record<string, OnTheWayProspect[]> } | null>(
    null,
  )
  // How the week went, for the plan (id and version) it was loaded for.
  const [review, setReview] = useState<{ planKey: string; data: PlanReview } | null>(null)
  const [findingProspects, setFindingProspects] = useState(false)
  const [prospectsError, setProspectsError] = useState<string | null>(null)
  // Ignores responses from a week the user has already clicked away from.
  const latestRequest = useRef(0)

  const fetchWeek = useCallback(async (requestId: number, day?: string) => {
    try {
      const opened = await openWeekPlan(day)
      // Opening a week can create its plan, so its status in the picker
      // changes too -- refresh the list alongside. Past weeks have no
      // suggestion; they're history.
      const [weekList, suggested] = await Promise.all([
        fetchPlanWeeks(),
        opened.is_past ? Promise.resolve(null) : fetchWeekSuggestion(opened.week_start),
      ])
      if (requestId !== latestRequest.current) return
      setPlan(opened)
      setWeeks(weekList)
      setSuggestion(suggested)
    } catch (err) {
      if (requestId === latestRequest.current) setError((err as Error).message)
    } finally {
      if (requestId === latestRequest.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    // Initial state is already "loading", so nothing to set before fetching.
    fetchWeek(++latestRequest.current)
    fetchReps()
      .then(setReps)
      .catch(() => setReps([]))
    fetchAccountRecommendations()
      .then(setAccounts)
      .catch(() => setAccounts([]))
  }, [fetchWeek])

  function loadWeek(day?: string) {
    const requestId = ++latestRequest.current
    setLoading(true)
    setError(null)
    setActionError(null)
    setEditing(false)
    setViewOverride(null)
    setDayFilter('all')
    fetchWeek(requestId, day)
  }

  // Every edit saves immediately; the response is the updated plan, so
  // totals, the map, and warnings refresh from it directly. Returns
  // whether it succeeded. `statusChanges` actions (approve/reopen) also
  // change the week's status in the picker, so the list is refreshed.
  async function applyEdit(action: (planId: number) => Promise<WeekPlan>, statusChanges = false): Promise<boolean> {
    if (!plan) return false
    setBusy(true)
    setActionError(null)
    try {
      const updated = await action(plan.id)
      setPlan(updated)
      if (!updated.editable) setEditing(false)
      if (statusChanges) setWeeks(await fetchPlanWeeks())
      return true
    } catch (err) {
      setActionError((err as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }

  async function startEditing() {
    if (!plan) return
    // An unedited plan may have drifted from the suggestion just shown (new
    // visits since it was created) -- rebuild it first so editing starts
    // from exactly what the manager was looking at.
    if (!isEdited(plan) && !(await applyEdit(resetWeekPlan))) return
    setViewOverride(null)
    setEditing(true)
  }

  function finishEditing() {
    setEditing(false)
    setViewOverride(null)
  }

  function moveStop(stop: PlanStop, direction: -1 | 1) {
    applyEdit((id) => updateWeekPlanStop(id, stop.stop_id, { position: stop.stop_order + direction }))
  }

  function moveStopToDay(stop: PlanStop, dayDate: string) {
    applyEdit((id) => updateWeekPlanStop(id, stop.stop_id, { day_date: dayDate }))
  }

  function addStop(repName: string, accountId: number, dayDate?: string) {
    const rep = reps.find((r) => r.name === repName)
    if (!rep) {
      setActionError(`Couldn't find rep ${repName}`)
      return
    }
    applyEdit((id) => addWeekPlanStop(id, { rep_id: rep.id, account_id: accountId, day_date: dayDate }))
  }

  // An Over Capacity account given to another rep with room -- the manager's
  // click is the approval; the account keeps its owner.
  function acceptCover(account: UnscheduledAccount) {
    const cover = account.cover_suggestion
    if (!cover) return
    applyEdit((id) =>
      addWeekPlanStop(id, {
        rep_id: cover.rep_id,
        account_id: account.account_id,
        day_date: cover.day_date,
        day_position: cover.day_position,
      }),
    )
  }

  // An account outside the service area, taken off the books by the manager
  // from the unscheduled list: the plan and suggestion reload without it.
  async function deactivateAccount(account: UnscheduledAccount) {
    if (!plan) return
    setBusy(true)
    setActionError(null)
    try {
      await setAccountStatus(account.account_id, false)
      const [reloaded, suggested] = await Promise.all([
        openWeekPlan(plan.week_start),
        plan.is_past ? Promise.resolve(null) : fetchWeekSuggestion(plan.week_start),
      ])
      setPlan(reloaded)
      setSuggestion(suggested)
    } catch (err) {
      setActionError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // Who's working changed: the suggestion follows, and the plan's day flags
  // (a day the rep is now off) refresh with it.
  async function reloadAfterWeekSetup() {
    if (!plan) return
    try {
      const [reloaded, suggested] = await Promise.all([openWeekPlan(plan.week_start), fetchWeekSuggestion(plan.week_start)])
      setPlan(reloaded)
      setSuggestion(suggested)
    } catch (err) {
      setActionError((err as Error).message)
    }
  }

  const currentWeek = weeks.find((w) => w.is_current)
  const selectedIndex = plan ? weeks.findIndex((w) => w.week_start === plan.week_start) : -1
  const selectedWeek = selectedIndex >= 0 ? weeks[selectedIndex] : undefined
  const prevWeek = selectedIndex > 0 ? weeks[selectedIndex - 1] : undefined
  const nextWeek = selectedIndex >= 0 && selectedIndex < weeks.length - 1 ? weeks[selectedIndex + 1] : undefined

  const isEditing = editing && !!plan?.editable
  // A week opens on its suggestion until its plan has been edited or
  // approved; past weeks only have their plan.
  const planFirst = !!plan && (plan.is_past || plan.status === 'approved' || isEdited(plan) || !suggestion)
  const view: 'plan' | 'suggested' = isEditing ? 'plan' : (viewOverride ?? (planFirst ? 'plan' : 'suggested'))
  const display: DisplayRoute | null = view === 'plan' ? plan : suggestion

  const repsByName = new Map(reps.map((r) => [r.name, r]))
  const allRepNames = display ? Object.keys(display.routes).sort() : []
  const filteredReps = repFilter === 'all' ? allRepNames : allRepNames.filter((r) => r === repFilter)
  // The days to offer: every day one of the reps on screen has stops.
  const dayOptions = display
    ? [...new Set(filteredReps.flatMap((r) => (display.days_by_rep[r] ?? []).map((d) => d.day_date)))]
        .filter((d): d is string => d !== null)
        .sort()
    : []
  // A day picked for one rep or week may not exist for the next one.
  const activeDay: DayFilter = dayOptions.includes(dayFilter) ? dayFilter : 'all'
  const daysFor = (rep: string): PlanDay[] =>
    (display?.days_by_rep[rep] ?? []).filter((d) => matchesDay(d.day_date, activeDay))
  // With one day picked, a rep who isn't driving that day drops out.
  const repNames = activeDay === 'all' ? filteredReps : filteredReps.filter((r) => daysFor(r).length > 0)
  const shownTotals = sumDays(repNames.flatMap(daysFor))
  const weekDays = plan ? daysOfWeek(plan.week_start) : []
  const todayIso = toIsoDay(new Date())
  const planStops = plan ? Object.values(plan.routes).flat() : []
  const visitedCount = planStops.filter((s) => s.visited_this_week).length
  const noLongerDueCount = planStops.filter((s) => s.no_longer_due).length
  // Accounts that can be added: on the map (routable) and not already a
  // stop in this plan. A removed account re-added comes back as the same
  // stop (the backend restores it), so it's offered here too.
  const activeAccountIds = new Set(planStops.map((s) => s.account_id))
  const addCandidates = accounts
    .filter((a) => a.latitude !== null && a.longitude !== null && !activeAccountIds.has(a.account_id))
    .sort((a, b) => a.account_name.localeCompare(b.account_name))

  const prospectsByDay = onTheWay && onTheWay.source === display ? onTheWay.byDay : null

  // A week that has started can be checked against what Mobisoft logged.
  const reviewKey = plan && view === 'plan' && (plan.is_current || plan.is_past) ? `${plan.id}@${plan.updated_at}` : null
  const reviewPlanId = plan?.id
  useEffect(() => {
    if (!reviewKey || reviewPlanId === undefined) return
    let cancelled = false
    fetchPlanReview(reviewPlanId)
      .then((data) => {
        if (!cancelled) setReview({ planKey: reviewKey, data })
      })
      // The review is extra information; the plan itself still works without it.
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [reviewKey, reviewPlanId])
  const weekReview = review && review.planKey === reviewKey ? review.data : null

  async function findProspectsOnTheWay() {
    if (!display) return
    const source = display
    const days = Object.entries(source.days_by_rep).flatMap(([rep, repDays]) =>
      repDays
        .filter((d) => d.day_date !== null)
        .map((d) => ({
          key: dayKey(rep, d.day_date as string),
          stops: routableStops(source.routes[rep].filter((s) => s.day_date === d.day_date)).map(
            (s): [number, number] => [s.latitude, s.longitude],
          ),
        })),
    )
    setFindingProspects(true)
    setProspectsError(null)
    try {
      setOnTheWay({ source, byDay: await fetchProspectsOnTheWay(days) })
    } catch (err) {
      setProspectsError((err as Error).message)
    } finally {
      setFindingProspects(false)
    }
  }

  // A day goes to its rep only once the manager has approved the week
  // (goal G2): never from a draft or the live suggestion, and not for a
  // week that is already over.
  const canSendDays = view === 'plan' && plan?.status === 'approved' && !plan.is_past

  // Printed sheets go to reps from an approved plan only, like Copy for rep.
  const printButton = plan && view === 'plan' && !plan.is_past && (
    <Button
      variant="secondary"
      onClick={() => setSheets({ reps: repNames, day: activeDay === 'all' ? 'week' : activeDay })}
      disabled={!canSendDays || repNames.length === 0}
      title={canSendDays ? 'One page per rep per day, to print or save as a PDF' : 'Approve the week first: route sheets go to reps from an approved plan'}
    >
      Print route sheets
    </Button>
  )

  const exportButton = plan && display && (
    <Button
      className="export-button"
      onClick={() =>
        downloadCsv(
          `keel-farms-${view === 'plan' ? 'plan' : 'suggested-route'}-${activeDay === 'all' ? plan.week_start : activeDay}.csv`,
          toCsvRows(display, repNames, activeDay),
          csvColumns(display.distances === 'straight_line'),
        )
      }
      disabled={repNames.length === 0}
    >
      Export CSV
    </Button>
  )

  return (
    <div className="dashboard">
      <div className="week-picker">
        <Button
          variant="ghost"
          onClick={() => prevWeek && loadWeek(prevWeek.week_start)}
          disabled={!prevWeek || loading || busy}
        >
          <span aria-hidden="true">←</span> Previous
        </Button>
        <div className="week-picker-label">
          {plan ? (
            <>
              <strong>{formatWeekRange(plan.week_start, plan.week_end)}</strong>
              {selectedWeek && <span className="week-picker-tag">{weekTag(selectedWeek, currentWeek?.week_start)}</span>}
              {view === 'suggested' ? (
                <span className="plan-status plan-status-suggested">Suggested</span>
              ) : (
                <span className={`plan-status plan-status-${plan.status}`}>
                  {plan.status === 'approved' ? 'Approved ✓' : isEdited(plan) ? 'Edited' : 'Draft'}
                </span>
              )}
            </>
          ) : (
            <strong>Loading week...</strong>
          )}
        </div>
        <Button
          variant="ghost"
          onClick={() => nextWeek && loadWeek(nextWeek.week_start)}
          disabled={!nextWeek || loading || busy}
        >
          Next <span aria-hidden="true">→</span>
        </Button>
        {plan && !plan.is_current && (
          <Button variant="secondary" onClick={() => loadWeek()} disabled={loading || busy}>
            This week
          </Button>
        )}
      </div>

      {error ? (
        <EmptyState tone="error" title={`Could not load this week's plan: ${error}`} />
      ) : !plan || !display ? (
        <EmptyState icon="route" title="Loading this week's route..." />
      ) : (
        <>
          {actionError && <div className="plan-notice plan-notice-error">Couldn't save that change: {actionError}</div>}
          {prospectsError && <div className="plan-notice plan-notice-error">{prospectsError}</div>}
          {display.distances === 'straight_line' && (
            <div className="plan-notice plan-notice-warning" role="status">
              <Icon name="warning" /> Road routing is unavailable, so{' '}
              {view === 'suggested' || plan.stop_order_distances === 'straight_line' ? 'miles and stop order use' : 'the miles shown use'}{' '}
              straight-line distances, which run shorter than real roads.
            </div>
          )}
          {view === 'plan' && display.distances !== 'straight_line' && plan.stop_order_distances === 'straight_line' && (
            <div className="plan-notice plan-notice-warning" role="status">
              <Icon name="warning" /> This plan's stop order was worked out with straight-line distances (road routing
              was unavailable when it was made).{plan.editable && ' Re-optimize to use roads.'}
            </div>
          )}

          <div className="plan-actions">
            {isEditing ? (
              <>
                <ConfirmButton
                  variant="secondary"
                  confirmLabel="Confirm re-optimize?"
                  onConfirm={() => applyEdit(reoptimizeWeekPlan)}
                  disabled={busy}
                  title="Reorder unlocked stops for shorter driving; locked stops stay in place"
                >
                  Re-optimize
                </ConfirmButton>
                <ConfirmButton
                  variant="secondary"
                  confirmLabel="Confirm reset?"
                  onConfirm={() => applyEdit(resetWeekPlan)}
                  disabled={busy}
                  title="Discard every edit and rebuild this week's plan from a fresh suggestion"
                >
                  Reset to suggested
                </ConfirmButton>
                <ConfirmButton
                  variant="primary"
                  confirmLabel="Confirm approve?"
                  onConfirm={() => applyEdit(approveWeekPlan, true)}
                  disabled={busy}
                >
                  <Icon name="check" /> Approve
                </ConfirmButton>
                <Button variant="secondary" onClick={finishEditing} disabled={busy}>
                  Done
                </Button>
              </>
            ) : (
              <>
                {plan.editable && (
                  <Button variant="primary" onClick={startEditing} disabled={busy}>
                    Edit
                  </Button>
                )}
                {view === 'plan' && plan.status === 'approved' && !plan.is_past && (
                  <Button variant="secondary" onClick={() => applyEdit(reopenWeekPlan, true)} disabled={busy}>
                    Reopen for editing
                  </Button>
                )}
                {view === 'plan' && planFirst && suggestion && (
                  <Button variant="secondary" onClick={() => setViewOverride('suggested')}>
                    Show suggested
                  </Button>
                )}
                {view === 'suggested' && planFirst && (
                  <Button variant="secondary" onClick={() => setViewOverride(null)}>
                    Back to plan
                  </Button>
                )}
                {plan.is_past && <span className="dashboard-hint">This week is over -- its plan is read-only.</span>}
                {exportButton}
                {printButton}
                {!plan.is_past &&
                  (prospectsByDay ? (
                    <Button variant="secondary" onClick={() => setOnTheWay(null)}>
                      Hide prospects
                    </Button>
                  ) : (
                    <Button
                      variant="secondary"
                      onClick={findProspectsOnTheWay}
                      disabled={findingProspects || repNames.length === 0}
                      title={`Licensed stores within ${MAX_DETOUR_MILES} extra miles of each day's route`}
                    >
                      {findingProspects ? 'Finding prospects...' : 'Prospects on the way'}
                    </Button>
                  ))}
              </>
            )}
          </div>

          {isEditing && (
            <p className="dashboard-hint">Editing -- every change saves immediately. Click Done when finished.</p>
          )}

          {!plan.is_past && (
            <RepWeekSetup weekStart={plan.week_start} readOnly={busy} onChanged={reloadAfterWeekSetup} />
          )}

          <div className="rep-pills">
            <button className={repFilter === 'all' ? 'pill-active' : ''} aria-pressed={repFilter === 'all'} onClick={() => setRepFilter('all')}>
              All Reps
            </button>
            {allRepNames.map((rep) => (
              <button key={rep} className={repFilter === rep ? 'pill-active' : ''} aria-pressed={repFilter === rep} onClick={() => setRepFilter(rep)}>
                {rep}
              </button>
            ))}
          </div>

          {dayOptions.length > 0 && (
            <div className="rep-pills day-pills" role="group" aria-label="Day">
              <button className={activeDay === 'all' ? 'pill-active' : ''} aria-pressed={activeDay === 'all'} onClick={() => setDayFilter('all')}>
                All days
              </button>
              {dayOptions.map((iso) => (
                <button key={iso} className={activeDay === iso ? 'pill-active' : ''} aria-pressed={activeDay === iso} onClick={() => setDayFilter(iso)}>
                  {formatDay(iso)}
                  {iso === todayIso && ' (today)'}
                </button>
              ))}
            </div>
          )}

          <div className="plan-summary">
            <div className="plan-summary-stat">
              <strong>{shownTotals.stops}</strong> stops
            </div>
            <div className="plan-summary-stat">
              <strong>{shownTotals.miles}</strong> mi
            </div>
            <div className="plan-summary-stat">
              est. <strong>{formatMoney(shownTotals.est_revenue)}</strong>
            </div>
            <div className="plan-summary-meta">
              {view === 'suggested' ? (
                'Suggested route -- recalculated from the latest visits, not saved'
              ) : (
                <>
                  {changesSummary(plan.changes) ?? 'Matches the suggested route'}
                  {' · '}
                  Last edited {formatTimestamp(plan.updated_at)}
                </>
              )}
            </div>
          </div>

          {view === 'plan' && (visitedCount > 0 || noLongerDueCount > 0 || plan.newly_due.length > 0) && (
            <div className="plan-notices">
              {visitedCount > 0 && (
                <div className="plan-notice plan-notice-info">
                  <Icon name="check" /> {visitedCount} {visitedCount === 1 ? 'stop has' : 'stops have'} already
                  been visited this week.
                </div>
              )}
              {noLongerDueCount > 0 && (
                <div className="plan-notice plan-notice-warning">
                  <Icon name="warning" /> {noLongerDueCount} {noLongerDueCount === 1 ? 'stop is' : 'stops are'} no
                  longer due this week.
                </div>
              )}
              {plan.newly_due.length > 0 && (
                <details className="plan-notice plan-notice-warning">
                  <summary>
                    <Icon name="warning" /> {plan.newly_due.length}{' '}
                    {plan.newly_due.length === 1 ? 'account has' : 'accounts have'} come due but{' '}
                    {plan.newly_due.length === 1 ? "isn't" : "aren't"} in this plan.
                  </summary>
                  <ul>
                    {plan.newly_due.map((a) => (
                      <li key={a.account_id}>
                        {a.skipped_last_week && <span className="plan-badge plan-badge-warn">Skipped last week</span>}{' '}
                        <strong>{a.account_name}</strong> ({a.city}, {a.rep_name}) -- {a.reason}
                        {a.cannot_route && <span className="plan-unscheduled-detail"> Can't be routed: {a.cannot_route}</span>}
                        {isEditing && !a.cannot_route && (
                          <Button
                            variant="ghost"
                            className="btn-compact"
                            onClick={() => addStop(a.rep_name, a.account_id)}
                            disabled={busy}
                          >
                            Add to plan
                          </Button>
                        )}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )}

          {view === 'plan' && plan.unscheduled === null && !plan.is_past && (
            <div className="plan-notice plan-notice-warning">
              <Icon name="warning" /> This plan was saved before due accounts that don't fit were recorded with it.
              Reset it to suggested to list them.
            </div>
          )}
          {(view === 'plan' ? plan.unscheduled : suggestion?.unscheduled)?.length ? (
            <UnscheduledList
              entries={(view === 'plan' ? plan.unscheduled : suggestion?.unscheduled) ?? []}
              canAdd={isEditing}
              canDeactivate={!plan.is_past}
              busy={busy}
              onAdd={(u) => addStop(u.rep_name, u.account_id)}
              onCover={acceptCover}
              onDeactivate={deactivateAccount}
            />
          ) : null}

          {weekReview && <WeekReview review={weekReview} isPast={plan.is_past} />}

          {repNames.length === 0 && <EmptyState icon="route" title="No stops are due this week." />}

          {repNames.length > 0 && (
            <>
              <div className="map-legend">
                {repNames.map((repName, i) => (
                  <span key={repName} className="map-legend-item">
                    <span className="map-legend-dot" style={{ background: REP_COLORS[i % REP_COLORS.length] }} />
                    {repName}
                  </span>
                ))}
              </div>
              <RouteMap routes={toRoutesByRep(display, repNames, activeDay)} />
            </>
          )}

          <div className="route-columns">
            {repNames.map((repName) => {
              const repDays = daysFor(repName)
              const totals = sumDays(repDays)
              const tenure = repsByName.get(repName)?.tenure_label
              return (
                <div key={repName} className="route-card">
                  <h2>
                    {repName} <span className="route-count">({totals.stops} stops)</span>
                  </h2>
                  <div className="route-rep-totals">
                    {totals.miles} mi · est. {formatMoney(totals.est_revenue)}
                    {activeDay === 'all' && repDays.length > 0 && ` · ${repDays.length} ${repDays.length === 1 ? 'day' : 'days'}`}
                  </div>
                  {tenure && <div className="route-rep-tenure">With company: {tenure}</div>}
                  {repDays.map((day) => {
                    const stops = display.routes[repName].filter((s) => s.day_date === day.day_date)
                    return (
                  <section key={day.day_date ?? 'no-day'} className="route-day" aria-label={`${repName}, ${day.day_label ?? 'no day set'}`}>
                  <h3 className="route-day-header">
                    <span className="route-day-name">
                      {day.day_label ?? 'No day set'}
                      {day.day_date === todayIso && <span className="route-day-today">Today</span>}
                    </span>
                    <span className="route-day-totals">
                      {day.stops} {day.stops === 1 ? 'stop' : 'stops'} · {day.miles} mi
                      {day.loop_miles != null && ` (${day.loop_miles} mi round trip)`} · est. {formatMoney(day.est_revenue)}
                      {day.start && day.back_at && ` · ${day.start} - back about ${day.back_at}`}
                    </span>
                  </h3>
                  {canSendDays && day.day_label && (
                    <SendDayToRep
                      repName={repName}
                      dayLabel={day.day_label}
                      onPrint={day.day_date ? () => setSheets({ reps: [repName], day: day.day_date as string }) : undefined}
                      stops={stops}
                      dropIns={day.day_date ? (prospectsByDay?.[dayKey(repName, day.day_date)] ?? []) : []}
                    />
                  )}
                  {prospectsByDay && day.day_date && (
                    <DayProspects prospects={prospectsByDay[dayKey(repName, day.day_date)] ?? []} stops={stops} />
                  )}
                  {(day.stops > day.usual_max_stops ||
                    !day.is_usual_work_day ||
                    day.rep_day_off ||
                    day.runs_past_end ||
                    day.over_day_limit) && (
                    <div className="plan-stop-badges route-day-flags">
                      {day.stops > day.usual_max_stops && (
                        <span className="plan-badge plan-badge-warn">
                          Heavy day: usually up to {day.usual_max_stops} stops
                        </span>
                      )}
                      {!day.is_usual_work_day && (
                        <span className="plan-badge plan-badge-warn">Not one of the rep's work days this week</span>
                      )}
                      {day.rep_day_off && (
                        <span className="plan-badge plan-badge-warn">Rep marked unavailable: move these stops or reset</span>
                      )}
                      {day.over_day_limit && (
                        <span className="plan-badge plan-badge-warn">
                          Over {day.day_limit_miles} mi ({day.loop_miles} mi round trip): move a stop or reset
                        </span>
                      )}
                      {day.runs_past_end && (
                        <span className="plan-badge plan-badge-warn">
                          Runs past {day.end} (back about {day.back_at}): move a stop or reset
                        </span>
                      )}
                    </div>
                  )}
                  <ol className="route-list">
                    {stops.map((stop) => {
                      const due = dueLabel(stop, display.week_start)
                      return (
                        <li
                          key={stop.stop_id ?? stop.account_id}
                          className={stop.visited_this_week ? 'plan-stop-visited' : undefined}
                        >
                          <div className="route-stop-header">
                            <span className="route-stop-name">
                              {stop.locked && (
                                <span title="Locked in place" className="plan-stop-lock">
                                  <Icon name="lock" width={14} height={14} />
                                  <span className="sr-only">Locked: </span>
                                </span>
                              )}
                              {stop.account_name}
                            </span>
                            <span className="route-stop-distance">{stop.distance_from_previous_miles}mi</span>
                          </div>
                          <div className="route-stop-city">
                            {stop.city}
                            {due && <span className="plan-stop-due"> · {due}</span>}
                            {stop.arrival_time && <span className="plan-stop-arrival"> · arrives ~{stop.arrival_time}</span>}
                            {stop.receiving_hours && <span className="plan-stop-arrival"> · receives {stop.receiving_hours}</span>}
                          </div>
                          <div className="plan-stop-badges">
                            {stop.activity_type && stop.activity_type !== 'sales_visit' && (
                              <span className="plan-badge plan-badge-activity">{ACTIVITY_LABELS[stop.activity_type]}</span>
                            )}
                            {stop.manually_added && <span className="plan-badge">Added</span>}
                            {stop.restriction_broken && (
                              <span className="plan-badge plan-badge-warn">{stop.restriction_broken}</span>
                            )}
                            {stop.covering_for && (
                              <span className="plan-badge">Covering for {stop.covering_for}</span>
                            )}
                            {stop.outside_service_area_miles != null && (
                              <span className="plan-badge plan-badge-warn">
                                Outside service area: {stop.outside_service_area_miles} mi
                              </span>
                            )}
                            {stop.visited_this_week && <span className="plan-badge plan-badge-good">Visited ✓</span>}
                            {stop.no_longer_due && <span className="plan-badge plan-badge-warn">No longer due</span>}
                          </div>
                          <div className="route-stop-reason">{stop.reason}</div>
                          {isEditing && stop.stop_id !== undefined && (
                            <PlanStopActions
                              stop={stop as PlanStop}
                              isFirst={stop.day_stop_order === 1}
                              isLast={stop.day_stop_order === stops.length}
                              otherDays={weekDays.filter((iso) => iso !== stop.day_date)}
                              onMoveToDay={moveStopToDay}
                              busy={busy}
                              onToggleLock={(s) =>
                                applyEdit((id) => updateWeekPlanStop(id, s.stop_id, { locked: !s.locked }))
                              }
                              onMove={moveStop}
                              onRemove={(s) => applyEdit((id) => removeWeekPlanStop(id, s.stop_id))}
                              onSetActivity={(s, activity) =>
                                applyEdit((id) => updateWeekPlanStop(id, s.stop_id, { activity_type: activity }))
                              }
                            />
                          )}
                        </li>
                      )
                    })}
                  </ol>
                  </section>
                    )
                  })}
                  {isEditing && (
                    <AddStopForm
                      key={activeDay}
                      candidates={addCandidates}
                      weekDays={weekDays}
                      defaultDay={activeDay === 'all' ? '' : activeDay}
                      disabled={busy}
                      onAdd={(accountId, dayDate) => addStop(repName, accountId, dayDate)}
                    />
                  )}
                </div>
              )
            })}
          </div>

          {isEditing && plan.removed_stops.length > 0 && (
            <div className="plan-removed">
              <h3>Removed stops</h3>
              <ul>
                {plan.removed_stops.map((s) => (
                  <li key={s.stop_id}>
                    <span>
                      <strong>{s.account_name}</strong> ({s.city}, {s.rep_name})
                    </span>
                    <Button
                      variant="ghost"
                      className="btn-compact"
                      onClick={() => applyEdit((id) => restoreWeekPlanStop(id, s.stop_id))}
                      disabled={busy}
                    >
                      Restore
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
      {sheets && plan && canSendDays && (
        <RouteSheets plan={plan} initialReps={sheets.reps} initialDay={sheets.day} onClose={closeSheets} />
      )}
    </div>
  )
}

// The order the backend lists reasons in (S-3.2).
const UNSCHEDULED_ORDER: UnscheduledAccount['reason'][] = [
  'over_capacity',
  'delivery_restrictions',
  'outside_service_area',
  'rep_inactive',
  'no_location',
]

// Due accounts that aren't on a route this week, grouped by why (S-3.2,
// S-3.7). Accounts that only lacked room can be added; one outside the
// service area can be added anyway or deactivated -- the manager decides.
function UnscheduledList({
  entries,
  canAdd,
  canDeactivate,
  busy,
  onAdd,
  onCover,
  onDeactivate,
}: {
  entries: UnscheduledAccount[]
  canAdd: boolean
  canDeactivate: boolean
  busy: boolean
  onAdd: (account: UnscheduledAccount) => void
  onCover: (account: UnscheduledAccount) => void
  onDeactivate: (account: UnscheduledAccount) => void
}) {
  const groups = UNSCHEDULED_ORDER.flatMap((reason) => {
    const byLabel = new Map<string, UnscheduledAccount[]>()
    for (const entry of entries) {
      if (entry.reason !== reason) continue
      const group = byLabel.get(entry.reason_label) ?? []
      group.push(entry)
      byLabel.set(entry.reason_label, group)
    }
    return [...byLabel.values()]
  })
  // A "No location" account being placed right here (S-1.8), and what was saved.
  const [locating, setLocating] = useState<number | null>(null)
  const [placed, setPlaced] = useState<Record<number, string>>({})
  return (
    <section className="plan-unscheduled" aria-labelledby="plan-unscheduled-heading">
      <h3 id="plan-unscheduled-heading">
        Not scheduled this week <span className="route-count">({entries.length})</span>
      </h3>
      <p className="dashboard-hint">Due accounts that aren't on a route, and why.</p>
      {groups.map((group) => (
        <details key={group[0].reason_label} className="plan-unscheduled-group" open={group[0].reason === 'over_capacity'}>
          <summary>
            {group[0].reason_label} ({group.length})
          </summary>
          <ul>
            {group.map((u) => (
              <li key={u.account_id}>
                <span>
                  <strong>{u.account_name}</strong> ({u.city}, {u.rep_name}
                  {u.grade ? `, grade ${u.grade}` : ''}){' '}
                  <span className="plan-unscheduled-detail">{u.detail}</span>
                  {u.over_capacity_last_week && (
                    <span className="plan-badge plan-badge-warn">Also over capacity last week</span>
                  )}
                  {u.cover_suggestion && (
                    <span className="plan-unscheduled-cover">
                      {' '}
                      Suggested: {u.cover_suggestion.rep_name} · {u.cover_suggestion.day_label} · +
                      {u.cover_suggestion.extra_miles} mi
                    </span>
                  )}
                  {u.cover_suggestion === null && (
                    <span className="plan-unscheduled-cover"> No other rep has room nearby this week.</span>
                  )}
                </span>
                {canAdd && u.cover_suggestion && (
                  <Button variant="secondary" className="btn-compact" onClick={() => onCover(u)} disabled={busy}>
                    Add to {u.cover_suggestion.rep_name} ({u.cover_suggestion.day_label})
                  </Button>
                )}
                {canAdd && (u.reason === 'over_capacity' || u.reason === 'delivery_restrictions') && (
                  <Button variant="ghost" className="btn-compact" onClick={() => onAdd(u)} disabled={busy}>
                    Add to plan
                  </Button>
                )}
                {u.reason === 'no_location' && !placed[u.account_id] && locating !== u.account_id && (
                  <Button
                    variant="ghost"
                    className="btn-compact"
                    onClick={() => setLocating(u.account_id)}
                    aria-label={`Set location of ${u.account_name}`}
                  >
                    Set location
                  </Button>
                )}
                {placed[u.account_id] && <span className="plan-unscheduled-cover">{placed[u.account_id]}</span>}
                {locating === u.account_id && (
                  <LocationEditor
                    account={{
                      id: u.account_id,
                      name: u.account_name,
                      street_address: u.street_address ?? null,
                      city: u.city,
                      zip_code: u.zip_code ?? null,
                    }}
                    onSaved={(saved) => {
                      setLocating(null)
                      setPlaced({
                        ...placed,
                        [u.account_id]: saved.outside_service_area
                          ? `Location saved: ${saved.miles_from_keel_farms} mi out, outside the service area.`
                          : 'Location saved -- reset the plan to route it.',
                      })
                    }}
                    onCancel={() => setLocating(null)}
                  />
                )}
                {u.reason === 'outside_service_area' && (
                  <>
                    {canAdd && (
                      <Button variant="ghost" className="btn-compact" onClick={() => onAdd(u)} disabled={busy}>
                        Add anyway
                      </Button>
                    )}
                    {canDeactivate && (
                      <ConfirmButton
                        variant="ghost"
                        className="btn-compact"
                        confirmLabel="Confirm deactivate?"
                        onConfirm={() => onDeactivate(u)}
                        disabled={busy}
                        title="Take the account off routes and the dashboard; its history is kept and it can be reactivated in Manage Accounts"
                      >
                        Deactivate account
                      </ConfirmButton>
                    )}
                  </>
                )}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  )
}

// Copies the day's message for the manager to paste into a text or email,
// and links the route so they can check it in Google Maps first. If the
// browser won't allow the clipboard, the message is shown to copy by hand.
function SendDayToRep({
  repName,
  dayLabel,
  stops,
  dropIns,
  onPrint,
}: {
  repName: string
  dayLabel: string
  stops: MessageStop[]
  dropIns: DropIn[]
  // Opens the print preview on just this rep's day.
  onPrint?: () => void
}) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'manual'>('idle')
  const message = repDayMessage(repName, dayLabel, stops, dropIns)
  const links = dayRouteLinks(stops)

  async function copy() {
    try {
      await navigator.clipboard.writeText(message)
      setCopyState('copied')
    } catch {
      setCopyState('manual')
    }
  }

  return (
    <div className="route-day-send">
      <Button variant="secondary" className="btn-compact" onClick={copy} aria-label={`Copy for rep: ${repName}, ${dayLabel}`}>
        Copy for rep
      </Button>
      {onPrint && (
        <Button variant="secondary" className="btn-compact" onClick={onPrint} aria-label={`Print ${dayLabel} for ${repName}`}>
          Print
        </Button>
      )}
      {links.map((link, i) => (
        <a
          key={link.href}
          href={link.href}
          target="_blank"
          rel="noreferrer"
          className="route-day-map-link"
          title={`Open stops ${link.firstStop}-${link.lastStop} in Google Maps`}
        >
          {links.length === 1 ? 'Google Maps' : `Map ${i + 1}`}
        </a>
      ))}
      <span role="status" className="route-day-send-status">
        {copyState === 'copied' && 'Copied. Paste it into a text or email.'}
      </span>
      {copyState === 'manual' && (
        <textarea
          className="route-day-message"
          readOnly
          value={message}
          rows={Math.min(stops.length + 5, 16)}
          aria-label={`Message for ${repName}, ${dayLabel}`}
          onFocus={(e) => e.currentTarget.select()}
        />
      )}
    </div>
  )
}

function percent(share: number | null): string {
  return share === null ? '--' : `${Math.round(share * 100)}%`
}

// The plan against the visits Mobisoft logged for the week. Stops are only
// called skipped once the imported data covers the whole week.
function WeekReview({ review, isPast }: { review: PlanReview; isPast: boolean }) {
  const through = review.data_through ? formatDay(review.data_through) : null
  if (review.coverage === 'none') {
    return (
      <p className="dashboard-hint week-review-pending">
        How the week went: no Mobisoft visits imported for this week yet
        {through ? ` (the data runs through ${through})` : ''}.
      </p>
    )
  }
  const complete = review.coverage === 'complete'
  const missedLabel = complete ? 'Skipped' : 'Not visited yet'
  return (
    <section className="week-review" aria-label="How the week went">
      <h3>
        How the week went{' '}
        <span className="week-review-headline">
          {review.overall.visited} of {review.overall.planned} planned stops visited ({percent(review.overall.completion)})
        </span>
      </h3>
      {!complete && (
        <p className="dashboard-hint">
          The Mobisoft data runs through {through}, so later visits aren't counted yet.
        </p>
      )}
      <table className="week-review-table">
        <thead>
          <tr>
            <th scope="col">Rep</th>
            <th scope="col">Visited</th>
            <th scope="col">{missedLabel}</th>
            <th scope="col">Off-plan visits</th>
            <th scope="col">Zero-sale visits</th>
            <th scope="col">Sales logged</th>
          </tr>
        </thead>
        <tbody>
          {review.by_rep.map((r) => (
            <tr key={r.rep_name}>
              <th scope="row">{r.rep_name}</th>
              <td>
                {r.visited} of {r.planned} ({percent(r.completion)})
              </td>
              <td>{r.not_visited}</td>
              <td title={r.off_plan_accounts.join(', ')}>{r.off_plan_visits}</td>
              <td>
                {r.zero_sale_visits} of {r.visits_logged}
              </td>
              <td>{formatMoney(r.sales_logged)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {review.not_visited.length > 0 && (
        <details className="week-review-missed">
          <summary>
            {missedLabel} ({review.not_visited.length})
            {complete && !isPast && ' -- these are carried into next week'}
          </summary>
          <ul>
            {review.not_visited.map((s) => (
              <li key={s.account_id}>
                <strong>{s.account_name}</strong> ({s.city}, {s.rep_name}
                {s.day_label ? `, ${s.day_label}` : ''})
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

// The prospects worth a drop-in on one day, each placed on the route.
function DayProspects({ prospects, stops }: { prospects: OnTheWayProspect[]; stops: MessageStop[] }) {
  if (prospects.length === 0) {
    return <p className="route-day-prospects-none">No prospects within {MAX_DETOUR_MILES} extra miles of this day.</p>
  }
  return (
    <div className="route-day-prospects">
      <span className="route-day-prospects-title">On the way, not customers yet:</span>
      <ul>
        {prospects.map((p) => (
          <li key={p.prospect_id} title={`${p.reason} ${p.next_step ?? ''}`.trim()}>
            <strong>{p.name}</strong> ({p.account_type.replace('_', ' ')}, {p.city}) · {dropInPlace(p.after_stop, stops)} ·{' '}
            {extraMilesLabel(p.extra_miles)}
            <TierBadge tier={p.tier} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function PlanStopActions({
  stop,
  isFirst,
  isLast,
  otherDays,
  busy,
  onToggleLock,
  onMove,
  onMoveToDay,
  onRemove,
  onSetActivity,
}: {
  stop: PlanStop
  // First / last stop of its day: Up and Down reorder within the day, and
  // the day list is how a stop changes days.
  isFirst: boolean
  isLast: boolean
  otherDays: string[]
  busy: boolean
  onToggleLock: (stop: PlanStop) => void
  onMove: (stop: PlanStop, direction: -1 | 1) => void
  onMoveToDay: (stop: PlanStop, dayDate: string) => void
  onRemove: (stop: PlanStop) => void
  onSetActivity: (stop: PlanStop, activity: ActivityType) => void
}) {
  // A locked stop stays put until it's unlocked -- the backend refuses to
  // move or remove it, so those controls are greyed out here and only
  // Unlock stays active.
  const lockedTitle = stop.locked ? 'Locked -- unlock to move or remove' : undefined
  return (
    <div className="plan-stop-actions">
      <Button variant="ghost" className="btn-compact" onClick={() => onToggleLock(stop)} disabled={busy}>
        <Icon name={stop.locked ? 'unlock' : 'lock'} /> {stop.locked ? 'Unlock' : 'Lock'}
      </Button>
      <Button
        variant="ghost"
        className="btn-compact"
        onClick={() => onMove(stop, -1)}
        disabled={busy || isFirst || stop.locked}
        title={lockedTitle}
        aria-label={`Move ${stop.account_name} up`}
      >
        <Icon name="chevron-up" /> Up
      </Button>
      <Button
        variant="ghost"
        className="btn-compact"
        onClick={() => onMove(stop, 1)}
        disabled={busy || isLast || stop.locked}
        title={lockedTitle}
        aria-label={`Move ${stop.account_name} down`}
      >
        <Icon name="chevron-down" /> Down
      </Button>
      <select
        className="plan-stop-day-select"
        value=""
        onChange={(e) => e.target.value && onMoveToDay(stop, e.target.value)}
        disabled={busy || stop.locked}
        title={lockedTitle}
        aria-label={`Move ${stop.account_name} to another day`}
      >
        <option value="">Move to...</option>
        {otherDays.map((iso) => (
          <option key={iso} value={iso}>
            {formatDay(iso)}
          </option>
        ))}
      </select>
      {/* A label, not a move: allowed on a locked stop too. */}
      <select
        className="plan-stop-day-select"
        value={stop.activity_type ?? 'sales_visit'}
        onChange={(e) => onSetActivity(stop, e.target.value as ActivityType)}
        disabled={busy}
        aria-label={`Activity for ${stop.account_name}`}
      >
        {(Object.keys(ACTIVITY_LABELS) as ActivityType[]).map((key) => (
          <option key={key} value={key}>
            {ACTIVITY_LABELS[key]}
          </option>
        ))}
      </select>
      <ConfirmButton
        className="btn-compact"
        confirmLabel="Confirm remove?"
        onConfirm={() => onRemove(stop)}
        disabled={busy || stop.locked}
        title={lockedTitle}
        aria-label={`Remove ${stop.account_name}`}
      >
        <Icon name="x" /> Remove
      </ConfirmButton>
    </div>
  )
}
