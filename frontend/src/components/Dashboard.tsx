import { useEffect, useMemo, useRef, useState } from 'react'
import { fetchAccountRecommendations, fetchDashboardPeriod, fetchPolicy, updateAccountOverride } from '../api'
import { downloadCsv } from '../csv'
import { ACTION_ORDER, compareByKey, type SortKey } from '../sortUtils'
import type { AccountRecommendation, DashboardPeriod, RecommendationAction } from '../types'
import { GradeBadge } from './ui/GradeBadge'
import { Button } from './ui/Button'
import { EmptyState } from './ui/EmptyState'
import { OverduePanel } from './OverduePanel'
import { sortRepNames } from '../repOrder'

const CSV_COLUMNS: { key: keyof AccountRecommendation; header: string }[] = [
  { key: 'account_name', header: 'Account' },
  { key: 'grade', header: 'Grade' },
  { key: 'grade_action', header: 'Action' },
  { key: 'monthly_sales', header: 'Monthly Sales (5 mo avg)' },
  { key: 'street_address', header: 'Address' },
  { key: 'city', header: 'City' },
  { key: 'rep_name', header: 'Rep' },
  { key: 'avg_sale_per_stop', header: 'Avg $/Stop' },
  { key: 'last_year_sales', header: 'Last Year Sales' },
  { key: 'zero_sale_rate', header: 'Zero-Sale Rate' },
  { key: 'avg_dwell_minutes', header: 'Avg Dwell (min)' },
  { key: 'visits_in_window', header: 'Visits' },
  { key: 'total_sales', header: 'Sales in Period' },
  { key: 'zero_sale_stops', header: 'Zero-Sale Stops' },
  { key: 'new_pod_visits', header: 'New PODs' },
  { key: 'recommendation', header: 'Status' },
  { key: 'last_visit_date', header: 'Last Visit' },
  { key: 'next_visit_due', header: 'Next Due' },
  { key: 'days_overdue', header: 'Days Overdue' },
  { key: 'override_interval_days', header: 'Pinned Interval (days)' },
  { key: 'reason', header: 'Why' },
]

// Specification 3.2.2's weekday pin -- 0=Monday..6=Sunday, matching
// Python's date.weekday(). Stored/returned only; not enforced by route
// generation yet (see AccountRecommendation.override_weekday_enforced).
const WEEKDAY_OPTIONS = [
  { value: '', label: 'No day pin' },
  { value: '0', label: 'Monday' },
  { value: '1', label: 'Tuesday' },
  { value: '2', label: 'Wednesday' },
  { value: '3', label: 'Thursday' },
  { value: '4', label: 'Friday' },
  { value: '5', label: 'Saturday' },
  { value: '6', label: 'Sunday' },
]

const SAVED_INDICATOR_MS = 1500

