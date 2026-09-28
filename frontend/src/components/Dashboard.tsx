import { useEffect, useMemo, useState } from 'react'
import { fetchAccountRecommendations } from '../api'
import { downloadCsv } from '../csv'
import { ACTION_ORDER, compareByKey, type SortKey } from '../sortUtils'
import type { AccountRecommendation, RecommendationAction } from '../types'

const CSV_COLUMNS: { key: keyof AccountRecommendation; header: string }[] = [
  { key: 'account_name', header: 'Account' },
  { key: 'city', header: 'City' },
  { key: 'rep_name', header: 'Rep' },
  { key: 'avg_sale_per_stop', header: 'Avg $/Stop' },
  { key: 'zero_sale_rate', header: 'Zero-Sale Rate' },
  { key: 'avg_dwell_minutes', header: 'Avg Dwell (min)' },
  { key: 'visits_in_window', header: 'Visits' },
  { key: 'recommendation', header: 'Status' },
  { key: 'next_visit_due', header: 'Next Due' },
  { key: 'reason', header: 'Why' },
]

const ACTION_LABELS: Record<RecommendationAction, string> = {
  on_demand: 'On-Demand Only',
  review: 'Needs Review',
  increase_frequency: 'Increase Frequency',
  maintain: 'On Target',
  below_target: 'Below Target',
}

const SORT_OPTIONS: { key: SortKey; label: string; ascLabel: string; descLabel: string }[] = [
  { key: 'recommendation', label: 'Status', ascLabel: 'Needs Review First', descLabel: 'On Target First' },
  { key: 'account_name', label: 'Account Name', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'rep_name', label: 'Rep', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'avg_sale_per_stop', label: 'Avg $ / Stop', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'zero_sale_rate', label: 'Zero-Sale Rate', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'avg_dwell_minutes', label: 'Avg Dwell Time', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'visits_in_window', label: 'Visits', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'next_visit_due', label: 'Next Due', ascLabel: 'Soonest First', descLabel: 'Latest First' },
]

function sortOptionFor(key: SortKey) {
  return SORT_OPTIONS.find((opt) => opt.key === key)!
}

// Status defaults to worst-first, Next Due defaults to soonest-first
// (matches the initial dashboard view); everything else defaults to
// highest/most-relevant first.
function defaultDirectionFor(key: SortKey): boolean {
  return key === 'recommendation' || key === 'next_visit_due'
}

function SortArrow({ active, asc }: { active: boolean; asc: boolean }) {
  if (!active) return null
  return <span className="sort-arrow">{asc ? ' ▲' : ' ▼'}</span>
}

