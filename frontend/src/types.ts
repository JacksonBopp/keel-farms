export type RecommendationAction = 'review' | 'increase_frequency' | 'maintain' | 'below_target'

export type AccountRecommendation = {
  account_id: number
  account_name: string
  city: string
  rep_name: string
  avg_sale_per_stop: number
  zero_sale_rate: number
  avg_dwell_minutes: number
  visits_in_window: number
  recommendation: RecommendationAction
  reason: string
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

export type RoutesByRep = Record<string, RouteStop[]>