// Saves on its own -- the days box when it loses focus (or on Enter), the
// weekday as soon as it's picked -- instead of a Pin button in every row.
// Nothing is sent when the value didn't actually change.
function OverrideCell({
  row,
  onSaved,
}: {
  row: AccountRecommendation
  onSaved: (accountId: number, overrideIntervalDays: number | null, overrideWeekday: number | null) => void
}) {
  const [days, setDays] = useState(row.override_interval_days !== null ? String(row.override_interval_days) : '')
  const [weekday, setWeekday] = useState(row.override_weekday !== null ? String(row.override_weekday) : '')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const savedTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (savedTimer.current) clearTimeout(savedTimer.current)
    }
  }, [])

  async function save(nextDays: string, nextWeekday: string) {
    const overrideIntervalDays = nextDays.trim() ? Number(nextDays) : null
    const overrideWeekday = nextWeekday.trim() ? Number(nextWeekday) : null

    if (overrideIntervalDays !== null && (!Number.isInteger(overrideIntervalDays) || overrideIntervalDays < 1)) {
      setError('Days must be a whole number of 1 or more')
      return
    }
    if (overrideIntervalDays === row.override_interval_days && overrideWeekday === row.override_weekday) {
      setError(null)
      return
    }

    setSaving(true)
    setSaved(false)
    setError(null)
    try {
      await updateAccountOverride(row.account_id, {
        override_interval_days: overrideIntervalDays,
        override_weekday: overrideWeekday,
      })
      onSaved(row.account_id, overrideIntervalDays, overrideWeekday)
      setSaved(true)
      if (savedTimer.current) clearTimeout(savedTimer.current)
      savedTimer.current = setTimeout(() => setSaved(false), SAVED_INDICATOR_MS)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="override-cell">
      <input
        type="number"
        min={1}
        placeholder="days"
        value={days}
        onChange={(e) => setDays(e.target.value)}
        onBlur={() => save(days, weekday)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
        aria-label={`Pinned interval days for ${row.account_name}`}
      />
      <select
        value={weekday}
        onChange={(e) => {
          setWeekday(e.target.value)
          save(days, e.target.value)
        }}
        aria-label={`Pinned weekday for ${row.account_name}`}
      >
        {WEEKDAY_OPTIONS.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      <span className="override-status" aria-live="polite">
        {saving ? 'Saving…' : saved ? '✓ Saved' : ''}
      </span>
      {error && <span className="override-error">{error}</span>}
    </div>
  )
}

const ACTION_LABELS: Record<RecommendationAction, string> = {
  on_demand: 'On-Demand Only',
  review: 'Needs Review',
  increase_frequency: 'Increase Frequency',
  maintain: 'On Target',
  below_target: 'Below Target',
}

const SORT_OPTIONS: { key: SortKey; label: string; ascLabel: string; descLabel: string }[] = [
  { key: 'recommendation', label: 'Status', ascLabel: 'Needs Review First', descLabel: 'On Target First' },
  { key: 'grade', label: 'Grade', ascLabel: 'A First', descLabel: 'D First' },
  { key: 'account_name', label: 'Account Name', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'rep_name', label: 'Rep', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'avg_sale_per_stop', label: 'Avg $ / Stop', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'last_year_sales', label: 'Last Year Sales', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'zero_sale_rate', label: 'Zero-Sale Rate', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'avg_dwell_minutes', label: 'Avg Dwell Time', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'visits_in_window', label: 'Visits', ascLabel: 'Low to High', descLabel: 'High to Low' },
  { key: 'next_visit_due', label: 'Next Due', ascLabel: 'Soonest First', descLabel: 'Latest First' },
  { key: 'days_overdue', label: 'Days Overdue', ascLabel: 'Least First', descLabel: 'Most First' },
]

function sortOptionFor(key: SortKey) {
  return SORT_OPTIONS.find((opt) => opt.key === key)!
}

// Status defaults to worst-first, Next Due defaults to soonest-first
// (matches the initial dashboard view); everything else defaults to
// highest/most-relevant first.
function defaultDirectionFor(key: SortKey): boolean {
  return key === 'recommendation' || key === 'next_visit_due' || key === 'grade'
}

function SortArrow({ active, asc }: { active: boolean; asc: boolean }) {
  if (!active) return null
  return <span className="sort-arrow">{asc ? ' ▲' : ' ▼'}</span>
}

// Appending a local midnight time avoids the classic off-by-one-day bug
// where `new Date('2026-09-15')` parses as UTC midnight and displays as
// the previous day in negative UTC offsets.
function formatDate(iso: string | null): string {
  // Null for Call Only / Drop accounts -- no standing schedule, so there
  // is no next-due date to show.
  if (!iso) return 'No route stop'
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

const TIME_WINDOW_OPTIONS = [
  { label: 'Last 30 days', value: '30' },
  { label: 'Last 60 days', value: '60' },
  { label: 'Last 90 days', value: '90' },
  { label: 'Last 180 days', value: '180' },
  { label: 'Custom dates...', value: 'custom' },
]

// 'Sep 9' for a YYYY-MM-DD day, read as a local date (not UTC).
function shortDay(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

function percent(value: number | null): string {
  return value === null ? '--' : `${Math.round(value * 100)}%`
}

function Badge({ action }: { action: RecommendationAction }) {
  return <span className={`badge badge-${action}`}>{ACTION_LABELS[action]}</span>
}

const GRADE_FILTER_OPTIONS = [
  { value: 'all', label: 'All Grades' },
  { value: 'A', label: 'A · Grow (weekly)' },
  { value: 'B', label: 'B · Maintain (bi-weekly)' },
  { value: 'C', label: 'C · Monitor (monthly)' },
  { value: 'D', label: 'D · Call Only / Drop' },
  { value: 'TBD', label: 'TBD · New account (first 60 days)' },
]

export function Dashboard() {
  const [data, setData] = useState<AccountRecommendation[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [repFilter, setRepFilter] = useState<string>('all')
  const [actionFilter, setActionFilter] = useState<string>('all')
  const [gradeFilter, setGradeFilter] = useState<string>('all')
  // The period every figure covers (S-5.4): the last N days of data, or
  // custom dates (sent only once both are set and in order).
  const [periodChoice, setPeriodChoice] = useState('90')
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')
  const custom = periodChoice === 'custom'
  const customValid = custom && !!customStart && !!customEnd && customStart <= customEnd
  const lookbackDays = custom ? 90 : Number(periodChoice)
  const periodKey = customValid ? `${customStart}..${customEnd}` : custom ? 'custom-incomplete' : periodChoice
  const [period, setPeriod] = useState<DashboardPeriod | null>(null)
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
    if (periodKey === 'custom-incomplete') return
    let cancelled = false
    const [start, end] = periodKey.includes('..') ? periodKey.split('..') : []
    const customRange = start && end ? { start, end } : undefined
    const days = customRange ? undefined : Number(periodKey)
    fetchAccountRecommendations(days, customRange)
      .then((result) => {
        if (cancelled) return
        setData(result)
        setError(null)
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
    fetchDashboardPeriod(days, customRange)
      .then((result) => {
        if (!cancelled) setPeriod(result)
      })
      .catch(() => {
        if (!cancelled) setPeriod(null)
      })
    return () => {
      cancelled = true
    }
  }, [periodKey])

  // The $/stop target, from the backend's policy file (S-N6.3). The label
  // leaves the number out until it has loaded, rather than guessing it.
  const [targetSalePerStop, setTargetSalePerStop] = useState<number | null>(null)
  const [zeroSaleBaseline, setZeroSaleBaseline] = useState<number | null>(null)
  useEffect(() => {
    let cancelled = false
    fetchPolicy()
      .then((policy) => {
        if (cancelled) return
        setTargetSalePerStop(policy.target_sale_per_stop)
        setZeroSaleBaseline(policy.zero_sale_baseline_rate ?? null)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  const reps = useMemo(() => {
    if (!data) return []
    return sortRepNames(Array.from(new Set(data.map((r) => r.rep_name))))
  }, [data])

  const filtered = useMemo(() => {
    if (!data) return []
    let rows = data
    if (repFilter !== 'all') rows = rows.filter((r) => r.rep_name === repFilter)
    if (actionFilter !== 'all') rows = rows.filter((r) => r.recommendation === actionFilter)
    if (gradeFilter !== 'all') rows = rows.filter((r) => r.grade === gradeFilter)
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
    gradeFilter,
    search,
    sortKey,
    sortAsc,
    statusPinIndex,
    secondaryKey,
    secondaryAsc,
    secondaryStatusPinIndex,
  ])

  // Every figure from the rows shown (S-5.4): the rep pills, grade, status
  // and search filters and the period all apply. Totals are sums over those
  // accounts' stops -- revenue per stop is total sales / stops (S-5.2), the
  // zero-sale rate zero-sale stops / stops (S-5.1) -- never an average of
  // per-account averages.
  const summary = useMemo(() => {
    const stops = filtered.reduce((sum, r) => sum + r.visits_in_window, 0)
    const totalSales = filtered.reduce((sum, r) => sum + (r.total_sales ?? r.avg_sale_per_stop * r.visits_in_window), 0)
    const zeroStops = filtered.reduce((sum, r) => sum + (r.zero_sale_stops ?? Math.round(r.zero_sale_rate * r.visits_in_window)), 0)
    return {
      totalAccounts: filtered.length,
      stops,
      revenuePerStop: stops ? totalSales / stops : null,
      zeroSaleRate: stops ? zeroStops / stops : null,
      newPods: filtered.reduce((sum, r) => sum + (r.new_pod_visits ?? 0), 0),
      review: filtered.filter((r) => r.recommendation === 'review').length,
      // Grades A-C have a standing stop; D has none and a new (TBD) account
      // isn't graded yet, so neither is on routes by grade.
      onRoutes: filtered.filter((r) => r.grade === 'A' || r.grade === 'B' || r.grade === 'C').length,
      offRoutes: filtered.filter((r) => r.grade === 'D').length,
    }
  }, [filtered])

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      cyclePrimaryDirection()
    } else {
      selectPrimarySort(key)
    }
  }

  function handleOverrideSaved(
    accountId: number,
    overrideIntervalDays: number | null,
    overrideWeekday: number | null,
  ) {
    setData(
      (prev) =>
        prev?.map((r) =>
          r.account_id === accountId
            ? {
                ...r,
                override_interval_days: overrideIntervalDays,
                override_weekday: overrideWeekday,
                effective_interval_days: overrideIntervalDays ?? r.effective_interval_days,
                recommended_visit_interval_days: overrideIntervalDays ?? r.recommended_visit_interval_days,
              }
            : r,
        ) ?? null,
    )
  }

  if (error) {
    return (
      <EmptyState
        tone="error"
        title={`Could not load recommendations: ${error}`}
        hint={
          <>
            Is the backend running and seeded? See README for <code>docker compose up</code> and{' '}
            <code>python -m app.db.seed</code>.
          </>
        }
      />
    )
  }

  if (!data) {
    return <EmptyState icon="list" title="Loading recommendations..." />
  }

  return (
    <div className="dashboard">
      {summary && (
        <div className="summary-cards">
          <div className="card">
            <span className="card-value">{summary.totalAccounts}</span>
            <span className="card-label">Accounts visited</span>
          </div>
          <div className="card">
            <span className="card-value">{summary.stops}</span>
            <span className="card-label">Stops</span>
          </div>
          <div className="card">
            <span className="card-value">
              {summary.revenuePerStop === null ? '--' : `$${summary.revenuePerStop.toFixed(0)}`}
            </span>
            <span className="card-label">
              Revenue / stop{targetSalePerStop !== null && ` (target $${targetSalePerStop.toFixed(0)})`}
            </span>
          </div>
          <div className="card">
            <span className="card-value">{percent(summary.zeroSaleRate)}</span>
            <span className="card-label">
              Zero-sale rate{zeroSaleBaseline !== null && ` (baseline ${percent(zeroSaleBaseline)})`}
            </span>
          </div>
          <div className="card">
            <span className="card-value">{summary.newPods}</span>
            <span className="card-label">New PODs</span>
          </div>
          <div className="card card-good">
            <span className="card-value">{summary.onRoutes}</span>
            <span className="card-label">On routes (grades A-C)</span>
          </div>
          <div className="card card-alert">
            <span className="card-value">{summary.offRoutes}</span>
            <span className="card-label">Call Only / Drop (grade D)</span>
          </div>
          <div className="card">
            <span className="card-value">{summary.review}</span>
            <span className="card-label">{ACTION_LABELS.review} (status)</span>
          </div>
        </div>
      )}
      <p className="dashboard-hint dashboard-period">
        {period
          ? `Figures for ${shortDay(period.start)} - ${shortDay(period.end)} (visits imported through ${shortDay(period.data_through)}), for the accounts shown below.`
          : 'Figures for the accounts shown below.'}
      </p>

      <OverduePanel repName={repFilter} grade={gradeFilter} />

      <div className="rep-pills">
        <button
          className={repFilter === 'all' ? 'pill-active' : ''}
          aria-pressed={repFilter === 'all'}
          onClick={() => setRepFilter('all')}
        >
          All Reps
        </button>
        {reps.map((rep) => (
          <button
            key={rep}
            className={repFilter === rep ? 'pill-active' : ''}
            aria-pressed={repFilter === rep}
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
        <select value={gradeFilter} onChange={(e) => setGradeFilter(e.target.value)} aria-label="Filter by grade">
          {GRADE_FILTER_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <select value={actionFilter} onChange={(e) => setActionFilter(e.target.value)} aria-label="Filter by recommendation">
          <option value="all">All Recommendations</option>
          {ACTION_ORDER.map((action) => (
            <option key={action} value={action}>
              {ACTION_LABELS[action]}
            </option>
          ))}
        </select>
        <select value={periodChoice} onChange={(e) => setPeriodChoice(e.target.value)} aria-label="Period">
          {TIME_WINDOW_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        {custom && (
          <>
            <input type="date" value={customStart} onChange={(e) => setCustomStart(e.target.value)} aria-label="Period from" />
            <input type="date" value={customEnd} onChange={(e) => setCustomEnd(e.target.value)} aria-label="Period to" />
            {customStart && customEnd && !customValid && (
              <span className="dashboard-hint data-source-error">The period has to start on or before it ends.</span>
            )}
          </>
        )}
        <Button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-accounts.csv', filtered, CSV_COLUMNS)}
          disabled={filtered.length === 0}
        >
          Export CSV
        </Button>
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
          <Button variant="ghost" onClick={cyclePrimaryDirection}>
            {sortKey === 'recommendation'
              ? `${ACTION_LABELS[ACTION_ORDER[statusPinIndex]]} First`
              : sortAsc
                ? sortOptionFor(sortKey).ascLabel
                : sortOptionFor(sortKey).descLabel}
          </Button>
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
            <Button variant="ghost" onClick={cycleSecondaryDirection}>
              {secondaryKey === 'recommendation'
                ? `${ACTION_LABELS[ACTION_ORDER[secondaryStatusPinIndex]]} First`
                : secondaryAsc
                  ? sortOptionFor(secondaryKey).ascLabel
                  : sortOptionFor(secondaryKey).descLabel}
            </Button>
          )}
        </div>
      </div>

      <div className="table-wrap" role="region" aria-label="Accounts table" tabIndex={0}>
        <table>
          <thead>
            <tr>
              <th className="sortable" onClick={() => toggleSort('account_name')}>
                Account
                <SortArrow active={sortKey === 'account_name'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('grade')}>
                Grade
                <SortArrow active={sortKey === 'grade'} asc={sortAsc} />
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
              <th className="sortable nowrap" onClick={() => toggleSort('last_year_sales')}>
                Last Year
                <SortArrow active={sortKey === 'last_year_sales'} asc={sortAsc} />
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
                Visits{custom ? '' : ` (${lookbackDays}d)`}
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
              <th className="sortable nowrap" onClick={() => toggleSort('days_overdue')}>
                Overdue
                <SortArrow active={sortKey === 'days_overdue'} asc={sortAsc} />
              </th>
              <th className="nowrap">Pin Cadence</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => (
              <tr key={row.account_id}>
                <td>{row.account_name}</td>
                <td className="nowrap">
                  <GradeBadge grade={row.grade} action={row.grade_action} />
                </td>
                <td className="nowrap">{row.city}</td>
                <td className="rep-cell">{row.rep_name}</td>
                <td className="nowrap">${row.avg_sale_per_stop.toFixed(0)}</td>
                <td className="nowrap">
                  {row.last_year_sales !== null ? `$${Math.round(row.last_year_sales).toLocaleString()}` : '--'}
                </td>
                <td className="nowrap">{(row.zero_sale_rate * 100).toFixed(0)}%</td>
                <td className="nowrap">{row.avg_dwell_minutes !== null ? row.avg_dwell_minutes.toFixed(0) : '--'}</td>
                <td className="nowrap">{row.visits_in_window}</td>
                <td className="nowrap">
                  <Badge action={row.recommendation} />
                </td>
                <td className="nowrap">{formatDate(row.next_visit_due)}</td>
                <td className="nowrap">
                  {row.days_overdue ? (
                    <span className="badge badge-overdue">
                      {row.days_overdue} {row.days_overdue === 1 ? 'day' : 'days'} overdue
                    </span>
                  ) : (
                    '--'
                  )}
                </td>
                <td className="nowrap">
                  <OverrideCell row={row} onSaved={handleOverrideSaved} />
                </td>
                <td className="reason-cell">
                  <div>{row.grade_reason}</div>
                  <div className="reason-detail">{row.reason}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {filtered.length === 0 && <p className="dashboard-hint">No accounts match these filters.</p>}
      </div>
    </div>
  )
}
