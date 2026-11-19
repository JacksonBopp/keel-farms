import type {
  AccountNeedingLocation,
  AccountNeedingRep,
  AccountRecommendation,
  AccountRecord,
  AccountType,
  ActivityType,
  ActivationCandidate,
  ChatSummaryResponse,
  DataSource,
  DataSourceKind,
  DataSourceRefreshResult,
  GradeHistoryEntry,
  ImportApplyResult,
  ImportBatchRecord,
  ImportGradeChanges,
  ImportPreview,
  QuickbooksApplyResult,
  QuickbooksPreview,
  ImportProblemDetail,
  LocationLookup,
  OnTheWayProspect,
  PlanReview,
  PlanWeek,
  Policy,
  Prospect,
  RepInfo,
  RepPerformance,
  RouteImportFormatReport,
  RouteImportResult,
  SavedLocation,
  SurveyDecision,
  SurveyReviewItem,
  DashboardPeriod,
  OverdueAccounts,
  WeekPlan,
  WeekSetup,
  WeekSuggestion,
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

/** The days a dashboard period covers, and the last day of data. */
export async function fetchDashboardPeriod(lookbackDays?: number, range?: PeriodRange): Promise<DashboardPeriod> {
  const url = new URL(`${API_BASE_URL}/api/recommendations/period`)
  periodParams(url, lookbackDays, range)
  return jsonOrError(await fetch(url), 'Failed to load the period')
}

/** Accounts past their visit cadence, and ones never visited (S-2.4). */
export async function fetchOverdueAccounts(): Promise<OverdueAccounts> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/overdue`)
  return jsonOrError(res, 'Failed to load overdue accounts')
}

/** A custom dashboard period (S-5.4), YYYY-MM-DD, instead of "last N days". */
export type PeriodRange = { start: string; end: string }

function periodParams(url: URL, lookbackDays?: number, range?: PeriodRange) {
  if (lookbackDays) url.searchParams.set('lookback_days', String(lookbackDays))
  if (range) {
    url.searchParams.set('start', range.start)
    url.searchParams.set('end', range.end)
  }
}

export async function fetchAccountRecommendations(
  lookbackDays?: number,
  range?: PeriodRange,
): Promise<AccountRecommendation[]> {
  const url = new URL(`${API_BASE_URL}/api/recommendations/accounts`)
  periodParams(url, lookbackDays, range)
  const res = await fetch(url)
  if (!res.ok) {
    throw new Error(`Failed to load recommendations (${res.status})`)
  }
  return res.json()
}

export async function fetchPolicy(): Promise<Policy> {
  const res = await fetch(`${API_BASE_URL}/api/policy`)
  if (!res.ok) {
    throw new Error(`Failed to load policy (${res.status})`)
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

/** The best prospects near each day's route, keyed like `days`. Each day's
 * stops are [lat, lon] in driving order. */
export async function fetchProspectsOnTheWay(
  days: { key: string; stops: [number, number][] }[],
): Promise<Record<string, OnTheWayProspect[]>> {
  const res = await fetch(`${API_BASE_URL}/api/prospects/on-the-way`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ days }),
  })
  if (!res.ok) {
    throw new Error(`Failed to find prospects on the way (${res.status})`)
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

export async function fetchDataSources(): Promise<DataSource[]> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources`)
  if (!res.ok) {
    throw new Error(`Failed to load data sources (${res.status})`)
  }
  return res.json()
}

export async function createDataSource(name: string, kind: DataSourceKind): Promise<DataSource> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, kind }),
  })
  if (!res.ok) {
    throw new Error(`Failed to add data source (${res.status})`)
  }
  return res.json()
}

export async function deleteDataSource(id: number): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources/${id}`, { method: 'DELETE' })
  if (!res.ok) {
    throw new Error(`Failed to remove data source (${res.status})`)
  }
}

export async function setDataSourceEnabled(id: number, enabled: boolean): Promise<DataSource> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  })
  if (!res.ok) {
    throw new Error(`Failed to update data source (${res.status})`)
  }
  return res.json()
}

export async function uploadDataSourceCsv(id: number, content: string): Promise<DataSource> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources/${id}/upload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.detail ?? `Failed to upload file (${res.status})`)
  }
  return res.json()
}

async function routeImportRequest(
  path: 'preview' | 'apply',
  filename: string,
  content: string,
  approve = false,
): Promise<RouteImportFormatReport | RouteImportResult> {
  const res = await fetch(`${API_BASE_URL}/api/route-import/${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename, content, approve }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : detail?.message ?? `Route import failed (${res.status})`)
  }
  return res.json()
}

