export type RecommendationAction = 'review' | 'increase_frequency' | 'maintain' | 'below_target' | 'on_demand'

// TBD: a new account, graded after its first 60 days (backend/app/services/grading.py).
export type AccountGrade = 'A' | 'B' | 'C' | 'D' | 'TBD'

// A grade that just dropped, or may (backend/app/services/grading.py):
// "watching" -- just under its cutoff, kept for now; "dropped" -- demoted
// after being watched; "falling_fast" -- demoted at once. A drop stays
// flagged until the next import.
export type GradeFlag = 'watching' | 'dropped' | 'falling_fast'

export type AccountRecommendation = {
  account_id: number
  account_name: string
  city: string
  street_address: string | null
  // Null for real accounts imported without a resolved address yet (see
  // backend/app/db/import_mobisoft.py) -- still shown in every
  // table/performance view, just not plotted on the map.
  latitude: number | null
  longitude: number | null
  rep_name: string
  // Prior calendar year's QuickBooks revenue; null with no QuickBooks history.
  last_year_sales: number | null
  avg_sale_per_stop: number
  zero_sale_rate: number
  // Null when none of the account's recent visits have dwell data (real
  // Mobisoft-imported visits don't carry it).
  avg_dwell_minutes: number | null
  visits_in_window: number
  // The sponsor's own A/B/C/D grading (backend/app/services/grading.py) --
  // decides visit cadence and whether the account gets a route stop.
  // Null only for a brand-new account with no visits.
  grade: AccountGrade | null
  grade_action: string
  service_frequency: string
  monthly_sales: number
  grade_reason: string
  grade_flag: GradeFlag | null
  recommendation: RecommendationAction
  reason: string
  // Null for on_demand accounts -- no standing schedule, visited only if
  // the customer specifically asks.
  recommended_visit_interval_days: number | null
  next_visit_due: string | null
  // S-2.4: the latest visit, and days past the cadence as of today -- 0 when
  // not overdue, null with no cadence (On-Demand). Optional for older fixtures.
  last_visit_date?: string
  days_overdue?: number | null
  // Exact counts for the period (S-5.1-5.4) -- the dashboard's figures are
  // sums of these over the rows shown. Optional for older fixtures.
  total_sales?: number
  zero_sale_stops?: number
  new_pod_visits?: number
  // Specification 3.2.2 -- a manager's pinned override, if any.
  // effective_interval_days is what actually determined
  // recommended_visit_interval_days/next_visit_due above; override_weekday
  // is stored but NOT enforced by route generation (see
  // override_weekday_enforced, always false today).
  override_interval_days: number | null
  override_weekday: number | null
  effective_interval_days: number | null
  override_weekday_enforced: boolean
}

/** The business values in force (GET /api/policy), read from the backend's
 * policy files so the screens show the numbers the backend uses. */
export type Policy = {
  target_sale_per_stop: number
  // The zero-sale rate the dashboard's is tracked against (S-5.1).
  zero_sale_baseline_rate?: number
  recommendation_lookback_days: number
  service_radius_miles: number
  max_day_loop_miles: number
  day_start: string
  average_speed_mph: number
  minutes_at_stop: number
  prospect_radius_miles: number
  near_route_miles: number
  monthly_sales_floors: Record<'A' | 'B' | 'C', number>
  grade_visit_interval_days: Record<'A' | 'B' | 'C', number>
}

export type PlanStatus = 'draft' | 'approved'

export type RoutePlanStop = {
  stop_id: number
  account_id: number
  account_name: string
  city: string
  street_address: string | null
  latitude: number | null
  longitude: number | null
  stop_order: number
  locked: boolean
  manually_added: boolean
}

export type RoutePlanByRep = Record<string, RoutePlanStop[]>

export type RoutePlanDetail = {
  id: number
  as_of: string
  status: PlanStatus
  created_at: string
  approved_at: string | null
  routes: RoutePlanByRep
}

// The full weekly plan the backend returns (manager_control.serialize_plan),
// built on the stop and plan fields above.
// What a stop is for (S-4.10); a label only, routing ignores it.
export type ActivityType = 'sales_visit' | 'delivery' | 'brand_ambassador'

