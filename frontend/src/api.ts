import type { AccountRecommendation, ChatSummaryResponse, Prospect, RepInfo, RoutesByRep } from './types'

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

export async function fetchRoutes(planningDays?: number): Promise<RoutesByRep> {
  const url = new URL(`${API_BASE_URL}/api/routes`)
  if (planningDays) {
    url.searchParams.set('planning_days', String(planningDays))
  }
  const res = await fetch(url)
  if (!res.ok) {
    throw new Error(`Failed to load routes (${res.status})`)
  }
  return res.json()
}

export async function fetchProspects(): Promise<Prospect[]> {
  const res = await fetch(`${API_BASE_URL}/api/prospects`)
  if (!res.ok) {
    throw new Error(`Failed to load prospects (${res.status})`)
  }
  return res.json()
}

export async function fetchReps(): Promise<RepInfo[]> {
  const res = await fetch(`${API_BASE_URL}/api/reps`)
  if (!res.ok) {
    throw new Error(`Failed to load reps (${res.status})`)
  }
  return res.json()
}

export async function fetchChatSummary(question?: string): Promise<ChatSummaryResponse> {
  const url = new URL(`${API_BASE_URL}/api/chat/summary`)
  if (question) {
    url.searchParams.set('question', question)
  }
  const res = await fetch(url)
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.detail ?? `Failed to get summary (${res.status})`)
  }
  return res.json()
}
