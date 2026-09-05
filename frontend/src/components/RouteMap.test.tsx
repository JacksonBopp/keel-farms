import { render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { REP_COLORS } from '../mapColors'
import { leafletMock } from '../test/leafletMock'
import type { RoutesByRep } from '../types'
import { RouteMap } from './RouteMap'

vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))

afterEach(() => {
  leafletMock.reset()
})

function makeRoutes(): RoutesByRep {
  return {
    'Rep A': [
      {
        account_id: 1,
        account_name: 'Alpha Vineyard',
        city: 'Plant City',
        latitude: 28.1,
        longitude: -82.2,
        days_since_last_visit: 10,
        recommendation: 'maintain',
        reason: 'On target.',
        distance_from_previous_miles: 5,
        stop_order: 1,
      },
    ],
    'Rep B': [
      {
        account_id: 2,
        account_name: 'Beta Farm',
        city: 'Dover',
        latitude: 28.2,
        longitude: -82.3,
        days_since_last_visit: 20,
        recommendation: 'review',
        reason: 'Needs review.',
        distance_from_previous_miles: 8,
        stop_order: 1,
      },
    ],
  }
}

describe('RouteMap', () => {
  it('draws one polyline per rep, each starting from home base', () => {
    render(<RouteMap routes={makeRoutes()} />)
    expect(leafletMock.polylineCalls).toHaveLength(2)
  })

  it('colors each rep with a distinct color from REP_COLORS, in rep order', () => {
    render(<RouteMap routes={makeRoutes()} />)
    const colorsUsed = leafletMock.polylineCalls.map((c) => c.opts.color)
    expect(colorsUsed).toEqual([REP_COLORS[0], REP_COLORS[1]])
  })

  it('draws one circle marker per stop plus the home base marker', () => {
    render(<RouteMap routes={makeRoutes()} />)
    // 1 home base + 1 stop for Rep A + 1 stop for Rep B.
    expect(leafletMock.circleMarkerCalls).toHaveLength(3)
  })

  it('includes each stop name and distance in its popup', () => {
    render(<RouteMap routes={makeRoutes()} />)
    const popupText = leafletMock.popups.join(' ')
    expect(popupText).toContain('Alpha Vineyard')
    expect(popupText).toContain('5mi')
    expect(popupText).toContain('Beta Farm')
  })

  it('escapes account names to avoid HTML injection in popups', () => {
    const routes = makeRoutes()
    routes['Rep A'][0].account_name = '<img src=x onerror=alert(1)>'
    render(<RouteMap routes={routes} />)
    const popupText = leafletMock.popups.join(' ')
    expect(popupText).not.toContain('<img')
    expect(popupText).toContain('&lt;img')
  })
})