export async function previewRouteImport(filename: string, content: string): Promise<RouteImportFormatReport> {
  return (await routeImportRequest('preview', filename, content)) as RouteImportFormatReport
}

export async function applyRouteImport(
  filename: string,
  content: string,
  approve = false,
): Promise<RouteImportResult> {
  return (await routeImportRequest('apply', filename, content, approve)) as RouteImportResult
}

export async function updateAccountOverride(
  accountId: number,
  body: { override_interval_days?: number | null; override_weekday?: number | null; override_grade?: string | null },
): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/${accountId}/override`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(errorBody?.detail ?? `Failed to update override (${res.status})`)
  }
}

/** When a store takes visits (S-3.11); replaces all three. */
export async function updateAccountReceiving(
  accountId: number,
  body: { blocked_weekdays: number[]; receiving_start: string | null; receiving_end: string | null },
): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/${accountId}/receiving`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(typeof errorBody?.detail === 'string' ? errorBody.detail : `Failed to save delivery hours (${res.status})`)
  }
}

export async function fetchAccountRecords(): Promise<AccountRecord[]> {
  const res = await fetch(`${API_BASE_URL}/api/accounts`)
  if (!res.ok) {
    throw new Error(`Failed to load accounts (${res.status})`)
  }
  return res.json()
}

export async function createAccount(body: {
  name: string
  account_type: AccountType
  city: string
  rep_id: number
  street_address?: string | null
  zip_code?: string | null
  latitude?: number | null
  longitude?: number | null
}): Promise<AccountRecord> {
  const res = await fetch(`${API_BASE_URL}/api/accounts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(errorBody?.detail ?? `Failed to create account (${res.status})`)
  }
  return res.json()
}

async function accountRequest<T>(url: string, method: string, body: unknown, failure: string): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(errorBody?.detail ?? `${failure} (${res.status})`)
  }
  return res.json()
}

// Where a typed address is, for the manager to confirm (S-1.8); saves nothing.
export function locateAccount(
  accountId: number,
  address: { street_address: string; city: string; zip_code: string | null },
): Promise<LocationLookup> {
  return accountRequest(`${API_BASE_URL}/api/accounts/${accountId}/locate`, 'POST', address, 'Failed to look up the address')
}

// Save the address and pin a manager confirmed; later imports keep it.
export function saveAccountLocation(
  accountId: number,
  location: { street_address: string | null; city: string; zip_code: string | null; latitude: number; longitude: number },
): Promise<SavedLocation> {
  return accountRequest(`${API_BASE_URL}/api/accounts/${accountId}/location`, 'PATCH', location, 'Failed to save the location')
}

export async function fetchAccountsNeedingLocation(): Promise<AccountNeedingLocation[]> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/needs-location`)
  if (!res.ok) {
    throw new Error(`Failed to load accounts with no location (${res.status})`)
  }
  return res.json()
}

// Give an account to another active rep (S-3.3).
export function updateAccountRep(accountId: number, repId: number): Promise<AccountRecord> {
  return accountRequest(`${API_BASE_URL}/api/accounts/${accountId}/rep`, 'PATCH', { rep_id: repId }, 'Failed to change rep')
}

// Several accounts to new reps at once: all saved, or none.
export function reassignAccounts(assignments: { account_id: number; rep_id: number }[]): Promise<AccountRecord[]> {
  return accountRequest(`${API_BASE_URL}/api/accounts/reassign`, 'POST', { assignments }, 'Failed to assign reps')
}

