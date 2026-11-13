import { useEffect, useState } from 'react'
import { fetchOverdueAccounts } from '../api'
import type { OverdueAccounts } from '../types'

// 'Sep 9' for a YYYY-MM-DD day, read as a local date (not UTC).
function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

/** Every account past its visit cadence, most overdue first (S-2.4) --
 * including ones the accounts table leaves out because they had no visit in
 * its time window -- and the ones never visited. It follows the dashboard's
 * rep and grade filters; not the period (overdue is always as of today) or
 * the status filter (an account unvisited in the period has no status). */
export function OverduePanel({ repName, grade = 'all' }: { repName: string | 'all'; grade?: string }) {
  const [data, setData] = useState<OverdueAccounts | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchOverdueAccounts()
      .then((result) => {
        if (!cancelled) setData(result)
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (error) return <div className="plan-notice plan-notice-error">Couldn't load overdue accounts: {error}</div>
  if (!data) return null

  const mine = <T extends { rep_name: string; grade: string }>(rows: T[]) =>
    rows.filter((r) => (repName === 'all' || r.rep_name === repName) && (grade === 'all' || r.grade === grade))
  const overdue = mine(data.overdue)
  const notVisited = mine(data.not_visited)
  if (overdue.length === 0 && notVisited.length === 0) return null

  return (
    <details className="overdue-panel">
      <summary>
        Overdue ({overdue.length})
        {notVisited.length > 0 && <span className="overdue-panel-extra"> · not visited yet ({notVisited.length})</span>}
      </summary>
      {data.stale_import && data.visits_imported_through && (
        <div className="plan-notice plan-notice-warning" role="status">
          Visits imported through {shortDate(data.visits_imported_through)} ({data.import_age_days} days ago): accounts
          visited since then show as overdue until the next Mobisoft import.
        </div>
      )}
      <p className="dashboard-hint">
        Past their visit cadence (A every 7 days, B 14, C 30; new accounts 14 or 30; or a pinned interval), counted to
        today, whatever the period above. On-Demand (D) accounts are never overdue.
      </p>
      {overdue.length > 0 && (
        <div className="table-wrap" role="region" aria-label="Overdue accounts table" tabIndex={0}>
          <table className="accounts-management-table overdue-table">
            <thead>
              <tr>
                <th>Account</th>
                <th>Rep</th>
                <th>Grade</th>
                <th>Last visit</th>
                <th>Overdue</th>
              </tr>
            </thead>
            <tbody>
              {overdue.map((a) => (
                <tr key={a.account_id}>
                  <td>
                    {a.account_name}
                    <div className="dashboard-hint">{a.city}</div>
                  </td>
                  <td>{a.rep_name}</td>
                  <td>{a.grade}</td>
                  <td className="nowrap">{shortDate(a.last_visit_date)}</td>
                  <td className="nowrap">
                    <span className="badge badge-overdue">
                      {a.days_overdue} {a.days_overdue === 1 ? 'day' : 'days'} overdue
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {notVisited.length > 0 && (
        <>
          <h3 className="overdue-panel-heading">Not visited yet</h3>
          <ul className="overdue-not-visited">
            {notVisited.map((a) => (
              <li key={a.account_id}>
                {a.account_name} <span className="dashboard-hint">· {a.city} · {a.rep_name}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </details>
  )
}
