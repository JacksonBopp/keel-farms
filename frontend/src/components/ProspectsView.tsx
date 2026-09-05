import { useEffect, useMemo, useState } from 'react'
import { fetchProspects } from '../api'
import { downloadCsv } from '../csv'
import type { Prospect, ProspectTier } from '../types'

const CSV_COLUMNS: { key: keyof Prospect; header: string }[] = [
  { key: 'name', header: 'Name' },
  { key: 'account_type', header: 'Type' },
  { key: 'city', header: 'City' },
  { key: 'nearby_high_performer_count', header: 'Nearby High Performers' },
  { key: 'nearest_existing_stop_miles', header: 'Nearest Stop (mi)' },
  { key: 'tier', header: 'Tier' },
  { key: 'reason', header: 'Why' },
]

const TIER_LABELS: Record<ProspectTier, string> = {
  high_potential: 'High Potential',
  some_potential: 'Some Potential',
  low_signal: 'Low Signal',
}

const TIER_ORDER: ProspectTier[] = ['high_potential', 'some_potential', 'low_signal']

type SortKey = 'tier' | 'name' | 'city' | 'account_type' | 'nearby_high_performer_count' | 'nearest_existing_stop_miles'

const SORT_OPTIONS: { key: SortKey; label: string; ascLabel: string; descLabel: string }[] = [
  { key: 'tier', label: 'Tier', ascLabel: 'High Potential First', descLabel: 'Low Signal First' },
  { key: 'name', label: 'Name', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'city', label: 'City', ascLabel: 'A to Z', descLabel: 'Z to A' },
  { key: 'account_type', label: 'Type', ascLabel: 'A to Z', descLabel: 'Z to A' },
  {
    key: 'nearby_high_performer_count',
    label: 'Nearby High Performers',
    ascLabel: 'Low to High',
    descLabel: 'High to Low',
  },
  {
    key: 'nearest_existing_stop_miles',
    label: 'Distance to Nearest Stop',
    ascLabel: 'Closest First',
    descLabel: 'Farthest First',
  },
]

function sortOptionFor(key: SortKey) {
  return SORT_OPTIONS.find((opt) => opt.key === key)!
}

// Tier defaults to best-potential-first; count defaults to highest first;
// distance defaults to closest first; text fields default A-Z.
function defaultDirectionFor(key: SortKey): boolean {
  return key !== 'nearby_high_performer_count'
}

function compareByKey(a: Prospect, b: Prospect, key: SortKey, asc: boolean): number {
  if (key === 'tier') {
    const diff = TIER_ORDER.indexOf(a.tier) - TIER_ORDER.indexOf(b.tier)
    return asc ? diff : -diff
  }
  if (key === 'nearest_existing_stop_miles') {
    // Unknown distance always sorts last, regardless of direction.
    if (a.nearest_existing_stop_miles === null && b.nearest_existing_stop_miles === null) return 0
    if (a.nearest_existing_stop_miles === null) return 1
    if (b.nearest_existing_stop_miles === null) return -1
    const diff = a.nearest_existing_stop_miles - b.nearest_existing_stop_miles
    return asc ? diff : -diff
  }
  const av = a[key]
  const bv = b[key]
  const diff =
    typeof av === 'string' && typeof bv === 'string' ? av.localeCompare(bv) : (av as number) - (bv as number)
  return asc ? diff : -diff
}

function SortArrow({ active, asc }: { active: boolean; asc: boolean }) {
  if (!active) return null
  return <span className="sort-arrow">{asc ? ' ▲' : ' ▼'}</span>
}

function TierBadge({ tier }: { tier: ProspectTier }) {
  return <span className={`badge badge-prospect-${tier}`}>{TIER_LABELS[tier]}</span>
}