export async function fetchAccountsNeedingRep(): Promise<AccountNeedingRep[]> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/needs-rep`)
  if (!res.ok) {
    throw new Error(`Failed to load accounts needing a rep (${res.status})`)
  }
  return res.json()
}

export async function setAccountStatus(accountId: number, isActive: boolean): Promise<AccountRecord> {
  const res = await fetch(`${API_BASE_URL}/api/accounts/${accountId}/status`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ is_active: isActive }),
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(errorBody?.detail ?? `Failed to update account status (${res.status})`)
  }
  return res.json()
}

async function planRequest<T>(url: string, method: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => null)
    throw new Error(errorBody?.detail ?? `Plan request failed (${res.status})`)
  }
  return res.json()
}

export async function refreshDataSource(id: number, approve = false): Promise<DataSourceRefreshResult> {
  const res = await fetch(`${API_BASE_URL}/api/data-sources/${id}/refresh`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approve }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.detail ?? `Failed to refresh data source (${res.status})`)
  }
  return res.json()
}

// Weekly plans (one per Monday-Sunday week) for the Routes page.
const plansUrl = `${API_BASE_URL}/api/plans`

/** The plan for the week containing `day` (default: this week), created
 * from the suggested route the first time that week is opened. */
export function openWeekPlan(day?: string): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/week`, 'POST', { day: day ?? null })
}

export function fetchPlanWeeks(): Promise<PlanWeek[]> {
  return planRequest<PlanWeek[]>(`${plansUrl}/weeks`, 'GET')
}

/** The live suggested route for the week containing `day` (default:
 * this week) -- recalculated, not saved. */
export function fetchWeekSuggestion(day?: string): Promise<WeekSuggestion> {
  const url = new URL(`${plansUrl}/suggestion`)
  if (day) url.searchParams.set('day', day)
  return planRequest<WeekSuggestion>(url.toString(), 'GET')
}

/** How a plan's week went: its stops against the visits Mobisoft logged. */
export function fetchPlanReview(planId: number): Promise<PlanReview> {
  return planRequest<PlanReview>(`${plansUrl}/${planId}/review`, 'GET')
}

export function addWeekPlanStop(
  planId: number,
  // day_position: with day_date, its place in that day (1 = first).
  body: { rep_id: number; account_id: number; position?: number; day_date?: string; day_position?: number },
): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/stops`, 'POST', body)
}

export function updateWeekPlanStop(
  planId: number,
  stopId: number,
  body: { locked?: boolean; position?: number; day_date?: string; activity_type?: ActivityType },
): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/stops/${stopId}`, 'PATCH', body)
}

export function removeWeekPlanStop(planId: number, stopId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/stops/${stopId}`, 'DELETE')
}

export function restoreWeekPlanStop(planId: number, stopId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/stops/${stopId}/restore`, 'POST')
}

export function reoptimizeWeekPlan(planId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/reoptimize`, 'POST')
}

export function approveWeekPlan(planId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/approve`, 'POST')
}

export function reopenWeekPlan(planId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/reopen`, 'POST')
}

export function resetWeekPlan(planId: number): Promise<WeekPlan> {
  return planRequest<WeekPlan>(`${plansUrl}/${planId}/reset`, 'POST')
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

async function jsonOrError<T>(res: Response, fallback: string): Promise<T> {
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : `${fallback} (${res.status})`)
  }
  return res.json()
}

export async function updateRep(
  repId: number,
  changes: { name?: string; role?: string | null; hire_date?: string | null; is_active?: boolean; agent_code?: string | null },
): Promise<RepInfo> {
  const res = await fetch(`${API_BASE_URL}/api/reps/${repId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  })
  return jsonOrError(res, 'Failed to update rep')
}

/** A rep's standard week (S-3.5); null in a field = use the estimate or default. */
export async function setRepStandardWeek(
  repId: number,
  week: { weekdays: number[] | null; start: string | null; end: string | null; max_stops_per_day: number | null },
): Promise<RepInfo> {
  const res = await fetch(`${API_BASE_URL}/api/reps/${repId}/standard-week`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(week),
  })
  return jsonOrError(res, "Failed to save the rep's standard week")
}

/** Who works which day of the week containing `day` (default: this week). */
export async function fetchWeekSetup(day?: string): Promise<WeekSetup> {
  const query = day ? `?day=${day}` : ''
  const res = await fetch(`${API_BASE_URL}/api/reps/week${query}`)
  return jsonOrError(res, "Failed to load who's working this week")
}

/** One rep's day this week: off, or working with these hours (null = their
 * standard hours) -- or, with `null`, back to their standard week. */
