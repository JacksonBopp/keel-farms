import type { AccountRecommendation } from './types'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

export async function fetchHealth(): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE_URL}/api/health`)
    return res.ok
  } catch {
    return false
  }
}

export async function fetchAccountRecommendations(
  lookbackDays?: number,
): Promise<AccountRecommendation[]> {
  const url = new URL(`${API_BASE_URL}/api/recommendations/accounts`)
  if (lookbackDays) {
    url.searchParams.set('lookback_days', String(lookbackDays))
  }
  const res = await fetch(url)
  if (!res.ok) {
    throw new Error(`Failed to load recommendations (${res.status})`)
  }
  return res.json()
}
