export type RecommendationAction = 'review' | 'increase_frequency' | 'maintain' | 'below_target'

export type AccountRecommendation = {
  account_id: number
  account_name: string
  city: string
  rep_name: string
  avg_sale_per_stop: number
  zero_sale_rate: number
  visits_in_window: number
  recommendation: RecommendationAction
  reason: string
}