export async function setRepWorkDay(
  repId: number,
  day: string,
  change: { working: boolean; start?: string | null; end?: string | null } | null,
): Promise<WeekSetup> {
  const res = await fetch(`${API_BASE_URL}/api/reps/${repId}/week/${day}`, {
    method: change ? 'PUT' : 'DELETE',
    ...(change ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change) } : {}),
  })
  return jsonOrError(res, "Failed to change the rep's day")
}

/** Mark a rep unavailable on a day, or available again (S-3.10). */
export async function setRepDayOff(repId: number, day: string, off: boolean): Promise<RepInfo> {
  const res = await fetch(`${API_BASE_URL}/api/reps/${repId}/days-off/${day}`, { method: off ? 'PUT' : 'DELETE' })
  return jsonOrError(res, off ? 'Failed to mark the day off' : 'Failed to clear the day off')
}

async function mobisoftUpload<T>(action: 'preview' | 'apply', filename: string, contentBase64: string): Promise<T> {
  const res = await fetch(`${API_BASE_URL}/api/imports/mobisoft/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename, content_base64: contentBase64 }),
  })
  return jsonOrError(res, action === 'preview' ? 'Could not check the file' : 'Import failed')
}

export async function previewMobisoftImport(filename: string, contentBase64: string): Promise<ImportPreview> {
  return mobisoftUpload('preview', filename, contentBase64)
}

export async function applyMobisoftImport(filename: string, contentBase64: string): Promise<ImportApplyResult> {
  return mobisoftUpload('apply', filename, contentBase64)
}

async function quickbooksUpload<T>(action: 'preview' | 'apply', filename: string, contentBase64: string): Promise<T> {
  const res = await fetch(`${API_BASE_URL}/api/imports/quickbooks/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename, content_base64: contentBase64 }),
  })
  return jsonOrError(res, action === 'preview' ? 'Could not check the file' : 'Import failed')
}

export async function previewQuickbooksImport(filename: string, contentBase64: string): Promise<QuickbooksPreview> {
  return quickbooksUpload('preview', filename, contentBase64)
}

export async function applyQuickbooksImport(filename: string, contentBase64: string): Promise<QuickbooksApplyResult> {
  return quickbooksUpload('apply', filename, contentBase64)
}

export async function fetchImports(): Promise<ImportBatchRecord[]> {
  return jsonOrError(await fetch(`${API_BASE_URL}/api/imports`), 'Failed to load import history')
}

export async function fetchImportProblems(importId: number): Promise<ImportProblemDetail[]> {
  return jsonOrError(await fetch(`${API_BASE_URL}/api/imports/${importId}/problems`), 'Failed to load problem rows')
}

export async function fetchImportGradeChanges(importId: number): Promise<ImportGradeChanges> {
  return jsonOrError(await fetch(`${API_BASE_URL}/api/imports/${importId}/grade-changes`), 'Failed to load grade changes')
}

export async function fetchGradeHistory(accountId: number): Promise<GradeHistoryEntry[]> {
  return jsonOrError(await fetch(`${API_BASE_URL}/api/accounts/${accountId}/grade-history`), 'Failed to load grade history')
}

export async function fetchSurveysForReview(status: SurveyReviewItem['status']): Promise<SurveyReviewItem[]> {
  const url = new URL(`${API_BASE_URL}/api/imports/mobisoft/surveys`)
  url.searchParams.set('status', status)
  return jsonOrError(await fetch(url), 'Failed to load surveys to review')
}

async function decideSurvey(surveyId: string, decision: 'accept' | 'reject'): Promise<SurveyDecision> {
  const res = await fetch(`${API_BASE_URL}/api/imports/mobisoft/surveys/${surveyId}/${decision}`, { method: 'POST' })
  return jsonOrError(res, decision === 'accept' ? 'Could not accept the change' : 'Could not reject the change')
}

export async function acceptSurveyChange(surveyId: string): Promise<SurveyDecision> {
  return decideSurvey(surveyId, 'accept')
}

export async function rejectSurveyChange(surveyId: string): Promise<SurveyDecision> {
  return decideSurvey(surveyId, 'reject')
}

export async function createRep(body: {
  name: string
  role?: string | null
  hire_date?: string | null
  agent_code?: string | null
}): Promise<RepInfo> {
  const res = await fetch(`${API_BASE_URL}/api/reps`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return jsonOrError(res, 'Failed to add rep')
}