export type PlanStop = RoutePlanStop & {
  // Optional so older responses and test fixtures still type-check.
  activity_type?: ActivityType
  // For the printed route sheet: the ZIP after the street address, the
  // account's grade ('A'-'D', 'TBD' for a new account) and its last visit.
  zip_code?: string | null
  grade?: string | null
  last_visit_date?: string | null
  // Planned arrival, e.g. '9:40 am', and the store's receiving hours (S-3.11).
  arrival_time?: string | null
  receiving_hours?: string | null
  // Set when a manager's edit put the stop on a blocked day or past closing.
  restriction_broken?: string | null
  // Miles from Keel Farms when a manager added an account beyond the
  // service radius (S-3.4); null otherwise.
  outside_service_area_miles?: number | null
  // The owning rep's name when another rep covers the stop this week.
  covering_for?: string | null
  // Drivers work from a daily route: each stop belongs to one day of the
  // week. `day` numbers the rep's days 1, 2, 3...; `day_stop_order` is the
  // stop's place within its day (`stop_order` is its place in the week).
  // The date and label are null only on plans saved before days existed.
  day: number
  day_date: string | null
  day_label: string | null
  day_stop_order: number
  distance_from_previous_miles: number
  due_date: string | null
  reason: string
  avg_sale_per_stop: number | null
  // A real visit was logged this week.
  visited_this_week: boolean
  // Suggested and not yet visited, but no longer due this week.
  no_longer_due: boolean
}

export type PlanTotals = {
  stops: number
  miles: number
  est_revenue: number
}

// One rep's day: what is shown above that day's stops.
export type PlanDay = PlanTotals & {
  day: number
  day_date: string | null
  day_label: string | null
  // From the rep's own check-in history, so the page can flag a day that
  // has been loaded past what the rep normally does, or a day they are
  // usually off.
  usual_max_stops: number
  is_usual_work_day: boolean
  // The rep was marked unavailable this day after the plan was made.
  rep_day_off?: boolean
  // The rep's hours that day ('8:00 am'), when they're back at Keel Farms,
  // and whether that's after their end time -- only an edit can make it so.
  // Optional for older fixtures.
  start?: string | null
  end?: string | null
  back_at?: string | null
  runs_past_end?: boolean
  // Keel Farms and back, and whether that's over the daily limit (S-3.6) --
  // again only an edit can make it so.
  loop_miles?: number | null
  day_limit_miles?: number | null
  over_day_limit?: boolean
  // Road path for just this day; null when OSRM wasn't reachable, and
  // always null on the live suggestion.
  route_geometry: [number, number][] | null
}

export type RemovedPlanStop = {
  stop_id: number
  account_id: number
  account_name: string
  city: string
  rep_name: string
  manually_added: boolean
}

export type NewlyDueAccount = {
  account_id: number
  account_name: string
  city: string
  rep_name: string
  due_date: string
  reason: string
  // Planned last week but not visited (once the data covers that week).
  // Optional so older responses and fixtures still type-check.
  skipped_last_week?: boolean
  // Came due since the plan was made but can't be routed (no pin, too far,
  // inactive rep): why, so adding it isn't offered.
  cannot_route?: string | null
}

// Why a due account is not a stop this week (S-3.2), in the backend's order.
export type UnscheduledReason =
  | 'no_location'
  | 'outside_service_area'
  | 'rep_inactive'
  | 'over_capacity'
  | 'delivery_restrictions'

// Another rep with room for an Over Capacity account: the day and place in
// it that adds the fewest straight-line miles. The manager accepts it by
// adding the stop; the account keeps its owner.
export type CoverSuggestion = {
  rep_id: number
  rep_name: string
  day_date: string
  day_label: string
  day_position: number
  extra_miles: number
}

// A due account the plan didn't schedule, as recorded when it was made.
export type UnscheduledAccount = {
  account_id: number
  account_name: string
  city: string
  rep_id: number
  rep_name: string
  grade: string | null
  due_date: string
  reason: UnscheduledReason
  // 'No location', 'Over Capacity'...
  reason_label: string
  // The specifics: '112 mi from Keel Farms (limit 80).'
  detail: string
  // Its address, for fixing a 'No location' entry in place (S-1.8).
  street_address?: string | null
  zip_code?: string | null
  // Also listed as Over Capacity in last week's plan.
  over_capacity_last_week: boolean
  // On Over Capacity accounts of a draft plan: another rep with room, or
  // null if none has room nearby. Absent on the live suggestion.
  cover_suggestion?: CoverSuggestion | null
}

