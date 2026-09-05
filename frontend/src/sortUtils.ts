import type { AccountRecommendation, RecommendationAction } from './types'

export const ACTION_ORDER: RecommendationAction[] = [
  'review',
  'below_target',
  'maintain',
  'increase_frequency',
]

export type SortKey =
  | 'avg_sale_per_stop'
  | 'zero_sale_rate'
  | 'avg_dwell_minutes'
  | 'visits_in_window'
  | 'account_name'
  | 'rep_name'
  | 'recommendation'
  | 'next_visit_due'

// Status doesn't get an ascending/descending toggle -- with 4 categories,
// "reverse the order" only gives 2 of the 4 possible "put this one first"
// views. Instead it cycles through pinning each category to the front in
// turn (4 clicks = all 4 options), wrapping around the others in their
// normal severity order.
export function statusRank(action: RecommendationAction, pinIndex: number): number {
  const base = ACTION_ORDER.indexOf(action)
  return (base - pinIndex + ACTION_ORDER.length) % ACTION_ORDER.length
}

export function compareByKey(
  a: AccountRecommendation,
  b: AccountRecommendation,
  key: SortKey,
  asc: boolean,
  statusPinIndex = 0,
): number {
  if (key === 'recommendation') {
    return statusRank(a.recommendation, statusPinIndex) - statusRank(b.recommendation, statusPinIndex)
  }
  const av = a[key]
  const bv = b[key]
  const diff = typeof av === 'string' && typeof bv === 'string' ? av.localeCompare(bv) : (av as number) - (bv as number)
  return asc ? diff : -diff
}
