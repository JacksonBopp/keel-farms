import { describe, expect, it } from 'vitest'
import { dayRouteLinks, MAX_LEGS_PER_LINK, repDayMessage, type MessageStop } from './routeMessage'

const HOME = '28.028923,-82.156143'

function stops(count: number): MessageStop[] {
  return Array.from({ length: count }, (_, i) => ({
    account_name: `Store ${i + 1}`,
    city: 'Lakeland',
    day_stop_order: i + 1,
    latitude: 28 + i / 100,
    longitude: -82 - i / 100,
  }))
}

function parse(href: string) {
  const url = new URL(href)
  const waypoints = url.searchParams.get('waypoints')
  return {
    host: url.host + url.pathname,
    api: url.searchParams.get('api'),
    travelmode: url.searchParams.get('travelmode'),
    origin: url.searchParams.get('origin')!,
    destination: url.searchParams.get('destination')!,
    waypoints: waypoints ? waypoints.split('|') : [],
  }
}

// Every point the links drive through, in order, without repeating the
// point where one part ends and the next begins.
function drivenPoints(hrefs: string[]): string[] {
  return hrefs.flatMap((href, i) => {
    const p = parse(href)
    return [...(i === 0 ? [p.origin] : []), ...p.waypoints, p.destination]
  })
}

describe('dayRouteLinks', () => {
  it('opens a normal day as one Google Maps route from Keel Farms and back', () => {
    const links = dayRouteLinks(stops(9))
    expect(links).toHaveLength(1)
    const p = parse(links[0].href)
    expect(p.host).toBe('www.google.com/maps/dir/')
    expect([p.api, p.travelmode]).toEqual(['1', 'driving'])
    expect([p.origin, p.destination]).toEqual([HOME, HOME])
    expect(p.waypoints).toHaveLength(9)
    expect(p.waypoints[0]).toBe('28.000000,-82.000000')
    expect([links[0].firstStop, links[0].lastStop]).toEqual([1, 9])
  })

  it.each([10, 12, 19, 25])('splits %i stops into parts Google accepts, chained end to start', (count) => {
    const links = dayRouteLinks(stops(count))
    const legs = count + 1
    expect(links).toHaveLength(Math.ceil(legs / MAX_LEGS_PER_LINK))
    for (const link of links) expect(parse(link.href).waypoints.length).toBeLessThanOrEqual(9)
    for (let i = 1; i < links.length; i++) {
      expect(parse(links[i].href).origin).toBe(parse(links[i - 1].href).destination)
    }
    // Keel Farms, every stop once and in order, then Keel Farms.
    const expected = [HOME, ...stops(count).map((s) => `${s.latitude!.toFixed(6)},${s.longitude!.toFixed(6)}`), HOME]
    expect(drivenPoints(links.map((l) => l.href))).toEqual(expected)
    // The parts' stop ranges cover the day without gaps.
    expect(links[0].firstStop).toBe(1)
    expect(links[links.length - 1].lastStop).toBe(count)
    for (let i = 1; i < links.length; i++) expect(links[i].firstStop).toBe(links[i - 1].lastStop + 1)
  })

  it('shares the stops evenly instead of leaving a tiny last part', () => {
    const [first, second] = dayRouteLinks(stops(10))
    expect([first.firstStop, first.lastStop, second.firstStop, second.lastStop]).toEqual([1, 6, 7, 10])
  })

  it('leaves out stops without a map location, and has no link for a day with none', () => {
    const day = stops(3)
    day[1] = { ...day[1], latitude: null, longitude: null }
    const [link] = dayRouteLinks(day)
    expect(parse(link.href).waypoints).toEqual(['28.000000,-82.000000', '28.020000,-82.020000'])
    expect(dayRouteLinks([{ ...day[1] }])).toEqual([])
    expect(dayRouteLinks([])).toEqual([])
  })
})

describe('repDayMessage', () => {
  it('lists the stops in driving order with one route link', () => {
    const day = stops(2).reverse()
    const message = repDayMessage('Dana', 'Tue Oct 28', day)
    const lines = message.split('\n')
    expect(lines.slice(0, 3)).toEqual([
      'Keel Farms route for Dana, Tue Oct 28 (2 stops)',
      '1. Store 1, Lakeland',
      '2. Store 2, Lakeland',
    ])
    expect(lines[4]).toBe('Open in Google Maps (starts and ends at Keel Farms):')
    expect(lines[5]).toMatch(/^https:\/\/www\.google\.com\/maps\/dir\/\?/)
    expect(lines).toHaveLength(6)
  })

  it('labels each part of a long day with the stops it covers', () => {
    const lines = repDayMessage('Dana', 'Tue Oct 28', stops(12)).split('\n')
    expect(lines).toContain('Open in Google Maps, 2 parts (starts and ends at Keel Farms):')
    expect(lines.find((l) => l.startsWith('Part 1'))).toMatch(/^Part 1 \(stops 1-7\): https:/)
    expect(lines.find((l) => l.startsWith('Part 2'))).toMatch(/^Part 2 \(stops 8-12, then back to Keel Farms\): https:/)
  })

  it('adds prospects to drop in on, saying where each fits on the day', () => {
    const day = stops(3)
    day[1] = { ...day[1], latitude: null, longitude: null } // stop 2 has no pin, so the route is 1, 3
    const lines = repDayMessage('Dana', 'Tue Oct 28', day, [
      { name: 'Corner Bar', city: 'Lakeland', after_stop: 1, extra_miles: 0.42 },
      { name: 'Out Market', city: 'Dover', after_stop: 0, extra_miles: 0.04 },
      { name: 'Back Tavern', city: 'Plant City', after_stop: 2, extra_miles: 1.5 },
    ]).split('\n')
    expect(lines.slice(-4)).toEqual([
      'If you have time, drop in with samples (not customers yet):',
      '- Corner Bar, Lakeland: after stop 1, about 0.4 extra mi',
      '- Out Market, Dover: on the way out, under 0.1 extra mi',
      '- Back Tavern, Plant City: on the way back, about 1.5 extra mi',
    ])
  })

  it('tells the rep a stop is a delivery or brand ambassador activity', () => {
    const day = stops(3)
    day[0] = { ...day[0], activity_type: 'delivery' }
    day[1] = { ...day[1], activity_type: 'sales_visit' }
    day[2] = { ...day[2], activity_type: 'brand_ambassador' }
    expect(repDayMessage('Dana', 'Tue Oct 28', day).split('\n').slice(1, 4)).toEqual([
      '1. Store 1, Lakeland [Delivery]',
      '2. Store 2, Lakeland',
      '3. Store 3, Lakeland [Brand ambassador]',
    ])
  })

  it('says which stops have no map pin, and sends no link when none can be routed', () => {
    const message = repDayMessage('Dana', 'Tue Oct 28', [
      { account_name: 'Corner Bar', city: 'Tampa', day_stop_order: 1, latitude: null, longitude: null },
    ])
    expect(message).toBe(
      'Keel Farms route for Dana, Tue Oct 28 (1 stop)\n1. Corner Bar, Tampa (no map pin, not in the route links)',
    )
  })
})