// How a plan's week went (backend app/services/plan_review.py).
export type RepWeekReview = {
  rep_name: string
  planned: number
  visited: number
  not_visited: number
  // Share of planned stops visited, 0-1; null with nothing planned.
  completion: number | null
  off_plan_visits: number
  off_plan_accounts: string[]
  visits_logged: number
  zero_sale_visits: number
  sales_logged: number
}

export type PlanReview = {
  plan_id: number
  week_start: string
  week_end: string
  status: string
  // The last day the imported Mobisoft visits reach.
  data_through: string | null
  // none: no visits imported for the week yet; partial: the data ends
  // mid-week; complete: it covers the whole week.
  coverage: 'none' | 'partial' | 'complete'
  by_rep: RepWeekReview[]
  overall: { planned: number; visited: number; completion: number | null; off_plan_visits: number; sales_logged: number }
  not_visited: { account_id: number; account_name: string; city: string; rep_name: string; day_label: string | null }[]
}

// S-N3.1: how distances were measured -- by road, or straight-line when
// road routing (OSRM) was unavailable.
export type DistanceMode = 'road' | 'straight_line'

export type WeekPlan = Omit<RoutePlanDetail, 'routes'> & {
  week_start: string
  week_end: string
  // How the miles shown were measured just now, and how the stop order was
  // worked out when the plan was made or re-optimized (null: not recorded,
  // older plan). Optional for older fixtures.
  distances?: DistanceMode
  stop_order_distances?: DistanceMode | null
  is_current: boolean
  is_past: boolean
  // Draft and not a past week -- whether edit controls should be offered.
  editable: boolean
  updated_at: string
  routes: Record<string, PlanStop[]>
  days_by_rep: Record<string, PlanDay[]>
  // Road-following path per rep, as [lat, lon] pairs -- null when OSRM
  // wasn't reachable, in which case the map draws straight lines.
  route_geometry: Record<string, [number, number][] | null>
  totals: { by_rep: Record<string, PlanTotals>; overall: PlanTotals }
  // Compared with the original suggestion the plan was created from.
  changes: { added: number; removed: number; moved: number }
  removed_stops: RemovedPlanStop[]
  newly_due: NewlyDueAccount[]
  // Due accounts not scheduled, and why. null on a plan saved before the
  // list was recorded (reset to rebuild). Optional for older fixtures.
  unscheduled?: UnscheduledAccount[] | null
}

// A stop in the live suggestion -- what a plan stop is before anything is
// saved, so no stop id, locks, or flags.
export type SuggestedStop = Pick<
  PlanStop,
  | 'account_id'
  | 'account_name'
  | 'city'
  | 'zip_code'
  | 'latitude'
  | 'longitude'
  | 'stop_order'
  | 'day'
  | 'day_date'
  | 'day_label'
  | 'day_stop_order'
  | 'distance_from_previous_miles'
  | 'due_date'
  | 'reason'
  | 'avg_sale_per_stop'
  | 'arrival_time'
  | 'receiving_hours'
> & {
  // Optional: fixtures and older responses leave it out.
  street_address?: string | null
}

// The live suggested route for one week (not saved).
export type WeekSuggestion = {
  week_start: string
  week_end: string
  distances?: DistanceMode
  routes: Record<string, SuggestedStop[]>
  days_by_rep: Record<string, PlanDay[]>
  route_geometry: Record<string, [number, number][] | null>
  totals: { by_rep: Record<string, PlanTotals>; overall: PlanTotals }
  // Due accounts this suggestion leaves out, and why (S-3.2).
  unscheduled?: UnscheduledAccount[]
}

export type PlanWeek = {
  week_start: string
  week_end: string
  plan_id: number | null
  status: PlanStatus | null
  is_current: boolean
  is_past: boolean
}

export type RepPerformance = {
  rep_name: string
  // Null until a manager sets it for a rep the importer created from a new
  // Mobisoft agent code.
  role: string | null
  visits_in_window: number
  accounts_visited: number
  avg_sale_per_stop: number | null
  zero_sale_rate: number | null
  avg_dwell_minutes: number | null
  total_revenue: number
  // Specification 2.3.1 -- counted over the same lookback window as the
  // rest of this rep's numbers, not broken out by week yet.
  new_pods_count: number
}

