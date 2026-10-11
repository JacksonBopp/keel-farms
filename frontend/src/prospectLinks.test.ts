import { describe, expect, it } from 'vitest'
import { prospectLinks } from './prospectLinks'

describe('prospectLinks', () => {
  it('builds map, directions, and lookup links for a prospect', () => {
    const links = prospectLinks({
      name: "Kenny's Liquor",
      street_address: '123 Main St',
      city: 'Lithia',
      latitude: 27.86,
      longitude: -82.21,
    })

    expect(links.map((l) => l.label)).toEqual(['Map', 'Directions', 'Phone & website'])
    expect(links[0].href).toBe(
      'https://www.google.com/maps/search/?api=1&query=Kenny\'s%20Liquor%2C%20123%20Main%20St%2C%20Lithia%2C%20FL',
    )
    expect(links[1].href).toContain('destination=27.86,-82.21')
    expect(links[2].href).toContain('Lithia%20FL')
  })

  it('leaves out a missing street address', () => {
    const [map] = prospectLinks({ name: 'Bar', street_address: null, city: 'Tampa', latitude: 1, longitude: 2 })
    expect(map.href).toContain('Bar%2C%20Tampa%2C%20FL')
  })
})
