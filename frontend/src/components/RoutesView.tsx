import { useEffect, useState } from 'react'
import { fetchReps, fetchRoutes } from '../api'
import { downloadCsv } from '../csv'
import { REP_COLORS } from '../mapColors'
import type { RepInfo, RoutesByRep } from '../types'
import { RouteMap } from './RouteMap'
import { Button } from './ui/Button'
import { GradeBadge } from './ui/GradeBadge'
import { EmptyState } from './ui/EmptyState'
import { isFormerRep, sortRepNames } from '../repOrder'

const PLANNING_WINDOW_OPTIONS = [
  { label: 'Next 7 days', value: 7 },
  { label: 'Next 14 days', value: 14 },
]

type CsvRow = {
  rep: string
  day: number | string
  stop_order: number
  account_name: string
  address: string
  city: string
  distance_from_previous_miles: number
  reason: string
}

const CSV_COLUMNS: { key: keyof CsvRow; header: string }[] = [
  { key: 'rep', header: 'Rep' },
  { key: 'day', header: 'Day' },
  { key: 'stop_order', header: 'Stop #' },
  { key: 'account_name', header: 'Account' },
  { key: 'address', header: 'Address' },
  { key: 'city', header: 'City' },
  { key: 'distance_from_previous_miles', header: 'Distance from Previous (mi)' },
  { key: 'reason', header: 'Why' },
]

function flattenRoutesForExport(routes: RoutesByRep): CsvRow[] {
  return Object.entries(routes).flatMap(([rep, route]) =>
    route.stops.map((stop) => ({
      rep,
      day: stop.day_label ?? stop.day ?? '',
      stop_order: stop.stop_order,
      account_name: stop.account_name,
      address: stop.street_address ?? '',
      city: stop.city,
      distance_from_previous_miles: stop.distance_from_previous_miles,
      reason: stop.reason,
    })),
  )
}

export function RoutesView() {
  const [routes, setRoutes] = useState<RoutesByRep | null>(null)
  const [reps, setReps] = useState<RepInfo[]>([])
  const [error, setError] = useState<string | null>(null)
  const [planningDays, setPlanningDays] = useState(7)
  const [repFilter, setRepFilter] = useState<string>('all')

  useEffect(() => {
    fetchReps()
      .then(setReps)
      .catch(() => setReps([]))
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchRoutes(planningDays)
      .then((result) => {
        if (cancelled) return
        setRoutes(result)
        setError(null)
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [planningDays])

  if (error) {
    return <EmptyState tone="error" title={`Could not load routes: ${error}`} />
  }

  if (!routes) {
    return <EmptyState icon="route" title="Loading routes..." />
  }

  const repsByName = new Map(reps.map((r) => [r.name, r]))
  const allRepNames = sortRepNames(Object.keys(routes))
  // "All Reps" means the reps actually driving -- a former rep's leftover
  // stops stay one click away on their own pill.
  const repNames =
    repFilter === 'all' ? allRepNames.filter((r) => !isFormerRep(r)) : allRepNames.filter((r) => r === repFilter)
  const visibleRoutes = Object.fromEntries(repNames.map((r) => [r, routes[r]]))

  return (
    <div className="dashboard">
      <div className="rep-pills">
        <button
          className={repFilter === 'all' ? 'pill-active' : ''}
          onClick={() => setRepFilter('all')}
        >
          All Reps
        </button>
        {allRepNames.map((rep) => (
          <button
            key={rep}
            className={repFilter === rep ? 'pill-active' : ''}
            onClick={() => setRepFilter(rep)}
          >
            {rep}
          </button>
        ))}
      </div>

      <div className="filters">
        <select value={planningDays} onChange={(e) => setPlanningDays(Number(e.target.value))}>
          {PLANNING_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <Button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-routes.csv', flattenRoutesForExport(visibleRoutes), CSV_COLUMNS)}
          disabled={repNames.length === 0}
        >
          Export CSV
        </Button>
      </div>

      {repNames.length === 0 && (
        <EmptyState icon="route" title="No stops are due in this planning window." />
      )}

      {repNames.length > 0 && (
        <>
          <div className="map-legend">
            {repNames.map((repName, i) => (
              <span key={repName} className="map-legend-item">
                <span
                  className="map-legend-dot"
                  style={{ background: REP_COLORS[i % REP_COLORS.length] }}
                />
                {repName}
              </span>
            ))}
          </div>
          <RouteMap routes={visibleRoutes} />
        </>
      )}

      <div className="route-columns">
        {repNames.map((repName) => {
          const stops = routes[repName].stops
          const overflow = routes[repName].overflow ?? []
          const schedule = routes[repName].schedule
          const tenure = repsByName.get(repName)?.tenure_label
          return (
            <div key={repName} className="route-card">
              <h2>
                {repName} <span className="route-count">({stops.length} stops)</span>
              </h2>
              {tenure && <div className="route-rep-tenure">With company: {tenure}</div>}
              {schedule && <div className="route-rep-tenure">{schedule}</div>}
              <ol className="route-list">
                {stops.map((stop, i) => (
                  <li key={stop.account_id}>
                    {stop.day !== undefined && stop.day !== stops[i - 1]?.day && (
                      <div className="route-day-heading">
                        {stop.day_label ?? `Day ${stop.day}`}
                        <span className="route-count">
                          {' '}
                          ({stops.filter((s) => s.day === stop.day).length} stops)
                        </span>
                      </div>
                    )}
                    <div className="route-stop-header">
                      <span className="route-stop-name">
                        {stop.account_name} <GradeBadge grade={stop.grade} action={stop.grade_action} />
                      </span>
                      <span className="route-stop-distance">
                        {stop.distance_from_previous_miles}mi
                        {stop.day !== undefined && stop.day !== stops[i - 1]?.day && ' from Keel Farms'}
                      </span>
                    </div>
                    <div className="route-stop-city">
                      {stop.street_address ? `${stop.street_address}, ${stop.city}` : stop.city}
                    </div>
                    <div className="route-stop-reason">{stop.reason}</div>
                  </li>
                ))}
              </ol>
              {overflow.length > 0 && (
                <details className="route-overflow">
                  <summary>
                    {overflow.length} more due {overflow.length === 1 ? 'stop' : 'stops'} didn't fit{' '}
                    {repName}'s usual days
                  </summary>
                  <ul>
                    {overflow.map((stop) => (
                      <li key={stop.account_id}>
                        {stop.account_name} <GradeBadge grade={stop.grade} action={stop.grade_action} />
                        <span className="route-stop-city"> {stop.city}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
