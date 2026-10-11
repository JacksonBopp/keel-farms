import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef, useState } from 'react'
import { fetchAccountRecommendations, fetchProspects } from '../api'
import type { AccountRecommendation, Prospect, ProspectTier, RecommendationAction } from '../types'
import { prospectLinks } from '../prospectLinks'
import { EmptyState } from './ui/EmptyState'

// Confirmed real Keel Farms address (see backend/app/core/constants.py) --
// used here only to center the map, not re-geocoded independently.
const HOME_BASE_LAT = 28.0289229
const HOME_BASE_LON = -82.1561432

// Same colors as the Status badges on the Accounts tab (index.css
// .badge-review etc.) -- deliberately kept in sync so "red on the map"
// means the same thing as "red badge in the table."
const STATUS_COLORS: Record<RecommendationAction, string> = {
  on_demand: '#57534e',
  review: '#dc2626',
  below_target: '#b45309',
  maintain: '#2563eb',
  increase_frequency: '#16a34a',
}

const STATUS_LABELS: Record<RecommendationAction, string> = {
  on_demand: 'On-Demand Only',
  review: 'Needs Review',
  below_target: 'Below Target',
  maintain: 'On Target',
  increase_frequency: 'Increase Frequency',
}

// Matches the Prospects tab's tier badge colors (.badge-prospect-*).
const TIER_COLORS: Record<ProspectTier, string> = {
  high_potential: '#16a34a',
  some_potential: '#b45309',
  low_signal: '#64748b',
}

const TIER_LABELS: Record<ProspectTier, string> = {
  high_potential: 'High Potential',
  some_potential: 'Some Potential',
  low_signal: 'Low Signal',
}

function toggleInSet<T>(set: Set<T>, value: T): Set<T> {
  const next = new Set(set)
  if (next.has(value)) next.delete(value)
  else next.add(value)
  return next
}

function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}

