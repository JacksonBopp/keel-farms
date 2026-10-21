import { useEffect, useState } from 'react'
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
import { downloadCsv } from '../csv'
import type { AccountRecommendation, RepInfo, RoutePlanDetail, RoutePlanStop, RoutesByRep } from '../types'
import { RouteMap } from './RouteMap'
import { Button } from './ui/Button'
import { ConfirmButton } from './ui/ConfirmButton'
import { EmptyState } from './ui/EmptyState'
import { Icon } from './ui/Icon'
import { sortRepNames } from '../repOrder'

const PLANNING_WINDOW_OPTIONS = [
  { label: 'Next 7 days', value: 7 },
  { label: 'Next 14 days', value: 14 },
]

type CsvRow = {
  rep: string
  stop_order: number
  account_name: string
  address: string
  city: string
  locked: string
  manually_added: string
}

const CSV_COLUMNS: { key: keyof CsvRow; header: string }[] = [
  { key: 'rep', header: 'Rep' },
  { key: 'stop_order', header: 'Stop #' },
  { key: 'account_name', header: 'Account' },
  { key: 'address', header: 'Address' },
  { key: 'city', header: 'City' },
  { key: 'locked', header: 'Locked' },
  { key: 'manually_added', header: 'Manually Added' },
]

function flattenPlanForExport(plan: RoutePlanDetail): CsvRow[] {
  return Object.entries(plan.routes).flatMap(([rep, stops]) =>
    stops.map((stop) => ({
      rep,
      stop_order: stop.stop_order,
      account_name: stop.account_name,
      address: stop.street_address ?? '',
      city: stop.city,
      locked: stop.locked ? 'Yes' : 'No',
      manually_added: stop.manually_added ? 'Yes' : 'No',
    })),
  )
}

