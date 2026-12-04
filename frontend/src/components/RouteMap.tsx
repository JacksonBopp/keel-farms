import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef } from 'react'
import { REP_COLORS } from '../mapColors'
import type { RoutesByRep } from '../types'
import { sortRepNames } from '../repOrder'

// Same home-base coordinates as MapView.tsx (backend/app/core/constants.py).
const HOME_BASE_LAT = 28.0289229
const HOME_BASE_LON = -82.1561432

function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}

/** Plots each rep's route as a colored polyline following the actual
 * roads driven (backend/app/services/distance.py's get_route_geometry,
 * via OSRM), home base to stop 1 to stop 2 etc. Falls back to a straight
 * line stop-to-stop if OSRM couldn't produce a route -- the "actual route
 * on a map" view, as opposed to MapView's plain colored-by-status dots
 * for every account.
 */
export function RouteMap({ routes }: { routes: RoutesByRep }) {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return
    const map = L.map(containerRef.current).setView([HOME_BASE_LAT, HOME_BASE_LON], 10)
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

    const repNames = sortRepNames(Object.keys(routes))
    const allPoints: [number, number][] = [[HOME_BASE_LAT, HOME_BASE_LON]]

    repNames.forEach((repName, repIndex) => {
      const color = REP_COLORS[repIndex % REP_COLORS.length]
      const stops = [...routes[repName].stops].sort((a, b) => a.stop_order - b.stop_order)
      // Each day is its own trip: back to home base between days.
      const stopPoints: [number, number][] = [[HOME_BASE_LAT, HOME_BASE_LON]]
      stops.forEach((s, i) => {
        if (i > 0 && s.day !== undefined && s.day !== stops[i - 1].day) {
          stopPoints.push([HOME_BASE_LAT, HOME_BASE_LON])
        }
        stopPoints.push([s.latitude, s.longitude])
      })
      allPoints.push(...stops.map((s): [number, number] => [s.latitude, s.longitude]))

      // Prefer the real road-following path from OSRM; fall back to
      // straight lines stop-to-stop when it's not available (OSRM down,
      // or no route found) so the map still shows *something* useful.
      const roadPoints = routes[repName].route_geometry
      L.polyline(roadPoints ?? stopPoints, { color, weight: 4, opacity: 0.95 }).addTo(layerGroup)

      for (const stop of stops) {
        L.circleMarker([stop.latitude, stop.longitude], {
          radius: 7,
          color: '#fff',
          fillColor: color,
          fillOpacity: 1,
          weight: 2,
        })
          .bindPopup(
            `<strong>#${stop.stop_order} ${escapeHtml(stop.account_name)}</strong><br/>` +
              `${escapeHtml(stop.city)} &middot; Rep: ${escapeHtml(repName)}` +
              `${stop.day !== undefined ? ` &middot; Day ${stop.day}` : ''}<br/>` +
              `${stop.distance_from_previous_miles}mi from previous stop<br/>` +
              `<em>${escapeHtml(stop.reason)}</em>`,
          )
          .addTo(layerGroup)
      }
    })

    if (allPoints.length > 1) {
      // The sidebar layout can still be settling the map container's
      // final pixel size on first mount (e.g. right after the sidebar's
      // width is established) -- fitBounds against a stale/zero size
      // produces a wildly wrong zoom (seen in practice: the whole
      // Southeast US instead of the ~50mi service area), even though
      // the coordinates themselves are correct. invalidateSize() forces
      // Leaflet to re-measure the container before fitting to it.
      map.invalidateSize()
      map.fitBounds(L.latLngBounds(allPoints), { padding: [30, 30] })
    } else {
      map.setView([HOME_BASE_LAT, HOME_BASE_LON], 10)
    }

    return () => {
      layerGroup.remove()
    }
  }, [routes])

  return <div ref={containerRef} className="map-container" />
}
