import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef, useState } from 'react'
import { locateAccount, saveAccountLocation } from '../api'
import type { SavedLocation } from '../types'
import { Button } from './ui/Button'

// Same home-base coordinates as RouteMap.tsx (backend/app/core/constants.py).
const HOME_BASE_LAT = 28.0289229
const HOME_BASE_LON = -82.1561432

export type LocationTarget = {
  id: number
  name: string
  street_address: string | null
  city: string
  zip_code: string | null
  latitude?: number | null
  longitude?: number | null
}

function parseCoordinate(text: string): number | null {
  const value = Number(text.trim())
  return text.trim() !== '' && Number.isFinite(value) ? value : null
}

/** Set an account's map location (S-1.8): type its address and Find on map
 * (the backend's geocoders, nothing saved), then confirm the pin -- click the
 * map to move it, or type the coordinates -- and Save. Imports keep a
 * location saved here. */
export function LocationEditor({
  account,
  onSaved,
  onCancel,
}: {
  account: LocationTarget
  onSaved: (saved: SavedLocation) => void
  onCancel: () => void
}) {
  const [street, setStreet] = useState(account.street_address ?? '')
  const [city, setCity] = useState(account.city === 'Unknown' ? '' : account.city)
  const [zip, setZip] = useState(account.zip_code ?? '')
  const [lat, setLat] = useState(account.latitude != null ? String(account.latitude) : '')
  const [lon, setLon] = useState(account.longitude != null ? String(account.longitude) : '')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ tone: 'info' | 'warning' | 'error'; text: string } | null>(null)

  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const pinRef = useRef<L.CircleMarker | null>(null)

  const latitude = parseCoordinate(lat)
  const longitude = parseCoordinate(lon)
  const hasPin = latitude !== null && longitude !== null

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return
    const map = L.map(containerRef.current).setView([HOME_BASE_LAT, HOME_BASE_LON], 10)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      maxZoom: 18,
    }).addTo(map)
    // Clicking the map places the pin there.
    map.on('click', (e: L.LeafletMouseEvent) => {
      setLat(e.latlng.lat.toFixed(6))
      setLon(e.latlng.lng.toFixed(6))
    })
    mapRef.current = map
    return () => {
      map.remove()
      mapRef.current = null
      pinRef.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    if (!hasPin) {
      pinRef.current?.remove()
      pinRef.current = null
      return
    }
    if (pinRef.current) {
      pinRef.current.setLatLng([latitude, longitude])
    } else {
      pinRef.current = L.circleMarker([latitude, longitude], {
        radius: 9,
        color: '#2b2018',
        fillColor: '#c98a1f',
        fillOpacity: 1,
        weight: 2,
      }).addTo(map)
    }
    map.panTo([latitude, longitude])
  }, [hasPin, latitude, longitude])

  async function find() {
    setBusy(true)
    setMessage(null)
    try {
      const result = await locateAccount(account.id, { street_address: street.trim(), city: city.trim(), zip_code: zip.trim() || null })
      if (!result.found) {
        setMessage({ tone: 'warning', text: "Couldn't find that address. Click the map where the store is, or type its coordinates." })
        return
      }
      setLat(result.latitude.toFixed(6))
      setLon(result.longitude.toFixed(6))
      setMessage(
        result.outside_service_area
          ? { tone: 'warning', text: `Found, ${result.miles_from_keel_farms} mi from Keel Farms -- outside the service area, so it won't be routed. Check the pin, then save.` }
          : { tone: 'info', text: `Found, ${result.miles_from_keel_farms} mi from Keel Farms. Check the pin -- click the map to move it -- then save.` },
      )
    } catch (err) {
      setMessage({ tone: 'error', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function save() {
    if (!hasPin) return
    setBusy(true)
    setMessage(null)
    try {
      const saved = await saveAccountLocation(account.id, {
        street_address: street.trim() || null,
        city: city.trim(),
        zip_code: zip.trim() || null,
        latitude,
        longitude,
      })
      onSaved(saved)
    } catch (err) {
      setMessage({ tone: 'error', text: (err as Error).message })
      setBusy(false)
    }
  }

  return (
    <div className="location-editor" role="group" aria-label={`Location of ${account.name}`}>
      <div className="location-editor-fields">
        <label>
          Street
          <input type="text" value={street} onChange={(e) => setStreet(e.target.value)} />
        </label>
        <label>
          City
          <input type="text" value={city} onChange={(e) => setCity(e.target.value)} />
        </label>
        <label>
          ZIP
          <input type="text" value={zip} onChange={(e) => setZip(e.target.value)} inputMode="numeric" />
        </label>
        <Button variant="secondary" className="btn-compact" onClick={find} disabled={busy || !street.trim() || !city.trim()}>
          Find on map
        </Button>
      </div>
      <div ref={containerRef} className="location-editor-map" aria-hidden="true" />
      <div className="location-editor-fields">
        <label>
          Latitude
          <input type="text" value={lat} onChange={(e) => setLat(e.target.value)} inputMode="decimal" />
        </label>
        <label>
          Longitude
          <input type="text" value={lon} onChange={(e) => setLon(e.target.value)} inputMode="decimal" />
        </label>
        <Button variant="primary" className="btn-compact" onClick={save} disabled={busy || !hasPin || !city.trim()}>
          Save location
        </Button>
        <Button variant="ghost" className="btn-compact" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
      </div>
      <p className="dashboard-hint">Click the map to place or move the pin, or type its coordinates.</p>
      {message && (
        <div className={`plan-notice plan-notice-${message.tone}`} role={message.tone === 'error' ? 'alert' : 'status'}>
          {message.text}
        </div>
      )}
    </div>
  )
}