export type RouteStop = {
  account_id: number
  account_name: string
  city: string
  street_address: string | null
  latitude: number
  longitude: number
  days_since_last_visit: number | null
  recommendation: string
  grade: AccountGrade | null
  grade_action: string
  reason: string
  distance_from_previous_miles: number
  stop_order: number
  // Which work day of the planning window (1-based) -- each day is one
  // out-and-back trip from Keel Farms. Absent on manager plan stops.
  day?: number
  day_label?: string // "Thu Oct 1"
  day_date?: string
  effective_interval_days: number | null
  override_weekday: number | null
  override_weekday_enforced: boolean
}

export type RepRoute = {
  stops: RouteStop[]
  // The actual road-following path through the stops (home base first),
  // as [lat, lon] pairs -- null when OSRM wasn't reachable or a route
  // couldn't be found, in which case the map falls back to straight
  // lines between stops.
  route_geometry: [number, number][] | null
  // Due stops beyond what the rep's usual work days can hold, lowest
  // priority first out (see backend/app/services/routing.py).
  overflow?: RouteStop[]
  // The rep's week in plain words (set by a manager, or estimated from
  // check-ins -- see backend/app/services/rep_week.py).
  schedule?: string
  // True when any of it is estimated from check-ins.
  estimated?: boolean
  // Each day's hours and when the rep is back, by YYYY-MM-DD.
  day_hours?: Record<
    string,
    {
      start: string
      end: string
      back_at: string
      runs_past_end: boolean
      loop_miles: number
      day_limit_miles: number
      over_day_limit: boolean
    }
  >
  capacity?: number
}

export type RoutesByRep = Record<string, RepRoute>

export type RepInfo = {
  id: number
  name: string
  // Null until a manager sets it (see RepPerformance.role).
  role: string | null
  // Null for real reps imported without a known hire date (see
  // backend/app/db/import_mobisoft.py) -- e.g. a confirmed long-tenured
  // rep whose exact start date isn't known yet.
  hire_date: string | null
  tenure_days: number | null
  tenure_label: string | null
  // Mobisoft agent code -- null for a rep added by hand with no code yet.
  agent_code: string | null
  is_active: boolean
  // True for a rep the importer created from an unknown agent code, until
  // a manager names them.
  needs_review: boolean
  // Upcoming days a manager marked the rep unavailable (S-3.10), YYYY-MM-DD.
  // Optional so older responses and test fixtures still type-check.
  days_off?: string[]
  // Active accounts the rep owns -- once the rep has left, these need a new
  // owner on Manage Accounts. Optional for older fixtures.
  active_accounts?: number
  // The week a manager set (S-3.5); null in a field = not set. Optional for
  // older fixtures.
  standard_week?: StandardWeek
  // What the rep's check-ins suggest, used for anything not set.
  estimated_week?: EstimatedWeek
}

export type StandardWeek = {
  weekdays: number[] | null // 0 = Monday
  start: string | null // 'HH:MM'
  end: string | null
  max_stops_per_day: number | null
  // The hours a day has when none are set.
  default_start: string
  default_end: string
}

export type EstimatedWeek = {
  weekdays: number[]
  stops_per_day: number
  typical_stops_per_day: number
  // False = too little history: a standard Mon-Fri week is assumed.
  from_check_ins: boolean
  description: string
}

// One rep's row in the Routes page's "Who's working this week" grid.
export type RepWeekSetup = {
  rep_id: number
  rep_name: string
  stops_per_day: number
  capacity: number
  days_estimated: boolean
  stops_estimated: boolean
  description: string
  days: {
    day_date: string
    working: boolean
    start: string
    end: string
    // Why: a day off, set for this week, the standard week, the check-in
    // estimate -- or null, not one of the rep's days.
    source: 'day_off' | 'this_week' | 'standard' | 'estimated' | null
  }[]
}

export type WeekSetup = { week_start: string; reps: RepWeekSetup[] }

// An active account whose rep has left, with a suggested new owner (S-3.3):
// the active rep who visited it most, else the one with most accounts in its
// city, else the one with the nearest account -- or none.
export type AccountNeedingRep = {
  account_id: number
  account_name: string
  city: string
  rep_id: number
  rep_name: string
  suggested_rep_id: number | null
  suggested_rep_name: string | null
  suggestion_reason: string | null
}

export type AccountType = 'liquor_store' | 'restaurant' | 'grocery' | 'bar' | 'other'

