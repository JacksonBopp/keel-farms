import { useEffect, useState } from 'react'
import { fetchReps, fetchRoutes } from '../api'
import type { RepInfo, RoutesByRep } from '../types'

const PLANNING_WINDOW_OPTIONS = [
  { label: 'Next 7 days', value: 7 },
  { label: 'Next 14 days', value: 14 },
]

export function RoutesView() {
  const [routes, setRoutes] = useState<RoutesByRep | null>(null)
  const [reps, setReps] = useState<RepInfo[]>([])
  const [error, setError] = useState<string | null>(null)
  const [planningDays, setPlanningDays] = useState(7)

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
    return (
      <div className="dashboard-empty">
        <p>Could not load routes: {error}</p>
      </div>
    )
  }

  if (!routes) {
    return <div className="dashboard-empty">Loading routes...</div>
  }

  const repsByName = new Map(reps.map((r) => [r.name, r]))
  const repNames = Object.keys(routes).sort()

  return (
    <div className="dashboard">
      <div className="filters">
        <select value={planningDays} onChange={(e) => setPlanningDays(Number(e.target.value))}>
          {PLANNING_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>

      {repNames.length === 0 && (
        <p className="dashboard-hint">No stops are due in this planning window.</p>
      )}

      <div className="route-columns">
        {repNames.map((repName) => {
          const stops = routes[repName]
          const tenure = repsByName.get(repName)?.tenure_label
          return (
            <div key={repName} className="route-card">
              <h2>
                {repName} <span className="route-count">({stops.length} stops)</span>
              </h2>
              {tenure && <div className="route-rep-tenure">With company: {tenure}</div>}
              <ol className="route-list">
                {stops.map((stop) => (
                  <li key={stop.account_id}>
                    <div className="route-stop-header">
                      <span className="route-stop-name">{stop.account_name}</span>
                      <span className="route-stop-distance">
                        {stop.distance_from_previous_miles}mi
                      </span>
                    </div>
                    <div className="route-stop-city">{stop.city}</div>
                    <div className="route-stop-reason">{stop.reason}</div>
                  </li>
                ))}
              </ol>
            </div>
          )
        })}
      </div>
    </div>
  )
}
