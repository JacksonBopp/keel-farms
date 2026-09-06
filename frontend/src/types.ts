export type RecommendationAction = 'review' | 'increase_frequency' | 'maintain' | 'below_target'

export type AccountRecommendation = {
  account_id: number
  account_name: string
  city: string
  latitude: number
  longitude: number
  rep_name: string
  avg_sale_per_stop: number
  zero_sale_rate: number
  avg_dwell_minutes: number
  visits_in_window: number
  recommendation: RecommendationAction
  reason: string
  recommended_visit_interval_days: number
  next_visit_due: string
}

export type RepPerformance = {
  rep_name: string
  role: string
  visits_in_window: number
  accounts_visited: number
  avg_sale_per_stop: number | null
  zero_sale_rate: number | null
  avg_dwell_minutes: number | null
  total_revenue: number
}

export type RouteStop = {
  account_id: number
  account_name: string
  city: string
  latitude: number
  longitude: number
  days_since_last_visit: number | null
  recommendation: string
  reason: string
  distance_from_previous_miles: number
  stop_order: number
}

export type RepRoute = {
  stops: RouteStop[]
  // The actual road-following path through the stops (home base first),
  // as [lat, lon] pairs -- null when OSRM wasn't reachable or a route
  // couldn't be found, in which case the map falls back to straight
  // lines between stops.
  route_geometry: [number, number][] | null
}

export type RoutesByRep = Record<string, RepRoute>

export type RepInfo = {
  name: string
  role: string
  hire_date: string
  tenure_days: number
  tenure_label: string
}

export type ProspectTier = 'high_potential' | 'some_potential' | 'low_signal'

export type Prospect = {
  prospect_id: number
  name: string
  account_type: string
  city: string
  latitude: number
  longitude: number
  nearby_high_performer_count: number
  nearest_existing_stop_miles: number | null
  tier: ProspectTier
  reason: string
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

export type DataSource = {
  id: number
  name: string
  kind: DataSourceKind
  enabled: boolean
  has_uploaded_file: boolean
  last_refreshed_at: string | null
  last_refresh_status: 'success' | 'error' | null
  last_refresh_message: string | null
}

export type DataSourceRefreshResult = {
  source: DataSource
  stats: { created: number; skipped: number; errors: string[] }
}

export type ChatSummaryResponse = {
  question: string
  answer: string
}
