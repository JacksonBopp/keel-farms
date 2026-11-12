import type { PlanDay, PlanStop, WeekPlan } from '../types'

// An approved week (Mon Nov 16 - Sun Nov 22, 2026) with invented reps,
// stores and addresses, for the route-sheet tests.

export function sheetStop(overrides: Partial<PlanStop> = {}): PlanStop {
  return {
    stop_id: 1,
    account_id: 1,
    account_name: 'Alpha Vineyard',
    city: 'Plant City',
    street_address: '1 Example St',
    zip_code: '33563',
    latitude: 28.05,
    longitude: -82.1,
    stop_order: 1,
    locked: false,
    manually_added: false,
    activity_type: 'sales_visit',
    arrival_time: '8:25 am',
    receiving_hours: null,
    restriction_broken: null,
    covering_for: null,
    day: 1,
    day_date: '2026-11-16',
    day_label: 'Mon Nov 16',
    day_stop_order: 1,
    distance_from_previous_miles: 6.4,
    due_date: '2026-11-18',
    reason: 'Coming due in 2 days.',
    avg_sale_per_stop: 142,
    grade: 'B',
    last_visit_date: '2026-11-04',
    visited_this_week: false,
    no_longer_due: false,
    ...overrides,
  }
}

/** `count` stops on one rep's day, spread east of Keel Farms. */
export function dayStops(count: number, day = '2026-11-16', firstId = 1, extra: Partial<PlanStop> = {}): PlanStop[] {
  return Array.from({ length: count }, (_, i) =>
    sheetStop({
      stop_id: firstId + i,
      account_id: firstId + i,
      account_name: `Store ${firstId + i}`,
      day_date: day,
      day_stop_order: i + 1,
      stop_order: i + 1,
      latitude: 28.03 + 0.01 * i,
      longitude: -82.1 + 0.01 * i,
      ...extra,
    }),
  )
}

export function sheetDay(overrides: Partial<PlanDay> = {}): PlanDay {
  return {
    day: 1,
    day_date: '2026-11-16',
    day_label: 'Mon Nov 16',
    stops: 1,
    miles: 20,
    est_revenue: 142,
    usual_max_stops: 12,
    is_usual_work_day: true,
    rep_day_off: false,
    start: '8:00 am',
    end: '5:00 pm',
    back_at: '3:20 pm',
    runs_past_end: false,
    loop_miles: 28.5,
    day_limit_miles: 160,
    over_day_limit: false,
    route_geometry: null,
    ...overrides,
  }
}

/** A plan from rep -> list of [day, stops] pairs. */
export function sheetPlan(byRep: Record<string, PlanStop[]>, overrides: Partial<WeekPlan> = {}): WeekPlan {
  const days_by_rep: Record<string, PlanDay[]> = {}
  for (const [rep, stops] of Object.entries(byRep)) {
    const dates = [...new Set(stops.map((s) => s.day_date as string))].sort()
    days_by_rep[rep] = dates.map((date, i) => {
      const mine = stops.filter((s) => s.day_date === date)
      return sheetDay({ day: i + 1, day_date: date, stops: mine.length, est_revenue: mine.length * 142 })
    })
  }
  return {
    id: 7,
    as_of: '2026-11-11',
    status: 'approved',
    created_at: '2026-11-10T15:00:00',
    approved_at: '2026-11-10T16:15:00',
    updated_at: '2026-11-10T16:15:00',
    week_start: '2026-11-16',
    week_end: '2026-11-22',
    distances: 'road',
    stop_order_distances: 'road',
    is_current: false,
    is_past: false,
    editable: false,
    routes: byRep,
    days_by_rep,
    route_geometry: {},
    totals: { by_rep: {}, overall: { stops: 0, miles: 0, est_revenue: 0 } },
    changes: { added: 0, removed: 0, moved: 0 },
    removed_stops: [],
    newly_due: [],
    unscheduled: [],
    ...overrides,
  }
}
