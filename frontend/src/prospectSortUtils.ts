import type { Prospect, ProspectTier } from './types'

export const TIER_ORDER: ProspectTier[] = ['high_potential', 'some_potential', 'low_signal']

export type ProspectSortKey =
  | 'tier'
  | 'name'
  | 'city'
  | 'account_type'
  | 'nearby_high_performer_count'
  | 'nearest_existing_stop_miles'
  | 'miles_from_home'

export function compareProspectsByKey(a: Prospect, b: Prospect, key: ProspectSortKey, asc: boolean): number {
  if (key === 'tier') {
    const diff = TIER_ORDER.indexOf(a.tier) - TIER_ORDER.indexOf(b.tier)
    return asc ? diff : -diff
  }
  if (key === 'nearest_existing_stop_miles') {
    // Unknown distance always sorts last, regardless of direction.
    if (a.nearest_existing_stop_miles === null && b.nearest_existing_stop_miles === null) return 0
    if (a.nearest_existing_stop_miles === null) return 1
    if (b.nearest_existing_stop_miles === null) return -1
    const diff = a.nearest_existing_stop_miles - b.nearest_existing_stop_miles
    return asc ? diff : -diff
  }
  const av = a[key]
  const bv = b[key]
  const diff =
    typeof av === 'string' && typeof bv === 'string' ? av.localeCompare(bv) : (av as number) - (bv as number)
  return asc ? diff : -diff
}