// The Accounts tab: every account (active and inactive), with its
// current grade/rank -- not the live-recommendations shape above.
export type AccountRecord = {
  id: number
  name: string
  account_type: AccountType
  city: string
  street_address: string | null
  zip_code: string | null
  rep_id: number
  rep_name: string
  is_active: boolean
  created_at: string
  updated_at: string
  override_interval_days: number | null
  override_weekday: number | null
  override_grade: AccountGrade | null
  grade: AccountGrade | null
  grade_action: string | null
  grade_reason: string | null
  grade_flag: GradeFlag | null
  // The sponsor's route-sheet grade and the date it was imported -- history
  // only; the grade above comes from visits.
  sheet_grade: string | null
  sheet_grade_date: string | null
  // When the store takes visits (S-3.11): weekdays it can't (0 = Monday)
  // and its receiving hours as "HH:MM". Optional so older fixtures type-check.
  blocked_weekdays?: number[]
  receiving_start?: string | null
  receiving_end?: string | null
  // The map pin (null when it has none, S-1.8) and who set it. Optional so
  // older fixtures type-check.
  latitude?: number | null
  longitude?: number | null
  location_source?: 'geocoded' | 'manager' | null
}

// An active account with no map pin (S-1.8), and why it couldn't be placed.
export type AccountNeedingLocation = {
  account_id: number
  account_name: string
  city: string
  street_address: string | null
  zip_code: string | null
  rep_name: string
  reason: string
}

// Where a typed address is (POST /api/accounts/{id}/locate) -- nothing saved.
export type LocationLookup =
  | { found: false }
  | { found: true; latitude: number; longitude: number; miles_from_keel_farms: number; outside_service_area: boolean }

// What an account's address and pin are saved as, with its distance.
export type SavedLocation = AccountRecord & { miles_from_keel_farms: number; outside_service_area: boolean }

export type ProspectTier = 'high_potential' | 'some_potential' | 'low_signal'

export type Prospect = {
  prospect_id: number
  name: string
  account_type: string
  city: string
  latitude: number
  longitude: number
  // From Florida's alcohol license file -- null for the synthetic demo seed.
  street_address: string | null
  license_series: string | null
  // Set when the prospect is a store of a known chain (Publix, Aldi...).
  chain: string | null
  miles_from_home: number
  nearby_high_performer_count: number
  nearest_existing_stop_miles: number | null
  tier: ProspectTier
  reason: string
  // One concrete action, e.g. which rep already stops nearby (optional so
  // older API responses and test fixtures still type-check).
  next_step?: string
}

// A prospect a rep could drop in on during a planned day, for a few extra
// miles at most (backend app/services/route_prospects.py).
export type OnTheWayProspect = Prospect & {
  extra_miles: number
  // The stop it fits after: 0 = on the way out from Keel Farms; the day's
  // last stop number = on the way back.
  after_stop: number
}

export type ActivationCandidate = {
  area_label: string
  latitude: number
  longitude: number
  account_count: number
  avg_sale_per_stop: number
  accounts_flagged_increase_frequency: number
  reason: string
}

export type DataSourceKind = 'florida_abt' | 'csv_upload'

export type RouteImportChangeSummary = {
  new_accounts: number
  changed_accounts: number
  matched_accounts: number
  review_items: string[]
  // Accounts the sheet grades differently from the app -- for review only;
  // importing the sheet never changes a grade.
  grade_differences: string[]
  new_account_details: string[]
  changed_account_details: string[]
  summary_lines: string[]
}

export type RouteImportFormatReport = {
  filename: string
  rows: number
  headers: string[]
  missing_columns: string[]
  unknown_columns: string[]
  renamed_columns: { received: string; recognized_as: string }[]
  duplicate_columns: string[]
  issues: string[]
  requires_approval: boolean
  is_route_sheet: boolean
  change_summary?: RouteImportChangeSummary
}

export type RouteImportResult = {
  format: RouteImportFormatReport
  stats: {
    rows: number
    matched: number
    created: number
    updated: number
    rep_updates: number
    review_rows: number
  }
  review_items: { account_name: string; field: string; value: string; candidate: string; note: string }[]
}

export type DataSource = {
  id: number
  name: string
  kind: DataSourceKind
  enabled: boolean
  has_uploaded_file: boolean
  last_refreshed_at: string | null
  last_refresh_status: 'success' | 'error' | 'review_required' | null
  last_refresh_message: string | null
  upload_type?: 'prospect_csv' | 'route_sheet' | null
}

