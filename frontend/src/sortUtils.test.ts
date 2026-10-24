import { describe, expect, it } from 'vitest'
import { ACTION_ORDER, compareByKey, statusRank } from './sortUtils'
import type { AccountRecommendation, RecommendationAction } from './types'

function account(overrides: Partial<AccountRecommendation>): AccountRecommendation {
  return {
    account_id: 1,
    account_name: 'A',
    city: 'Plant City',
    latitude: 28.0,
    longitude: -82.1,
    rep_name: 'Rep A',
    avg_sale_per_stop: 100,
    zero_sale_rate: 0,
    avg_dwell_minutes: 10,
    visits_in_window: 5,
    recommendation: 'maintain',
    reason: '',
    recommended_visit_interval_days: 14,
    next_visit_due: '2026-09-10',
    override_interval_days: null,
    override_weekday: null,
    effective_interval_days: 14,
    override_weekday_enforced: false,
    street_address: null,
    last_year_sales: null,
    grade: 'C',
    grade_action: 'Monitor',
    service_frequency: 'Monthly',
    monthly_sales: 100,
    grade_reason: 'Grade C: $100/month.',
    grade_flag: null,
    ...overrides,
  }
}

describe('statusRank', () => {
  it('ranks in severity order (on_demand worst) when nothing is pinned', () => {
    const ranks = ACTION_ORDER.map((action) => statusRank(action, 0))
    expect(ranks).toEqual(ACTION_ORDER.map((_, i) => i))
  })

  it('pinning a category moves it to rank 0 and wraps the rest in order', () => {
    // Pin 'maintain' to the front; the rest keep their normal severity
    // order, wrapping around after increase_frequency.
    const pinIndex = ACTION_ORDER.indexOf('maintain')
    const ranked = [...ACTION_ORDER].sort(
      (a, b) => statusRank(a, pinIndex) - statusRank(b, pinIndex),
    )
    const rotated = [...ACTION_ORDER.slice(pinIndex), ...ACTION_ORDER.slice(0, pinIndex)]
    expect(ranked).toEqual(rotated)
  })

  it('cycling through all pin indices covers every category as the front', () => {
    const fronts = ACTION_ORDER.map((_, pinIndex) => {
      const sorted = [...ACTION_ORDER].sort(
        (a, b) => statusRank(a, pinIndex) - statusRank(b, pinIndex),
      )
      return sorted[0]
    })
    expect(new Set(fronts)).toEqual(new Set(ACTION_ORDER))
  })
})

describe('compareByKey', () => {
  it('sorts numeric fields ascending', () => {
    const a = account({ avg_sale_per_stop: 50 })
    const b = account({ avg_sale_per_stop: 150 })
    expect(compareByKey(a, b, 'avg_sale_per_stop', true)).toBeLessThan(0)
    expect(compareByKey(a, b, 'avg_sale_per_stop', false)).toBeGreaterThan(0)
  })

  it('sorts string fields with locale compare', () => {
    const a = account({ account_name: 'Alpha' })
    const b = account({ account_name: 'Beta' })
    expect(compareByKey(a, b, 'account_name', true)).toBeLessThan(0)
    expect(compareByKey(a, b, 'account_name', false)).toBeGreaterThan(0)
  })

  it('treats equal values as a tie regardless of direction', () => {
    const a = account({ visits_in_window: 5 })
    const b = account({ visits_in_window: 5 })
    // Negating a tie (0) can produce -0 in JS, which is still a tie.
    expect(compareByKey(a, b, 'visits_in_window', true)).toBeCloseTo(0)
    expect(compareByKey(a, b, 'visits_in_window', false)).toBeCloseTo(0)
  })

  it('ignores the asc flag for recommendation and uses the pin index instead', () => {
    const review = account({ recommendation: 'review' })
    const maintain = account({ recommendation: 'maintain' })
    // With no pin, review outranks (sorts before) maintain either way --
    // there is no ascending/descending toggle for this field.
    expect(compareByKey(review, maintain, 'recommendation', true, 0)).toBeLessThan(0)
    expect(compareByKey(review, maintain, 'recommendation', false, 0)).toBeLessThan(0)
  })

  it('full sort matches severity order for every recommendation category', () => {
    const rows: AccountRecommendation[] = (
      ['maintain', 'review', 'increase_frequency', 'below_target', 'on_demand'] as RecommendationAction[]
    ).map((recommendation) => account({ recommendation }))
    const sorted = [...rows].sort((a, b) => compareByKey(a, b, 'recommendation', true, 0))
    expect(sorted.map((r) => r.recommendation)).toEqual(ACTION_ORDER)
  })

  it('sorts next_visit_due chronologically as an ISO date string', () => {
    const soon = account({ next_visit_due: '2026-09-05' })
    const later = account({ next_visit_due: '2026-10-01' })
    expect(compareByKey(soon, later, 'next_visit_due', true)).toBeLessThan(0)
    expect(compareByKey(soon, later, 'next_visit_due', false)).toBeGreaterThan(0)
  })
})
