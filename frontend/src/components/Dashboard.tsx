import { useEffect, useMemo, useState } from 'react'
import { fetchAccountRecommendations } from '../api'
import type { AccountRecommendation, RecommendationAction } from '../types'

const ACTION_LABELS: Record<RecommendationAction, string> = {
  review: 'Needs Review',
  increase_frequency: 'Increase Frequency',
  maintain: 'On Target',
  below_target: 'Below Target',
}

const ACTION_ORDER: RecommendationAction[] = [
  'review',
  'below_target',
  'maintain',
  'increase_frequency',
]

type SortKey =
  | 'avg_sale_per_stop'
  | 'zero_sale_rate'
  | 'avg_dwell_minutes'
  | 'account_name'
  | 'rep_name'
  | 'recommendation'

const TIME_WINDOW_OPTIONS = [
  { label: 'Last 30 days', value: 30 },
  { label: 'Last 60 days', value: 60 },
  { label: 'Last 90 days', value: 90 },
  { label: 'Last 180 days', value: 180 },
]

function Badge({ action }: { action: RecommendationAction }) {
  return <span className={`badge badge-${action}`}>{ACTION_LABELS[action]}</span>
}

export function Dashboard() {
  const [data, setData] = useState<AccountRecommendation[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [repFilter, setRepFilter] = useState<string>('all')
  const [actionFilter, setActionFilter] = useState<string>('all')
  const [lookbackDays, setLookbackDays] = useState(90)
  // Default: worst-off accounts first (Needs Review, then Below Target...)
  // so a manager sees what needs attention without scrolling past 100+
  // healthy accounts first.
  const [sortKey, setSortKey] = useState<SortKey>('recommendation')
  const [sortAsc, setSortAsc] = useState(true)

  useEffect(() => {
    let cancelled = false
    fetchAccountRecommendations(lookbackDays)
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

  const reps = useMemo(() => {
    if (!data) return []
    return Array.from(new Set(data.map((r) => r.rep_name))).sort()
  }, [data])

  const summary = useMemo(() => {
    if (!data || data.length === 0) return null
    const totalAccounts = data.length
    const avgSale = data.reduce((sum, r) => sum + r.avg_sale_per_stop, 0) / totalAccounts
    const avgDwell = data.reduce((sum, r) => sum + r.avg_dwell_minutes, 0) / totalAccounts
    const counts = ACTION_ORDER.reduce(
      (acc, action) => {
        acc[action] = data.filter((r) => r.recommendation === action).length
        return acc
      },
      {} as Record<RecommendationAction, number>,
    )
    return { totalAccounts, avgSale, avgDwell, counts }
  }, [data])

  const filtered = useMemo(() => {
    if (!data) return []
    let rows = data
    if (repFilter !== 'all') rows = rows.filter((r) => r.rep_name === repFilter)
    if (actionFilter !== 'all') rows = rows.filter((r) => r.recommendation === actionFilter)
    if (search.trim()) {
      const q = search.trim().toLowerCase()
      rows = rows.filter(
        (r) => r.account_name.toLowerCase().includes(q) || r.city.toLowerCase().includes(q),
      )
    }
    const sorted = [...rows].sort((a, b) => {
      if (sortKey === 'recommendation') {
        const diff = ACTION_ORDER.indexOf(a.recommendation) - ACTION_ORDER.indexOf(b.recommendation)
        return sortAsc ? diff : -diff
      }
      const av = a[sortKey]
      const bv = b[sortKey]
      if (typeof av === 'string' && typeof bv === 'string') {
        return sortAsc ? av.localeCompare(bv) : bv.localeCompare(av)
      }
      return sortAsc ? (av as number) - (bv as number) : (bv as number) - (av as number)
    })
    return sorted
  }, [data, repFilter, actionFilter, search, sortKey, sortAsc])

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      setSortAsc((prev) => !prev)
    } else {
      setSortKey(key)
      // Status defaults to "worst first" (matches the initial view);
      // numeric columns default to highest first.
      setSortAsc(key === 'recommendation')
    }
  }

  if (error) {
    return (
      <div className="dashboard-empty">
        <p>Could not load recommendations: {error}</p>
        <p className="dashboard-hint">
          Is the backend running and seeded? See README for <code>docker compose up</code> and{' '}
          <code>python -m app.db.seed</code>.
        </p>
      </div>
    )
  }

  if (!data) {
    return <div className="dashboard-empty">Loading recommendations...</div>
  }

  return (
    <div className="dashboard">
      {summary && (
        <div className="summary-cards">
          <div className="card">
            <span className="card-value">{summary.totalAccounts}</span>
            <span className="card-label">Active Accounts</span>
          </div>
          <div className="card">
            <span className="card-value">${summary.avgSale.toFixed(0)}</span>
            <span className="card-label">Avg $ / Stop (target $120)</span>
          </div>
          <div className="card">
            <span className="card-value">{summary.avgDwell.toFixed(0)}m</span>
            <span className="card-label">Avg Dwell Time</span>
          </div>
          <div className="card card-alert">
            <span className="card-value">{summary.counts.review}</span>
            <span className="card-label">Need Review</span>
          </div>
          <div className="card card-good">
            <span className="card-value">{summary.counts.increase_frequency}</span>
            <span className="card-label">Increase Frequency</span>
          </div>
        </div>
      )}

      <div className="rep-pills">
        <button
          className={repFilter === 'all' ? 'pill-active' : ''}
          onClick={() => setRepFilter('all')}
        >
          All Reps
        </button>
        {reps.map((rep) => (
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
        <input
          type="text"
          placeholder="Search account or city..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select value={actionFilter} onChange={(e) => setActionFilter(e.target.value)}>
          <option value="all">All Recommendations</option>
          {ACTION_ORDER.map((action) => (
            <option key={action} value={action}>
              {ACTION_LABELS[action]}
            </option>
          ))}
        </select>
        <select value={lookbackDays} onChange={(e) => setLookbackDays(Number(e.target.value))}>
          {TIME_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th className="sortable" onClick={() => toggleSort('account_name')}>
                Account
              </th>
              <th className="nowrap">City</th>
              <th className="sortable nowrap" onClick={() => toggleSort('rep_name')}>
                Rep
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('avg_sale_per_stop')}>
                Avg $/Stop
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('zero_sale_rate')}>
                Zero-Sale
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('avg_dwell_minutes')}>
                Dwell (min)
              </th>
              <th className="nowrap">Visits ({lookbackDays}d)</th>
              <th className="sortable nowrap" onClick={() => toggleSort('recommendation')}>
                Status
              </th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => (
              <tr key={row.account_id}>
                <td>{row.account_name}</td>
                <td className="nowrap">{row.city}</td>
                <td className="nowrap">{row.rep_name}</td>
                <td className="nowrap">${row.avg_sale_per_stop.toFixed(0)}</td>
                <td className="nowrap">{(row.zero_sale_rate * 100).toFixed(0)}%</td>
                <td className="nowrap">{row.avg_dwell_minutes.toFixed(0)}</td>
                <td className="nowrap">{row.visits_in_window}</td>
                <td className="nowrap">
                  <Badge action={row.recommendation} />
                </td>
                <td className="reason-cell">{row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {filtered.length === 0 && <p className="dashboard-hint">No accounts match these filters.</p>}
      </div>
    </div>
  )
}
