import { useCallback, useEffect, useRef, useState } from 'react'
import {
  addWeekPlanStop,
  approveWeekPlan,
  fetchAccountRecommendations,
  fetchPlanWeeks,
  fetchReps,
  fetchWeekSuggestion,
  openWeekPlan,
  removeWeekPlanStop,
  reopenWeekPlan,
  reoptimizeWeekPlan,
  resetWeekPlan,
  restoreWeekPlanStop,
  updateWeekPlanStop,
} from '../api'
import { downloadCsv } from '../csv'
import { REP_COLORS } from '../mapColors'
import type {
  AccountRecommendation,
  PlanStop,
  PlanTotals,
  PlanWeek,
  RepInfo,
  RoutesByRep,
  SuggestedStop,
  WeekPlan,
  WeekSuggestion,
} from '../types'
import { RouteMap } from './RouteMap'
import { Button } from './ui/Button'
import { ConfirmButton } from './ui/ConfirmButton'
import { EmptyState } from './ui/EmptyState'
import { Icon } from './ui/Icon'

// What the page draws: either the week's saved plan or its live
// suggestion. Plan-only details (stop ids, locks, flags) are optional.
type DisplayStop = SuggestedStop &
  Partial<Pick<PlanStop, 'stop_id' | 'locked' | 'manually_added' | 'visited_this_week' | 'no_longer_due'>>

type DisplayRoute = {
  week_start: string
  routes: Record<string, DisplayStop[]>
  route_geometry: Record<string, [number, number][] | null>
  totals: { by_rep: Record<string, PlanTotals>; overall: PlanTotals }
}

// Dates arrive as plain 'YYYY-MM-DD'. Appending a local midnight avoids
// the off-by-one-day bug where `new Date('2026-10-05')` parses as UTC and
// shows as the previous day in negative UTC offsets.
function parseDay(iso: string): Date {
  return new Date(`${iso}T00:00:00`)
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
function toRoutesByRep(display: DisplayRoute, repNames: string[]): RoutesByRep {
  const result: RoutesByRep = {}
  for (const rep of repNames) {
    result[rep] = {
      stops: display.routes[rep]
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
          effective_interval_days: null,
          override_weekday: null,
          override_weekday_enforced: false,
        })),
      route_geometry: display.route_geometry[rep] ?? null,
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
  stop_order: number
  account_name: string
  city: string
  distance_from_previous_miles: number
  due_date: string
  locked: string
  reason: string
}

const CSV_COLUMNS: { key: keyof CsvRow; header: string }[] = [
  { key: 'rep', header: 'Rep' },
  { key: 'stop_order', header: 'Stop #' },
  { key: 'account_name', header: 'Account' },
  { key: 'city', header: 'City' },
  { key: 'distance_from_previous_miles', header: 'Distance from Previous (mi)' },
  { key: 'due_date', header: 'Due' },
  { key: 'locked', header: 'Locked' },
  { key: 'reason', header: 'Why' },
]

function toCsvRows(display: DisplayRoute, repNames: string[]): CsvRow[] {
  return repNames.flatMap((rep) =>
    display.routes[rep].map((s) => ({
      rep,
      stop_order: s.stop_order,
      account_name: s.account_name,
      city: s.city,
      distance_from_previous_miles: s.distance_from_previous_miles,
      due_date: s.due_date ?? '',
      locked: s.locked ? 'Yes' : '',
      reason: s.reason,
    })),
  )
}

