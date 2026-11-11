/** Manual mock for the `leaflet` module, used by RouteMap.test.tsx and
 * MapView.test.tsx. Real Leaflet manipulates layout/DOM APIs jsdom doesn't
 * fully implement (tile image loads, pixel-based positioning), so -- same
 * philosophy as the backend mocking httpx for Ollama/OSRM -- we mock the
 * library and assert on what our components *tell* it to draw, not on
 * actual rendered pixels.
 *
 * Test files should register the mock with:
 *   vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))
 * and separately `import { leafletMock } from '../test/leafletMock'` to
 * inspect calls -- both resolve to the same cached module instance.
 */
export const circleMarkerCalls: { latlng: [number, number]; opts: Record<string, unknown> }[] = []
export const polylineCalls: { points: [number, number][]; opts: Record<string, unknown> }[] = []
export const popups: string[] = []
// Handlers a component registered with map.on(...) -- clickMap() fires them.
export const mapHandlers: Record<string, ((e: { latlng: { lat: number; lng: number } }) => void)[]> = {}

function chainable() {
  const obj: Record<string, unknown> = {}
  obj.addTo = () => obj
  obj.bindPopup = (html: string) => {
    popups.push(html)
    return obj
  }
  obj.remove = () => {}
  obj.setLatLng = () => obj
  return obj
}

export const map = {
  setView: () => map,
  fitBounds: () => map,
  invalidateSize: () => map,
  remove: () => {},
  on: (event: string, handler: (e: { latlng: { lat: number; lng: number } }) => void) => {
    ;(mapHandlers[event] ??= []).push(handler)
    return map
  },
  panTo: () => map,
}

/** As if the user clicked the map at (lat, lng). */
export function clickMap(lat: number, lng: number) {
  for (const handler of mapHandlers.click ?? []) handler({ latlng: { lat, lng } })
}

export const L = {
  map: () => map,
  tileLayer: () => chainable(),
  layerGroup: () => chainable(),
  circleMarker: (latlng: [number, number], opts: Record<string, unknown>) => {
    circleMarkerCalls.push({ latlng, opts })
    return chainable()
  },
  polyline: (points: [number, number][], opts: Record<string, unknown>) => {
    polylineCalls.push({ points, opts })
    return chainable()
  },
  latLngBounds: (points: [number, number][]) => points,
}

export function resetLeafletMock() {
  circleMarkerCalls.length = 0
  polylineCalls.length = 0
  popups.length = 0
  for (const key of Object.keys(mapHandlers)) delete mapHandlers[key]
}

export const leafletMock = { L, map, circleMarkerCalls, polylineCalls, popups, clickMap, reset: resetLeafletMock }
