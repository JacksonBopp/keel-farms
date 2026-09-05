import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef } from 'react'
import { REP_COLORS } from '../mapColors'
import type { RoutesByRep } from '../types'

// Same home-base coordinates as MapView.tsx (backend/app/core/constants.py).
const HOME_BASE_LAT = 28.0289229
const HOME_BASE_LON = -82.1561432

function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}

/** Plots each rep's stops as a colored polyline in visit order, home base
 * to stop 1 to stop 2 etc. -- the "actual route on a map" view, as opposed
 * to MapView's plain colored-by-status dots for every account.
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

    const repNames = Object.keys(routes).sort()
    const allPoints: [number, number][] = [[HOME_BASE_LAT, HOME_BASE_LON]]

    repNames.forEach((repName, repIndex) => {
      const color = REP_COLORS[repIndex % REP_COLORS.length]
      const stops = [...routes[repName]].sort((a, b) => a.stop_order - b.stop_order)
      const points: [number, number][] = [
        [HOME_BASE_LAT, HOME_BASE_LON],
        ...stops.map((s): [number, number] => [s.latitude, s.longitude]),
      ]
      allPoints.push(...points.slice(1))

      L.polyline(points, { color, weight: 2, opacity: 0.7 }).addTo(layerGroup)

      for (const stop of stops) {
        L.circleMarker([stop.latitude, stop.longitude], {
          radius: 6,
          color,
          fillColor: color,
          fillOpacity: 0.9,
          weight: 1,
        })
          .bindPopup(
            `<strong>#${stop.stop_order} ${escapeHtml(stop.account_name)}</strong><br/>` +
              `${escapeHtml(stop.city)} &middot; Rep: ${escapeHtml(repName)}<br/>` +
              `${stop.distance_from_previous_miles}mi from previous stop<br/>` +
              `<em>${escapeHtml(stop.reason)}</em>`,
          )
          .addTo(layerGroup)
      }
    })

    if (allPoints.length > 1) {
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