function AddStopForm({
  candidates,
  disabled,
  onAdd,
}: {
  candidates: AccountRecommendation[]
  disabled: boolean
  onAdd: (accountId: number) => void
}) {
  const [selected, setSelected] = useState<string>('')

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
      <Button
        variant="primary"
        disabled={disabled || !selected}
        onClick={() => {
          onAdd(Number(selected))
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
  // null = whichever view the week opens on (see defaultView below).
  const [viewOverride, setViewOverride] = useState<'plan' | 'suggested' | null>(null)
  // Read-only until the manager chooses to edit -- keeps accidental
  // changes down. Only offered on plans the backend says are editable.
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [accounts, setAccounts] = useState<AccountRecommendation[]>([])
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

  function addStop(repName: string, accountId: number) {
    const rep = reps.find((r) => r.name === repName)
    if (!rep) {
      setActionError(`Couldn't find rep ${repName}`)
      return
    }
    applyEdit((id) => addWeekPlanStop(id, { rep_id: rep.id, account_id: accountId }))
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
  const repNames = repFilter === 'all' ? allRepNames : allRepNames.filter((r) => r === repFilter)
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

  const exportButton = plan && display && (
    <Button
      className="export-button"
      onClick={() =>
        downloadCsv(
          `keel-farms-${view === 'plan' ? 'plan' : 'suggested-route'}-${plan.week_start}.csv`,
          toCsvRows(display, repNames),
          CSV_COLUMNS,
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
          aria-label="Previous week"
        >
          ← Prev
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
          aria-label="Next week"
        >
          Next →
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
              </>
            )}
          </div>

          {isEditing && (
            <p className="dashboard-hint">Editing -- every change saves immediately. Click Done when finished.</p>
          )}

          <div className="rep-pills">
            <button className={repFilter === 'all' ? 'pill-active' : ''} onClick={() => setRepFilter('all')}>
              All Reps
            </button>
            {allRepNames.map((rep) => (
              <button key={rep} className={repFilter === rep ? 'pill-active' : ''} onClick={() => setRepFilter(rep)}>
                {rep}
              </button>
            ))}
          </div>

          <div className="plan-summary">
            <div className="plan-summary-stat">
              <strong>{display.totals.overall.stops}</strong> stops
            </div>
            <div className="plan-summary-stat">
              <strong>{display.totals.overall.miles}</strong> mi
            </div>
            <div className="plan-summary-stat">
              est. <strong>{formatMoney(display.totals.overall.est_revenue)}</strong>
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
                        <strong>{a.account_name}</strong> ({a.city}, {a.rep_name}) -- {a.reason}
                        {isEditing && (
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
              <RouteMap routes={toRoutesByRep(display, repNames)} />
            </>
          )}

          <div className="route-columns">
            {repNames.map((repName) => {
              const stops = display.routes[repName]
              const totals = display.totals.by_rep[repName]
              const tenure = repsByName.get(repName)?.tenure_label
              return (
                <div key={repName} className="route-card">
                  <h2>
                    {repName} <span className="route-count">({stops.length} stops)</span>
                  </h2>
                  {totals && (
                    <div className="route-rep-totals">
                      {totals.miles} mi · est. {formatMoney(totals.est_revenue)}
                    </div>
                  )}
                  {tenure && <div className="route-rep-tenure">With company: {tenure}</div>}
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
                          </div>
                          <div className="plan-stop-badges">
                            {stop.manually_added && <span className="plan-badge">Added</span>}
                            {stop.visited_this_week && <span className="plan-badge plan-badge-good">Visited ✓</span>}
                            {stop.no_longer_due && <span className="plan-badge plan-badge-warn">No longer due</span>}
                          </div>
                          <div className="route-stop-reason">{stop.reason}</div>
                          {isEditing && stop.stop_id !== undefined && (
                            <PlanStopActions
                              stop={stop as PlanStop}
                              isLast={stop.stop_order === stops.length}
                              busy={busy}
                              onToggleLock={(s) =>
                                applyEdit((id) => updateWeekPlanStop(id, s.stop_id, { locked: !s.locked }))
                              }
                              onMove={moveStop}
                              onRemove={(s) => applyEdit((id) => removeWeekPlanStop(id, s.stop_id))}
                            />
                          )}
                        </li>
                      )
                    })}
                  </ol>
                  {isEditing && (
                    <AddStopForm
                      candidates={addCandidates}
                      disabled={busy}
                      onAdd={(accountId) => addStop(repName, accountId)}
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
    </div>
  )
}

function PlanStopActions({
  stop,
  isLast,
  busy,
  onToggleLock,
  onMove,
  onRemove,
}: {
  stop: PlanStop
  isLast: boolean
  busy: boolean
  onToggleLock: (stop: PlanStop) => void
  onMove: (stop: PlanStop, direction: -1 | 1) => void
  onRemove: (stop: PlanStop) => void
}) {
  return (
    <div className="plan-stop-actions">
      <Button variant="ghost" className="btn-compact" onClick={() => onToggleLock(stop)} disabled={busy}>
        <Icon name={stop.locked ? 'unlock' : 'lock'} /> {stop.locked ? 'Unlock' : 'Lock'}
      </Button>
      <Button
        variant="ghost"
        className="btn-compact"
        onClick={() => onMove(stop, -1)}
        disabled={busy || stop.stop_order === 1}
        aria-label={`Move ${stop.account_name} up`}
      >
        <Icon name="chevron-up" /> Up
      </Button>
      <Button
        variant="ghost"
        className="btn-compact"
        onClick={() => onMove(stop, 1)}
        disabled={busy || isLast}
        aria-label={`Move ${stop.account_name} down`}
      >
        <Icon name="chevron-down" /> Down
      </Button>
      <ConfirmButton
        className="btn-compact"
        confirmLabel="Confirm remove?"
        onConfirm={() => onRemove(stop)}
        disabled={busy}
        aria-label={`Remove ${stop.account_name}`}
      >
        <Icon name="x" /> Remove
      </ConfirmButton>
    </div>
  )
}
