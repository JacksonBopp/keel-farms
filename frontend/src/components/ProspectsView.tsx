import { useEffect, useMemo, useState } from 'react'
import { fetchProspects } from '../api'
import { downloadCsv } from '../csv'
import { prospectLinks } from '../prospectLinks'
import { compareProspectsByKey, TIER_ORDER, type ProspectSortKey } from '../prospectSortUtils'
import type { Prospect, ProspectTier } from '../types'
import { Button } from './ui/Button'
import { EmptyState } from './ui/EmptyState'

const CSV_COLUMNS: { key: keyof Prospect; header: string }[] = [
  { key: 'name', header: 'Name' },
  { key: 'account_type', header: 'Type' },
  { key: 'street_address', header: 'Address' },
  { key: 'city', header: 'City' },
  { key: 'miles_from_home', header: 'Miles from Keel Farms' },
  { key: 'chain', header: 'Chain' },
  { key: 'license_series', header: 'License Type' },
  { key: 'nearby_high_performer_count', header: 'Nearby High Performers' },
  { key: 'nearest_existing_stop_miles', header: 'Nearest Stop (mi)' },
  { key: 'tier', header: 'Tier' },
  { key: 'reason', header: 'Why' },
  { key: 'next_step', header: 'Next Step' },
]

const TIER_LABELS: Record<ProspectTier, string> = {
  high_potential: 'High Potential',
  some_potential: 'Some Potential',
  low_signal: 'Low Signal',
}

type SortKey = ProspectSortKey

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
  {
    key: 'miles_from_home',
    label: 'Distance from Keel Farms',
    ascLabel: 'Closest First',
    descLabel: 'Farthest First',
  },
]

// Thousands of real prospects -- render a page at a time.
const PAGE_SIZE = 200

function sortOptionFor(key: SortKey) {
  return SORT_OPTIONS.find((opt) => opt.key === key)!
}

// Tier defaults to best-potential-first; count defaults to highest first;
// distance defaults to closest first; text fields default A-Z.
function defaultDirectionFor(key: SortKey): boolean {
  return key !== 'nearby_high_performer_count'
}

function SortArrow({ active, asc }: { active: boolean; asc: boolean }) {
  if (!active) return null
  return <span className="sort-arrow">{asc ? ' ▲' : ' ▼'}</span>
}

export function TierBadge({ tier }: { tier: ProspectTier }) {
  return <span className={`badge badge-prospect-${tier}`}>{TIER_LABELS[tier]}</span>
}

export function ProspectsView() {
  const [data, setData] = useState<Prospect[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tierFilter, setTierFilter] = useState<string>('all')
  const [search, setSearch] = useState('')
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE)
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
    const query = search.trim().toLowerCase()
    if (query) {
      rows = rows.filter((p) =>
        [p.name, p.city, p.street_address ?? '', p.chain ?? ''].some((field) => field.toLowerCase().includes(query)),
      )
    }
    return [...rows].sort((a, b) => {
      const primaryDiff = compareProspectsByKey(a, b, sortKey, sortAsc)
      if (primaryDiff !== 0 || secondaryKey === 'none') return primaryDiff
      return compareProspectsByKey(a, b, secondaryKey, secondaryAsc)
    })
  }, [data, tierFilter, typeFilter, search, sortKey, sortAsc, secondaryKey, secondaryAsc])

  const isRealData = data?.some((p) => p.license_series !== null) ?? false

  if (error) {
    return <EmptyState tone="error" title={`Could not load prospects: ${error}`} />
  }

  if (!data) {
    return <EmptyState icon="trending-up" title="Loading prospects..." />
  }

  return (
    <div className="dashboard">
      {isRealData ? (
        <p className="dashboard-hint">
          Every active Florida alcohol license within 50 miles of Keel Farms (from the state's
          public license file), minus existing customers and gas/convenience stores.{' '}
          {data.length.toLocaleString()} prospects.
        </p>
      ) : (
        <p className="dashboard-hint prospects-caveat">
          Placeholder candidate data for this preview -- not Florida's real ~25,000-account
          universe.
        </p>
      )}

      <div className="filters">
        <input
          type="search"
          placeholder="Search name, city, chain..."
          aria-label="Search prospects"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setVisibleCount(PAGE_SIZE)
          }}
        />
        <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)} aria-label="Filter by tier">
          <option value="all">All Tiers</option>
          {TIER_ORDER.map((tier) => (
            <option key={tier} value={tier}>
              {TIER_LABELS[tier]}
            </option>
          ))}
        </select>
        <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} aria-label="Filter by business type">
          <option value="all">All Types</option>
          {accountTypes.map((type) => (
            <option key={type} value={type}>
              {type.replace('_', ' ')}
            </option>
          ))}
        </select>
        <Button
          className="export-button"
          onClick={() => downloadCsv('keel-farms-prospects.csv', filtered, CSV_COLUMNS)}
          disabled={filtered.length === 0}
        >
          Export CSV
        </Button>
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
          <Button variant="ghost" onClick={() => setSortAsc((prev) => !prev)}>
            {sortAsc ? sortOptionFor(sortKey).ascLabel : sortOptionFor(sortKey).descLabel}
          </Button>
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
            <Button variant="ghost" onClick={() => setSecondaryAsc((prev) => !prev)}>
              {secondaryAsc ? sortOptionFor(secondaryKey).ascLabel : sortOptionFor(secondaryKey).descLabel}
            </Button>
          )}
        </div>
      </div>

      <div className="table-wrap" role="region" aria-label="Prospects table" tabIndex={0}>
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
              <th className="sortable nowrap" onClick={() => toggleSort('miles_from_home')}>
                From Keel Farms
                <SortArrow active={sortKey === 'miles_from_home'} asc={sortAsc} />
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
              <th>Why &amp; next step</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(0, visibleCount).map((p) => (
              <tr key={p.prospect_id}>
                <td>
                  {p.name}
                  {p.street_address && <div className="reason-detail">{p.street_address}</div>}
                </td>
                <td className="nowrap">{p.account_type.replace('_', ' ')}</td>
                <td className="nowrap">{p.city}</td>
                <td className="nowrap">{p.miles_from_home}mi</td>
                <td className="nowrap">{p.nearby_high_performer_count}</td>
                <td className="nowrap">
                  {p.nearest_existing_stop_miles !== null
                    ? `${p.nearest_existing_stop_miles}mi`
                    : 'N/A'}
                </td>
                <td className="nowrap">
                  <TierBadge tier={p.tier} />
                </td>
                <td className="reason-cell">
                  {p.reason}
                  {p.next_step && (
                    <div className="next-step">
                      <strong>Next step:</strong> {p.next_step}
                    </div>
                  )}
                  <div className="prospect-links">
                    {prospectLinks(p).map((link) => (
                      <a key={link.label} href={link.href} target="_blank" rel="noopener noreferrer">
                        {link.label}
                      </a>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {filtered.length === 0 && <p className="dashboard-hint">No prospects match these filters.</p>}
        {filtered.length > visibleCount && (
          <div className="table-more">
            <span className="dashboard-hint">
              Showing {visibleCount.toLocaleString()} of {filtered.length.toLocaleString()}
            </span>
            <Button variant="secondary" onClick={() => setVisibleCount((n) => n + PAGE_SIZE)}>
              Show {Math.min(PAGE_SIZE, filtered.length - visibleCount)} more
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}