export function ProspectsView() {
  const [data, setData] = useState<Prospect[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tierFilter, setTierFilter] = useState<string>('all')
  const [typeFilter, setTypeFilter] = useState<string>('all')
  const [sortKey, setSortKey] = useState<SortKey>('tier')
  const [sortAsc, setSortAsc] = useState(defaultDirectionFor('tier'))
  const [secondaryKey, setSecondaryKey] = useState<SortKey | 'none'>('nearby_high_performer_count')
  const [secondaryAsc, setSecondaryAsc] = useState(defaultDirectionFor('nearby_high_performer_count'))

  useEffect(() => {
    let cancelled = false
    fetchProspects()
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
  }, [])

  const accountTypes = useMemo(() => {
    if (!data) return []
    return Array.from(new Set(data.map((p) => p.account_type))).sort()
  }, [data])

  function selectPrimarySort(key: SortKey) {
    setSortKey(key)
    setSortAsc(defaultDirectionFor(key))
    if (key === secondaryKey) setSecondaryKey('none')
  }

  function selectSecondarySort(key: SortKey | 'none') {
    setSecondaryKey(key)
    if (key !== 'none') setSecondaryAsc(defaultDirectionFor(key))
  }

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      setSortAsc((prev) => !prev)
    } else {
      selectPrimarySort(key)
    }
  }

  const filtered = useMemo(() => {
    if (!data) return []
    let rows = data
    if (tierFilter !== 'all') rows = rows.filter((p) => p.tier === tierFilter)
    if (typeFilter !== 'all') rows = rows.filter((p) => p.account_type === typeFilter)
    return [...rows].sort((a, b) => {
      const primaryDiff = compareByKey(a, b, sortKey, sortAsc)
      if (primaryDiff !== 0 || secondaryKey === 'none') return primaryDiff
      return compareByKey(a, b, secondaryKey, secondaryAsc)
    })
  }, [data, tierFilter, typeFilter, sortKey, sortAsc, secondaryKey, secondaryAsc])

  if (error) {
    return (
      <div className="dashboard-empty">
        <p>Could not load prospects: {error}</p>
      </div>
    )
  }

  if (!data) {
    return <div className="dashboard-empty">Loading prospects...</div>
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint prospects-caveat">
        Placeholder candidate data -- not Florida's real account universe. See{' '}
        <code>docs/requirements.md</code> for the open question on a real data source.
      </p>

      <div className="filters">
        <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
          <option value="all">All Tiers</option>
          {TIER_ORDER.map((tier) => (
            <option key={tier} value={tier}>
              {TIER_LABELS[tier]}
            </option>
          ))}
        </select>
        <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
          <option value="all">All Types</option>
          {accountTypes.map((type) => (
            <option key={type} value={type}>
              {type.replace('_', ' ')}
            </option>
          ))}
        </select>
        <button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-prospects.csv', filtered, CSV_COLUMNS)}
          disabled={filtered.length === 0}
        >
          Export CSV
        </button>
      </div>

      <div className="sort-controls">
        <div className="sort-row">
          <label htmlFor="prospect-sort-by">Sort by</label>
          <select
            id="prospect-sort-by"
            value={sortKey}
            onChange={(e) => selectPrimarySort(e.target.value as SortKey)}
          >
            {SORT_OPTIONS.map((opt) => (
              <option key={opt.key} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
          <button className="sort-direction-toggle" onClick={() => setSortAsc((prev) => !prev)}>
            {sortAsc ? sortOptionFor(sortKey).ascLabel : sortOptionFor(sortKey).descLabel}
          </button>
        </div>
        <div className="sort-row">
          <label htmlFor="prospect-sort-then-by">Then by</label>
          <select
            id="prospect-sort-then-by"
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
            <button
              className="sort-direction-toggle"
              onClick={() => setSecondaryAsc((prev) => !prev)}
            >
              {secondaryAsc ? sortOptionFor(secondaryKey).ascLabel : sortOptionFor(secondaryKey).descLabel}
            </button>
          )}
        </div>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th className="sortable" onClick={() => toggleSort('name')}>
                Name
                <SortArrow active={sortKey === 'name'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('account_type')}>
                Type
                <SortArrow active={sortKey === 'account_type'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('city')}>
                City
                <SortArrow active={sortKey === 'city'} asc={sortAsc} />
              </th>
              <th
                className="sortable nowrap"
                onClick={() => toggleSort('nearby_high_performer_count')}
              >
                Nearby High Performers
                <SortArrow active={sortKey === 'nearby_high_performer_count'} asc={sortAsc} />
              </th>
              <th
                className="sortable nowrap"
                onClick={() => toggleSort('nearest_existing_stop_miles')}
              >
                Nearest Stop
                <SortArrow active={sortKey === 'nearest_existing_stop_miles'} asc={sortAsc} />
              </th>
              <th className="sortable nowrap" onClick={() => toggleSort('tier')}>
                Tier
                <SortArrow active={sortKey === 'tier'} asc={sortAsc} />
              </th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((p) => (
              <tr key={p.prospect_id}>
                <td>{p.name}</td>
                <td className="nowrap">{p.account_type.replace('_', ' ')}</td>
                <td className="nowrap">{p.city}</td>
                <td className="nowrap">{p.nearby_high_performer_count}</td>
                <td className="nowrap">
                  {p.nearest_existing_stop_miles !== null
                    ? `${p.nearest_existing_stop_miles}mi`
                    : 'N/A'}
                </td>
                <td className="nowrap">
                  <TierBadge tier={p.tier} />
                </td>
                <td className="reason-cell">{p.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {filtered.length === 0 && <p className="dashboard-hint">No prospects match these filters.</p>}
      </div>
    </div>
  )
}