// Feeds the same RouteMap used by the read-only Routes tab -- filters out
// stops without a resolved address (real imported accounts pending
// geocoding, same as everywhere else in this app) rather than fabricating
// coordinates for them.
function planToRoutesByRep(plan: RoutePlanDetail): RoutesByRep {
  const result: RoutesByRep = {}
  for (const [rep, stops] of Object.entries(plan.routes)) {
    const geocoded = stops.filter(
      (s): s is RoutePlanStop & { latitude: number; longitude: number } => s.latitude !== null && s.longitude !== null,
    )
    result[rep] = {
      stops: geocoded.map((s) => ({
        account_id: s.account_id,
        account_name: s.account_name,
        city: s.city,
        street_address: s.street_address,
        latitude: s.latitude,
        longitude: s.longitude,
        days_since_last_visit: null,
        recommendation: s.locked ? 'locked' : 'planned',
        grade: null,
        grade_action: '',
        reason: s.manually_added ? 'Manually added stop.' : 'Generated stop.',
        distance_from_previous_miles: 0,
        stop_order: s.stop_order,
        effective_interval_days: null,
        override_weekday: null,
        override_weekday_enforced: false,
      })),
      route_geometry: null,
    }
  }
  return result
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
      <select value={selected} onChange={(e) => setSelected(e.target.value)} disabled={disabled}>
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

export function PlanView() {
  const [plan, setPlan] = useState<RoutePlanDetail | null>(null)
  const [reps, setReps] = useState<RepInfo[]>([])
  const [accounts, setAccounts] = useState<AccountRecommendation[]>([])
  const [planningDays, setPlanningDays] = useState(7)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    fetchReps()
      .then(setReps)
      .catch(() => setReps([]))
    fetchAccountRecommendations()
      .then(setAccounts)
      .catch(() => setAccounts([]))
  }, [])

  async function withBusy(action: () => Promise<RoutePlanDetail>) {
    setBusy(true)
    setError(null)
    try {
      setPlan(await action())
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function handleCreate() {
    withBusy(() => createRoutePlan(undefined, planningDays))
  }

  function handleLock(stopId: number, locked: boolean) {
    if (!plan) return
    withBusy(() => updatePlanStop(plan.id, stopId, { locked }))
  }

  function handleMove(stops: RoutePlanStop[], stopId: number, direction: -1 | 1) {
    if (!plan) return
    const index = stops.findIndex((s) => s.stop_id === stopId)
    const newPosition = index + 1 + direction
    if (newPosition < 1 || newPosition > stops.length) return
    withBusy(() => updatePlanStop(plan.id, stopId, { position: newPosition }))
  }

  function handleRemove(stopId: number) {
    if (!plan) return
    withBusy(() => removePlanStop(plan.id, stopId))
  }

  function handleAddStop(repName: string, accountId: number) {
    if (!plan) return
    const rep = reps.find((r) => r.name === repName)
    if (!rep) return
    withBusy(() => addPlanStop(plan.id, { rep_id: rep.id, account_id: accountId }))
  }

  function handleReoptimize() {
    if (!plan) return
    withBusy(() => reoptimizePlan(plan.id))
  }

  function handleApprove() {
    if (!plan) return
    withBusy(() => approvePlan(plan.id))
  }

  const isApproved = plan?.status === 'approved'
  const repNames = plan ? sortRepNames(Object.keys(plan.routes)) : []

  return (
    <div className="dashboard">
      <div className="filters">
        <select value={planningDays} onChange={(e) => setPlanningDays(Number(e.target.value))} disabled={busy}>
          {PLANNING_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <Button variant="primary" onClick={handleCreate} disabled={busy}>
          {plan ? 'Create New Plan' : 'Create Plan'}
        </Button>
        {plan && (
          <>
            <Button variant="secondary" onClick={handleReoptimize} disabled={busy || isApproved}>
              Re-optimize
            </Button>
            {isApproved ? (
              <Button variant="secondary" disabled>
                <Icon name="check" /> Approved
              </Button>
            ) : (
              <ConfirmButton
                variant="primary"
                confirmLabel="Confirm Approve?"
                onConfirm={handleApprove}
                disabled={busy}
              >
                Approve Plan
              </ConfirmButton>
            )}
            <Button
              className="export-button"
              onClick={() => downloadCsv('keel-farms-plan.csv', flattenPlanForExport(plan), CSV_COLUMNS)}
              disabled={repNames.length === 0}
            >
              Export CSV
            </Button>
          </>
        )}
      </div>

      {error && <EmptyState tone="error" title={error} />}

      {!plan && !error && (
        <EmptyState
          icon="clipboard"
          title="No plan yet"
          hint="Create a plan from the current recommendations to start adjusting stops."
        />
      )}

      {plan && (
        <>
          {isApproved && <p className="dashboard-hint">This plan is approved and can no longer be edited.</p>}
          {repNames.length > 0 && <RouteMap routes={planToRoutesByRep(plan)} />}

          <div className="route-columns">
            {repNames.map((repName) => {
              const stops = plan.routes[repName]
              const candidates = accounts.filter(
                (a) => !stops.some((s) => s.account_id === a.account_id),
              )
              return (
                <div key={repName} className="route-card">
                  <h2>
                    {repName} <span className="route-count">({stops.length} stops)</span>
                  </h2>
                  <ol className="route-list">
                    {stops.map((stop) => (
                      <li key={stop.stop_id}>
                        <div className="route-stop-header">
                          <span className="route-stop-name">
                            {stop.locked && (
                              <span title="Locked">
                                <Icon name="lock" width={14} height={14} />
                                <span className="sr-only">Locked: </span>
                              </span>
                            )}
                            {stop.account_name}
                            {stop.manually_added && ' (manual)'}
                          </span>
                        </div>
                        <div className="route-stop-city">
                          {stop.street_address ? `${stop.street_address}, ${stop.city}` : stop.city}
                        </div>
                        <div className="plan-stop-actions">
                          <Button
                            variant="ghost"
                            onClick={() => handleMove(stops, stop.stop_id, -1)}
                            disabled={busy || isApproved || stop.locked || stop.stop_order === 1}
                            title={stop.locked ? 'Locked -- unlock to move or remove' : undefined}
                          >
                            <Icon name="chevron-up" /> Up
                          </Button>
                          <Button
                            variant="ghost"
                            onClick={() => handleMove(stops, stop.stop_id, 1)}
                            disabled={busy || isApproved || stop.locked || stop.stop_order === stops.length}
                            title={stop.locked ? 'Locked -- unlock to move or remove' : undefined}
                          >
                            <Icon name="chevron-down" /> Down
                          </Button>
                          <Button
                            variant="ghost"
                            onClick={() => handleLock(stop.stop_id, !stop.locked)}
                            disabled={busy || isApproved}
                          >
                            <Icon name={stop.locked ? 'unlock' : 'lock'} /> {stop.locked ? 'Unlock' : 'Lock'}
                          </Button>
                          <ConfirmButton
                            variant="danger"
                            onConfirm={() => handleRemove(stop.stop_id)}
                            disabled={busy || isApproved || stop.locked}
                            title={stop.locked ? 'Locked -- unlock to move or remove' : undefined}
                          >
                            <Icon name="x" /> Remove
                          </ConfirmButton>
                        </div>
                      </li>
                    ))}
                  </ol>
                  <AddStopForm
                    candidates={candidates}
                    disabled={busy || isApproved}
                    onAdd={(accountId) => handleAddStop(repName, accountId)}
                  />
                </div>
              )
            })}
          </div>
        </>
      )}
    </div>
  )
}