// Appending a local midnight time avoids the classic off-by-one-day bug
// where `new Date('2026-09-15')` parses as UTC midnight and displays as
// the previous day in negative UTC offsets.
function formatDate(iso: string | null): string {
  // Null for on_demand accounts -- no standing schedule, so there is no
  // next-due date to show.
  if (!iso) return 'On demand'
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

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
  const [statusPinIndex, setStatusPinIndex] = useState(0)
  // Secondary "then by" tiebreaker -- e.g. within each status group, order
  // by $/stop. 'none' means ties keep the API's original order.
  const [secondaryKey, setSecondaryKey] = useState<SortKey | 'none'>('avg_sale_per_stop')
  const [secondaryAsc, setSecondaryAsc] = useState(defaultDirectionFor('avg_sale_per_stop'))
  const [secondaryStatusPinIndex, setSecondaryStatusPinIndex] = useState(0)

  function selectPrimarySort(key: SortKey) {
    setSortKey(key)
    setSortAsc(defaultDirectionFor(key))
    setStatusPinIndex(0)
    if (key === secondaryKey) setSecondaryKey('none')
  }

  function selectSecondarySort(key: SortKey | 'none') {
    setSecondaryKey(key)
    if (key !== 'none') setSecondaryAsc(defaultDirectionFor(key))
    setSecondaryStatusPinIndex(0)
  }

  function cyclePrimaryDirection() {
    if (sortKey === 'recommendation') {
      setStatusPinIndex((p) => (p + 1) % ACTION_ORDER.length)
    } else {
      setSortAsc((prev) => !prev)
    }
  }

  function cycleSecondaryDirection() {
    if (secondaryKey === 'recommendation') {
      setSecondaryStatusPinIndex((p) => (p + 1) % ACTION_ORDER.length)
    } else {
      setSecondaryAsc((prev) => !prev)
    }
  }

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
    const knownDwells = data.filter((r): r is typeof r & { avg_dwell_minutes: number } => r.avg_dwell_minutes !== null)
    const avgDwell = knownDwells.length > 0 ? knownDwells.reduce((sum, r) => sum + r.avg_dwell_minutes, 0) / knownDwells.length : null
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
      const primaryDiff = compareByKey(a, b, sortKey, sortAsc, statusPinIndex)
      if (primaryDiff !== 0 || secondaryKey === 'none') return primaryDiff
      return compareByKey(a, b, secondaryKey, secondaryAsc, secondaryStatusPinIndex)
    })
    return sorted
  }, [
    data,
    repFilter,
    actionFilter,
    search,
    sortKey,
    sortAsc,
    statusPinIndex,
    secondaryKey,
    secondaryAsc,
    secondaryStatusPinIndex,
  ])

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      cyclePrimaryDirection()
    } else {
      selectPrimarySort(key)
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
            <span className="card-value">{summary.avgDwell !== null ? `${summary.avgDwell.toFixed(0)}m` : '--'}</span>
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
        <button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-accounts.csv', filtered, CSV_COLUMNS)}
          disabled={filtered.length === 0}
        >
          Export CSV
        </button>
      </div>

      <div className="sort-controls">
        <div className="sort-row">
          <label htmlFor="sort-by">Sort by</label>
          <select
            id="sort-by"
            value={sortKey}
            onChange={(e) => selectPrimarySort(e.target.value as SortKey)}
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.key} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
          <button className="sort-direction-toggle" onClick={cyclePrimaryDirection}>
            {sortKey === 'recommendation'
              ? `${ACTION_LABELS[ACTION_ORDER[statusPinIndex]]} First`
              : sortAsc
                ? sortOptionFor(sortKey).ascLabel
                : sortOptionFor(sortKey).descLabel}
          </button>
        </div>
        <div className="sort-row">
          <label htmlFor="sort-then-by">Then by</label>
          <select
            id="sort-then-by"
            value={secondaryKey}
            onChange={(e) => selectSecondarySort(e.target.value as SortKey | 'none')}
          >
            <option value="none">None</option>
            {SORT_OPTIONS.filter((opt) => opt.key !== sortKey).map((opt) => (
              <option key={opt.key} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
          {secondaryKey !== 'none' && (
            <button className="sort-direction-toggle" onClick={cycleSecondaryDirection}>
              {secondaryKey === 'recommendation'
                ? `${ACTION_LABELS[ACTION_ORDER[secondaryStatusPinIndex]]} First`
                : secondaryAsc
                  ? sortOptionFor(secondaryKey).ascLabel
                  : sortOptionFor(secondaryKey).descLabel}
            </button>
          )}
        </div>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th className="sortable" onClick={() => toggleSort('account_name')}>
                Account
                <SortArrow active={sortKey === 'account_name'} asc={sortAsc} />
              </th>
              <th className="nowrap">City</th>
              <th className="sortable nowrap" onClick={() => toggleSort('rep_name')}>
                Rep
                <SortArrow active={sortKey === 'rep_name'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('avg_sale_per_stop')}>
                Avg $/Stop
                <SortArrow active={sortKey === 'avg_sale_per_stop'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('zero_sale_rate')}>
                Zero-Sale
                <SortArrow active={sortKey === 'zero_sale_rate'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('avg_dwell_minutes')}>
                Dwell (min)
                <SortArrow active={sortKey === 'avg_dwell_minutes'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('visits_in_window')}>
                Visits ({lookbackDays}d)
                <SortArrow active={sortKey === 'visits_in_window'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('recommendation')}>
                Status
                {sortKey === 'recommendation' && <span className="sort-arrow"> •</span>}
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('next_visit_due')}>
                Next Due
                <SortArrow active={sortKey === 'next_visit_due'} asc={sortAsc} />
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
                <td className="nowrap">{row.avg_dwell_minutes !== null ? row.avg_dwell_minutes.toFixed(0) : '--'}</td>
                <td className="nowrap">{row.visits_in_window}</td>
                <td className="nowrap">
                  <Badge action={row.recommendation} />
                </td>
                <td className="nowrap">{formatDate(row.next_visit_due)}</td>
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
