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

function chainable() {
  const obj: Record<string, unknown> = {}
  obj.addTo = () => obj
  obj.bindPopup = (html: string) => {
    popups.push(html)
    return obj
  }
  obj.remove = () => {}
  return obj
}

export const map = {
  setView: () => map,
  fitBounds: () => map,
  invalidateSize: () => map,
  remove: () => {},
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
}

export const leafletMock = { L, map, circleMarkerCalls, polylineCalls, popups, reset: resetLeafletMock }
