import { useEffect, useMemo, useState } from 'react'
import { fetchRepPerformance } from '../api'
import { downloadCsv } from '../csv'
import type { RepPerformance } from '../types'
import { Button } from './ui/Button'
import { EmptyState } from './ui/EmptyState'

const TIME_WINDOW_OPTIONS = [
  { label: 'Last 30 days', value: 30 },
  { label: 'Last 60 days', value: 60 },
  { label: 'Last 90 days', value: 90 },
  { label: 'Last 180 days', value: 180 },
]

const ROLE_LABELS: Record<string, string> = {
  sales_upsell: 'Sales / Upsell',
  route_pedal: 'Route / Pedal',
}

type SortKey =
  | 'rep_name'
  | 'accounts_visited'
  | 'visits_in_window'
  | 'avg_sale_per_stop'
  | 'zero_sale_rate'
  | 'avg_dwell_minutes'
  | 'total_revenue'
  | 'new_pods_count'

const SORT_OPTIONS: { key: SortKey; label: string; ascLabel: string; descLabel: string }[] = [
  { key: 'avg_sale_per_stop', label: 'Avg $ / Stop', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'total_revenue', label: 'Total Revenue', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'new_pods_count', label: 'New PODs', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'accounts_visited', label: 'Accounts Visited', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'visits_in_window', label: 'Visits', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'zero_sale_rate', label: 'Zero-Sale Rate', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'avg_dwell_minutes', label: 'Avg Dwell Time', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'rep_name', label: 'Rep Name', ascLabel: 'A to Z', descLabel: 'Z to A' },
]

function sortOptionFor(key: SortKey) {
  return SORT_OPTIONS.find((opt) => opt.key === key)!
}

function defaultDirectionFor(key: SortKey): boolean {
  return key === 'rep_name'
}

// Reps with no visits in the window (null averages) always sort last,
// regardless of direction -- same rule as Prospects' unknown-distance
// handling, for the same reason: "no data" isn't the same as "zero" and
// shouldn't win a "lowest first" sort.
function compareByKey(a: RepPerformance, b: RepPerformance, key: SortKey, asc: boolean): number {
  const av = a[key]
  const bv = b[key]
  if (av === null && bv === null) return 0
  if (av === null) return 1
  if (bv === null) return -1
  const diff = typeof av === 'string' && typeof bv === 'string' ? av.localeCompare(bv) : (av as number) - (bv as number)
  return asc ? diff : -diff
}

function SortArrow({ active, asc }: { active: boolean; asc: boolean }) {
  if (!active) return null
  return <span className="sort-arrow">{asc ? ' ▲' : ' ▼'}</span>
}

const CSV_COLUMNS: { key: keyof RepPerformance; header: string }[] = [
  { key: 'rep_name', header: 'Rep' },
  { key: 'role', header: 'Role' },
  { key: 'accounts_visited', header: 'Accounts Visited' },
  { key: 'visits_in_window', header: 'Visits' },
  { key: 'avg_sale_per_stop', header: 'Avg $/Stop' },
  { key: 'zero_sale_rate', header: 'Zero-Sale Rate' },
  { key: 'avg_dwell_minutes', header: 'Avg Dwell (min)' },
  { key: 'total_revenue', header: 'Total Revenue' },
  { key: 'new_pods_count', header: 'New PODs' },
]

export function RepPerformanceView() {
  const [data, setData] = useState<RepPerformance[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lookbackDays, setLookbackDays] = useState(90)
  const [sortKey, setSortKey] = useState<SortKey>('avg_sale_per_stop')
  const [sortAsc, setSortAsc] = useState(defaultDirectionFor('avg_sale_per_stop'))

  useEffect(() => {
    let cancelled = false
    fetchRepPerformance(lookbackDays)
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

  function selectSort(key: SortKey) {
    setSortKey(key)
    setSortAsc(defaultDirectionFor(key))
  }

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      setSortAsc((prev) => !prev)
    } else {
      selectSort(key)
    }
  }

  const sorted = useMemo(() => {
    if (!data) return []
    return [...data].sort((a, b) => compareByKey(a, b, sortKey, sortAsc))
  }, [data, sortKey, sortAsc])

  if (error) {
    return <EmptyState tone="error" title={`Could not load rep performance: ${error}`} />
  }

  if (!data) {
    return <EmptyState icon="bar-chart" title="Loading rep performance..." />
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint">
        Sales/upsell and route/pedal reps aren't directly comparable on Avg $/Stop -- the
        upsell rep makes fewer, higher-value stops, while route/pedal reps deliver more and
        sell less per stop. Role is shown so a lower average doesn't read as underperformance.
      </p>

      <div className="filters">
        <select value={lookbackDays} onChange={(e) => setLookbackDays(Number(e.target.value))} aria-label="Lookback period">
          {TIME_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <Button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-rep-performance.csv', sorted, CSV_COLUMNS)}
          disabled={sorted.length === 0}
        >
          Export CSV
        </Button>
      </div>

      <div className="sort-controls">
        <div className="sort-row">
          <label htmlFor="rep-sort-by">Sort by</label>
          <select
            id="rep-sort-by"
            value={sortKey}
            onChange={(e) => selectSort(e.target.value as SortKey)}
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.key} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
          <Button variant="ghost" onClick={() => setSortAsc((prev) => !prev)}>
            {sortAsc ? sortOptionFor(sortKey).ascLabel : sortOptionFor(sortKey).descLabel}
          </Button>
        </div>
      </div>

      <div className="table-wrap" role="region" aria-label="Rep performance table" tabIndex={0}>
        <table>
          <thead>
            <tr>
              <th className="sortable" onClick={() => toggleSort('rep_name')}>
                Rep
                <SortArrow active={sortKey === 'rep_name'} asc={sortAsc} />
              </th>
              <th className="nowrap">Role</th>
              <th className="sortable nowrap" onClick={() => toggleSort('accounts_visited')}>
                Accounts Visited
                <SortArrow active={sortKey === 'accounts_visited'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('visits_in_window')}>
                Visits ({lookbackDays}d)
                <SortArrow active={sortKey === 'visits_in_window'} asc={sortAsc} />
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
              <th className="sortable nowrap" onClick={() => toggleSort('total_revenue')}>
                Total Revenue
                <SortArrow active={sortKey === 'total_revenue'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('new_pods_count')}>
                New PODs
                <SortArrow active={sortKey === 'new_pods_count'} asc={sortAsc} />
              </th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((rep) => (
              <tr key={rep.rep_name}>
                <td>{rep.rep_name}</td>
                <td className="nowrap">{rep.role ? (ROLE_LABELS[rep.role] ?? rep.role) : 'Unknown'}</td>
                <td className="nowrap">{rep.accounts_visited}</td>
                <td className="nowrap">{rep.visits_in_window}</td>
                <td className="nowrap">
                  {rep.avg_sale_per_stop !== null ? `$${rep.avg_sale_per_stop.toFixed(0)}` : 'No visits'}
                </td>
                <td className="nowrap">
                  {rep.zero_sale_rate !== null ? `${(rep.zero_sale_rate * 100).toFixed(0)}%` : '--'}
                </td>
                <td className="nowrap">
                  {rep.avg_dwell_minutes !== null ? rep.avg_dwell_minutes.toFixed(0) : '--'}
                </td>
                <td className="nowrap">${rep.total_revenue.toFixed(0)}</td>
                <td className="nowrap">{rep.new_pods_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {sorted.length === 0 && <p className="dashboard-hint">No reps found.</p>}
      </div>
    </div>
  )
}
