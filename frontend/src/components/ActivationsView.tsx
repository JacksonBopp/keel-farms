import { useEffect, useState } from 'react'
import { fetchActivationCandidates } from '../api'
import { downloadCsv } from '../csv'
import type { ActivationCandidate } from '../types'

const TIME_WINDOW_OPTIONS = [
  { label: 'Last 30 days', value: 30 },
  { label: 'Last 60 days', value: 60 },
  { label: 'Last 90 days', value: 90 },
  { label: 'Last 180 days', value: 180 },
]

const CSV_COLUMNS: { key: keyof ActivationCandidate; header: string }[] = [
  { key: 'area_label', header: 'Area' },
  { key: 'latitude', header: 'Latitude' },
  { key: 'longitude', header: 'Longitude' },
  { key: 'account_count', header: 'Accounts in Cluster' },
  { key: 'avg_sale_per_stop', header: 'Avg $/Stop' },
  { key: 'accounts_flagged_increase_frequency', header: 'Flagged for Increased Frequency' },
  { key: 'reason', header: 'Why' },
]

export function ActivationsView() {
  const [data, setData] = useState<ActivationCandidate[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lookbackDays, setLookbackDays] = useState(90)

  useEffect(() => {
    let cancelled = false
    fetchActivationCandidates(lookbackDays)
      .then((result) => {
        if (cancelled) return
        setData(result)
        setError(null)
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [lookbackDays])

  if (error) {
    return (
      <div className="dashboard-empty">
        <p>Could not load activation candidates: {error}</p>
      </div>
    )
  }

  if (!data) {
    return <div className="dashboard-empty">Loading activation candidates...</div>
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint">
        Phase 1: based on account density and sales performance only. The sponsor's own
        criteria for a good activation location also include foot traffic, local events, and
        weather -- none of which have a confirmed data source yet, so those aren't factored in.
        This flags areas with several engaged, well-performing accounts close together as
        worth a closer look, not a final answer on where to hold an event.
      </p>

      <div className="filters">
        <select value={lookbackDays} onChange={(e) => setLookbackDays(Number(e.target.value))}>
          {TIME_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-activation-candidates.csv', data, CSV_COLUMNS)}
          disabled={data.length === 0}
        >
          Export CSV
        </button>
      </div>

      {data.length === 0 ? (
        <p className="dashboard-hint">
          No cluster of accounts currently meets the minimum size for an activation candidate.
        </p>
      ) : (
        <ol className="route-list activation-list">
          {data.map((candidate, i) => (
            <li key={`${candidate.latitude},${candidate.longitude}`} className="activation-card">
              <div className="route-stop-header">
                <span className="route-stop-name">
                  #{i + 1} {candidate.area_label}
                </span>
                <span className="route-stop-distance">${candidate.avg_sale_per_stop.toFixed(0)}/stop</span>
              </div>
              <div className="route-stop-city">
                {candidate.account_count} accounts in cluster
                {candidate.accounts_flagged_increase_frequency > 0 &&
                  ` · ${candidate.accounts_flagged_increase_frequency} flagged for increased frequency`}
              </div>
              <div className="route-stop-reason">{candidate.reason}</div>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
