import { useEffect, useMemo, useState } from 'react'
import { fetchProspects } from '../api'
import type { Prospect, ProspectTier } from '../types'

const TIER_LABELS: Record<ProspectTier, string> = {
  high_potential: 'High Potential',
  some_potential: 'Some Potential',
  low_signal: 'Low Signal',
}

const TIER_ORDER: ProspectTier[] = ['high_potential', 'some_potential', 'low_signal']

function TierBadge({ tier }: { tier: ProspectTier }) {
  return <span className={`badge badge-prospect-${tier}`}>{TIER_LABELS[tier]}</span>
}

export function ProspectsView() {
  const [data, setData] = useState<Prospect[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tierFilter, setTierFilter] = useState<string>('all')
  const [typeFilter, setTypeFilter] = useState<string>('all')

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

  const filtered = useMemo(() => {
    if (!data) return []
    let rows = data
    if (tierFilter !== 'all') rows = rows.filter((p) => p.tier === tierFilter)
    if (typeFilter !== 'all') rows = rows.filter((p) => p.account_type === typeFilter)
    return rows
  }, [data, tierFilter, typeFilter])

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
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>City</th>
              <th>Nearby High Performers</th>
              <th>Nearest Stop</th>
              <th>Tier</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((p) => (
              <tr key={p.prospect_id}>
                <td>{p.name}</td>
                <td>{p.account_type.replace('_', ' ')}</td>
                <td>{p.city}</td>
                <td>{p.nearby_high_performer_count}</td>
                <td>
                  {p.nearest_existing_stop_miles !== null
                    ? `${p.nearest_existing_stop_miles}mi`
                    : 'N/A'}
                </td>
                <td>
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
