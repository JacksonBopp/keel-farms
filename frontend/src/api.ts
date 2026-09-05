import type {
  AccountRecommendation,
  ActivationCandidate,
  ChatSummaryResponse,
  Prospect,
  RepInfo,
  RepPerformance,
  RoutesByRep,
} from './types'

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

export async function fetchRepPerformance(lookbackDays?: number): Promise<RepPerformance[]> {
  const url = new URL(`${API_BASE_URL}/api/reps/performance`)
  if (lookbackDays) {
    url.searchParams.set('lookback_days', String(lookbackDays))
  }
  const res = await fetch(url)
  if (!res.ok) {
    throw new Error(`Failed to load rep performance (${res.status})`)
  }
  return res.json()
}

export async function fetchActivationCandidates(lookbackDays?: number): Promise<ActivationCandidate[]> {
  const url = new URL(`${API_BASE_URL}/api/activations`)
  if (lookbackDays) {
    url.searchParams.set('lookback_days', String(lookbackDays))
  }
  const res = await fetch(url)
  if (!res.ok) {
    throw new Error(`Failed to load activation candidates (${res.status})`)
  }
  return res.json()
}

export type ChatSummaryVariables = {
  question?: string
  rep?: string
  planningDays?: number
  lookbackDays?: number
}

export async function fetchChatSummary(vars: ChatSummaryVariables = {}): Promise<ChatSummaryResponse> {
  const url = new URL(`${API_BASE_URL}/api/chat/summary`)
  if (vars.question) url.searchParams.set('question', vars.question)
  if (vars.rep) url.searchParams.set('rep', vars.rep)
  if (vars.planningDays) url.searchParams.set('planning_days', String(vars.planningDays))
  if (vars.lookbackDays) url.searchParams.set('lookback_days', String(vars.lookbackDays))
  const res = await fetch(url)
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.detail ?? `Failed to get summary (${res.status})`)
  }
  return res.json()
}
