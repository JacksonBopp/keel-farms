import { describe, expect, it } from 'vitest'
import { compareProspectsByKey } from './prospectSortUtils'
import type { Prospect } from './types'

function prospect(overrides: Partial<Prospect>): Prospect {
  return {
    prospect_id: 1,
    name: 'A',
    account_type: 'restaurant',
    city: 'Plant City',
    latitude: 28.0,
    longitude: -82.1,
    street_address: null,
    license_series: null,
    chain: null,
    miles_from_home: 10,
    nearby_high_performer_count: 0,
    nearest_existing_stop_miles: 5,
    tier: 'some_potential',
    reason: '',
    ...overrides,
  }
}

describe('compareProspectsByKey', () => {
  it('ranks tiers best-potential-first ascending', () => {
    const high = prospect({ tier: 'high_potential' })
    const low = prospect({ tier: 'low_signal' })
    expect(compareProspectsByKey(high, low, 'tier', true)).toBeLessThan(0)
    expect(compareProspectsByKey(high, low, 'tier', false)).toBeGreaterThan(0)
  })

  it('sorts numeric fields in the requested direction', () => {
    const a = prospect({ nearby_high_performer_count: 2 })
    const b = prospect({ nearby_high_performer_count: 8 })
    expect(compareProspectsByKey(a, b, 'nearby_high_performer_count', true)).toBeLessThan(0)
    expect(compareProspectsByKey(a, b, 'nearby_high_performer_count', false)).toBeGreaterThan(0)
  })

  it('sorts unknown (null) distance last regardless of direction', () => {
    const known = prospect({ nearest_existing_stop_miles: 3 })
    const unknown = prospect({ nearest_existing_stop_miles: null })
    expect(compareProspectsByKey(known, unknown, 'nearest_existing_stop_miles', true)).toBeLessThan(0)
    expect(compareProspectsByKey(unknown, known, 'nearest_existing_stop_miles', true)).toBeGreaterThan(0)
    // Even reversing direction shouldn't pull unknowns to the front.
    expect(compareProspectsByKey(known, unknown, 'nearest_existing_stop_miles', false)).toBeLessThan(0)
    expect(compareProspectsByKey(unknown, known, 'nearest_existing_stop_miles', false)).toBeGreaterThan(0)
  })

  it('treats two unknown distances as a tie', () => {
    const a = prospect({ nearest_existing_stop_miles: null })
    const b = prospect({ nearest_existing_stop_miles: null })
    expect(compareProspectsByKey(a, b, 'nearest_existing_stop_miles', true)).toBe(0)
  })

  it('sorts string fields with locale compare', () => {
    const a = prospect({ name: 'Alpha' })
    const b = prospect({ name: 'Beta' })
    expect(compareProspectsByKey(a, b, 'name', true)).toBeLessThan(0)
    expect(compareProspectsByKey(a, b, 'name', false)).toBeGreaterThan(0)
  })
})