export function MapView() {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const [accounts, setAccounts] = useState<AccountRecommendation[] | null>(null)
  const [prospects, setProspects] = useState<Prospect[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [showAccounts, setShowAccounts] = useState(true)
  const [showProspects, setShowProspects] = useState(true)
  // Legend entries double as filters: click one to hide that category.
  const [hiddenStatuses, setHiddenStatuses] = useState<Set<RecommendationAction>>(new Set())
  // Thousands of real prospects are mostly low-signal -- start with those
  // hidden so the map shows the leads worth acting on.
  const [hiddenTiers, setHiddenTiers] = useState<Set<ProspectTier>>(new Set(['low_signal']))

  useEffect(() => {
    Promise.all([fetchAccountRecommendations(), fetchProspects()])
      .then(([accountsResult, prospectsResult]) => {
        setAccounts(accountsResult)
        setProspects(prospectsResult)
      })
      .catch((err: Error) => setError(err.message))
  }, [])

  // Map instance: created once, never re-created on data refresh.
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return
    // Canvas instead of one SVG element per marker: thousands of
    // prospects stay smooth to pan and zoom.
    const map = L.map(containerRef.current, { preferCanvas: true }).setView([HOME_BASE_LAT, HOME_BASE_LON], 10)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      maxZoom: 18,
    }).addTo(map)
    mapRef.current = map
    return () => {
      map.remove()
      mapRef.current = null
    }
  }, [])

  // Markers: rebuilt whenever data or visibility toggles change.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return

    const layerGroup = L.layerGroup().addTo(map)

    L.circleMarker([HOME_BASE_LAT, HOME_BASE_LON], {
      radius: 9,
      color: '#2b2018',
      fillColor: '#c98a1f',
      fillOpacity: 1,
      weight: 2,
    })
      .bindPopup('<strong>Keel Farms</strong> (home base)')
      .addTo(layerGroup)

    if (showAccounts && accounts) {
      // Real accounts imported without a resolved address yet (see
      // backend/app/db/import_mobisoft.py) have no coordinates -- they
      // still appear in the Accounts/Performance tables, just not here.
      for (const account of accounts) {
        if (account.latitude == null || account.longitude == null) continue
        if (hiddenStatuses.has(account.recommendation)) continue
        L.circleMarker([account.latitude, account.longitude], {
          radius: 6,
          color: STATUS_COLORS[account.recommendation],
          fillColor: STATUS_COLORS[account.recommendation],
          fillOpacity: 0.85,
          weight: 1,
        })
          .bindPopup(
            `<strong>${escapeHtml(account.account_name)}</strong><br/>` +
              `${escapeHtml(account.city)} &middot; Rep: ${escapeHtml(account.rep_name)}<br/>` +
              `$${account.avg_sale_per_stop.toFixed(0)}/stop &mdash; ${STATUS_LABELS[account.recommendation]}<br/>` +
              `<em>${escapeHtml(account.reason)}</em>`,
          )
          .addTo(layerGroup)
      }
    }

    if (showProspects && prospects) {
      for (const prospect of prospects) {
        if (hiddenTiers.has(prospect.tier)) continue
        L.circleMarker([prospect.latitude, prospect.longitude], {
          radius: 5,
          color: TIER_COLORS[prospect.tier],
          fillColor: TIER_COLORS[prospect.tier],
          fillOpacity: 0.35,
          weight: 1,
          dashArray: '2,2',
        })
          .bindPopup(
            `<strong>${escapeHtml(prospect.name)}</strong> (prospect)<br/>` +
              (prospect.street_address ? `${escapeHtml(prospect.street_address)}<br/>` : '') +
              `${escapeHtml(prospect.city)} &middot; ${TIER_LABELS[prospect.tier]}<br/>` +
              `<em>${escapeHtml(prospect.reason)}</em>` +
              (prospect.next_step ? `<br/><strong>Next step:</strong> ${escapeHtml(prospect.next_step)}` : '') +
              `<br/>${prospectLinks(prospect)
                .map((l) => `<a href="${l.href}" target="_blank" rel="noopener noreferrer">${l.label}</a>`)
                .join(' &middot; ')}`,
          )
          .addTo(layerGroup)
      }
    }

    return () => {
      layerGroup.remove()
    }
  }, [accounts, prospects, showAccounts, showProspects, hiddenStatuses, hiddenTiers])

  // Fit to the actual data once it's loaded, rather than a fixed zoom --
  // separate from the marker effect above so toggling a layer on/off
  // doesn't jarringly re-fit the view every time.
  useEffect(() => {
    const map = mapRef.current
    if (!map || !accounts || !prospects) return
    const geocodedAccounts = accounts.filter(
      (a): a is typeof a & { latitude: number; longitude: number } =>
        a.latitude != null && a.longitude != null,
    )
    const points: [number, number][] = [
      [HOME_BASE_LAT, HOME_BASE_LON],
      ...geocodedAccounts.map((a): [number, number] => [a.latitude, a.longitude]),
      ...prospects.map((p): [number, number] => [p.latitude, p.longitude]),
    ]
    if (points.length > 1) {
      // See RouteMap.tsx's identical fix: the sidebar layout can still be
      // settling this container's final pixel size on first mount, and
      // fitBounds against a stale size produces a wildly wrong zoom even
      // though the coordinates themselves are correct.
      map.invalidateSize()
      map.fitBounds(L.latLngBounds(points), { padding: [30, 30] })
    }
    // Intentionally only re-runs when the data itself changes, not on
    // every showAccounts/showProspects toggle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accounts, prospects])

  if (error) {
    return <EmptyState tone="error" title={`Could not load map data: ${error}`} />
  }

  return (
    <div className="dashboard map-view">
      <div className="filters">
        <label className="map-toggle">
          <input
            type="checkbox"
            checked={showAccounts}
            onChange={(e) => setShowAccounts(e.target.checked)}
          />
          Show accounts
        </label>
        <label className="map-toggle">
          <input
            type="checkbox"
            checked={showProspects}
            onChange={(e) => setShowProspects(e.target.checked)}
          />
          Show prospects
        </label>
        {!accounts && <span className="dashboard-hint">Loading map data...</span>}
      </div>

      <div className="map-legend">
        {(Object.keys(STATUS_LABELS) as RecommendationAction[]).map((key) => (
          <button
            key={key}
            type="button"
            className="map-legend-item"
            aria-pressed={!hiddenStatuses.has(key)}
            disabled={!showAccounts}
            onClick={() => setHiddenStatuses((prev) => toggleInSet(prev, key))}
          >
            <span className="map-legend-dot" style={{ background: STATUS_COLORS[key] }} />
            {STATUS_LABELS[key]}
          </button>
        ))}
        {(Object.keys(TIER_LABELS) as ProspectTier[]).map((key) => (
          <button
            key={key}
            type="button"
            className="map-legend-item"
            aria-pressed={!hiddenTiers.has(key)}
            disabled={!showProspects}
            onClick={() => setHiddenTiers((prev) => toggleInSet(prev, key))}
          >
            <span
              className="map-legend-dot map-legend-dot-outline"
              style={{ borderColor: TIER_COLORS[key] }}
            />
            {TIER_LABELS[key]} (prospect)
          </button>
        ))}
      </div>

      <div ref={containerRef} className="map-container" />
    </div>
  )
}