export type DataSourceRefreshResult = {
  source: DataSource
  stats: {
    created: number
    skipped: number
    errors: string[]
    change_summary?: RouteImportChangeSummary
  }
}

export type ChatSummaryResponse = {
  question: string
  answer: string
}

// Mobisoft uploads (backend/app/services/mobisoft_upload.py). "Surveys"
// are Mobisoft survey records; every export is the full history, so each
// one is compared with what's stored.
export type ImportCounts = {
  filename: string
  file_sha256: string
  rows_in_file: number
  rows_used: number
  rows_left_out: number
  surveys_new: number
  surveys_unchanged: number
  // Held for a person to review -- not applied.
  surveys_changed: number
  // No longer in the export -- flagged, never deleted.
  surveys_missing: number
  visits_added: number
  visits_updated: number
  calls_added: number
}

export type ImportBatchRecord = ImportCounts & {
  id: number
  source: string
  imported_at: string
}

export type ImportProblem = {
  line: number
  // "error": the row was left out; "note": imported, but worth a look.
  severity: 'error' | 'note'
  message: string
}

export type ImportProblemDetail = ImportProblem & {
  // The row's cells exactly as the file had them.
  raw_cells: Record<string, string>
}

// One row of an account's grade history: written when its grade, or
// whether it's watched for a drop, changes.
export type GradeHistoryEntry = {
  id: number
  account_id: number
  account_name: string
  recorded_on: string
  grade: AccountGrade
  // Null on the account's first record.
  previous_grade: AccountGrade | null
  flag: GradeFlag | null
  monthly_sales: number
  reason: string
  cause: 'first' | 'import' | 'manager'
  import_batch_id: number | null
}

// What an import changed in grades: drops first. An account's first grade
// isn't a change, so those are only counted.
export type ImportGradeChanges = {
  grade_changes: GradeHistoryEntry[]
  graded_first_time: number
}

export type ImportPreview = ImportCounts &
  ImportGradeChanges & {
    new_accounts: number
    new_agent_codes: string[]
    // Set when this exact file was imported before -- applying it is refused.
    already_imported_at: string | null
    problems: ImportProblem[]
  }

// One account a person should look at after an import (S-1.7, S-1.8):
// reason is "Ambiguous match", "No match", "Similar spelling" or "No location".
export type ImportReviewItem = { account_name: string; reason: string; detail: string }

export type ImportApplyResult = ImportPreview & { batch_id: number; review_items?: ImportReviewItem[] }

// A QuickBooks Sales by Customer Summary upload (backend quickbooks_upload.py).
export type QuickbooksPreview = {
  filename: string
  years: number[]
  customers: number
  customer_months: number
  months_added: number
  months_updated: number
  months_unchanged: number
  linked_customers: number
  unlinked_customers: number
  // The biggest customers with no account in the app, at most 20.
  unlinked: { customer: string; total: number }[]
}

export type QuickbooksApplyResult = QuickbooksPreview & ImportGradeChanges

export type SurveyReviewItem = {
  survey_id: string
  status: 'changed' | 'rejected' | 'missing'
  customer: string
  visit_date: string
  agent_code: string
  // What the latest export has differently, in words; empty for "missing".
  // For "rejected", the change a person turned down.
  changes: string[]
  first_import_id: number
  last_seen_import_id: number
}

export type SurveyDecision = {
  survey_id: string
  // What accepting changed, in words, e.g. "visit on 2026-03-03 updated".
  effects: string[]
}

// Every active account past its visit cadence (S-2.4), most overdue first,
// and the ones never visited -- with when visits were last imported, since
// visits made after that aren't known yet.
export type OverdueAccount = {
  account_id: number
  account_name: string
  city: string
  rep_name: string
  grade: string
  interval_days: number | null
  last_visit_date: string
  due_date: string
  days_overdue: number
}

export type OverdueAccounts = {
  as_of: string
  visits_imported_through: string | null
  import_age_days: number | null
  stale_import: boolean
  overdue: OverdueAccount[]
  not_visited: Pick<OverdueAccount, 'account_id' | 'account_name' | 'city' | 'rep_name' | 'grade' | 'interval_days'>[]
}

// The days the dashboard's figures cover, and the last day of data.
export type DashboardPeriod = { start: string; end: string; data_through: string }
