/** Printed route sheets: what goes on which page, and the words on them.
 *
 * One page (or more, for a long day) per rep per day, in driving order, to
 * hand to reps on paper. A whole-week print opens each rep's bundle with a
 * week overview. Everything here is plain data so it can be tested without
 * a browser; RouteSheets.tsx draws it.
 *
 * Page breaks are worked out here, not left to the browser, so "page 1 of
 * 2" is always right and no stop is split across pages: each stop's row
 * height is worked out from how many lines its name, address and notes
 * take at the sheet's type sizes (see the .sheet rules in index.css). An
 * ordinary day fits 9 stops on page 1 and 12 on each page after.
 */
import { dayRouteLinks } from './routeMessage'
import type { PlanDay, PlanStop, RepWeekSetup, WeekPlan } from './types'

export type SheetsChoice = {
  reps: string[]
  // 'week', or one day's YYYY-MM-DD.
  day: string
  overview: boolean
  sales: boolean
}

export type DayPage = {
  kind: 'day'
  rep: string
  day: PlanDay
  // This page's stops, and the whole day's (for the header and the sketch).
  stops: PlanStop[]
  dayStops: PlanStop[]
  page: number
  of: number
}

export type WeekPage = { kind: 'week'; rep: string }

export type SheetPage = DayPage | WeekPage

// ---- Dates and times --------------------------------------------------------

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

function parseDay(iso: string): Date {
  return new Date(`${iso}T00:00:00`)
}

/** 'Nov 13' */
export function shortDate(iso: string): string {
  const d = parseDay(iso)
  return `${MONTHS[d.getMonth()].slice(0, 3)} ${d.getDate()}`
}

/** 'Tuesday, November 17, 2026' */
export function longDate(iso: string): string {
  const d = parseDay(iso)
  return `${WEEKDAYS[d.getDay()]}, ${MONTHS[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`
}

/** 'Tue Nov 17' */
export function dayName(iso: string): string {
  const d = parseDay(iso)
  return `${WEEKDAYS[d.getDay()].slice(0, 3)} ${shortDate(iso)}`
}

/** 'Week of November 16–21, 2026' (or across months, 'November 30 – December 5'). */
export function weekRange(weekStart: string, weekEnd: string): string {
  const a = parseDay(weekStart)
  const b = parseDay(weekEnd)
  const end = a.getMonth() === b.getMonth() ? `${b.getDate()}` : ` ${MONTHS[b.getMonth()]} ${b.getDate()}`
  return `Week of ${MONTHS[a.getMonth()]} ${a.getDate()}–${end}, ${b.getFullYear()}`
}

/** '9:40 am' (the backend's clock labels) -> { time: '9:40', ampm: 'AM' }. */
export function splitClock(label: string): { time: string; ampm: string } {
  const [time, ampm = ''] = label.trim().split(/\s+/)
  return { time, ampm: ampm.toUpperCase() }
}

/** '8:00 am' -> '8 AM'; '8:30 am' -> '8:30 AM'. */
export function hourLabel(label: string): string {
  const { time, ampm } = splitClock(label)
  return `${time.replace(/:00$/, '')} ${ampm}`
}

/** A backend UTC timestamp (maybe without a zone) -> 'Nov 10, 4:15 PM'. */
export function stampLabel(when: string | Date): string {
  const date = typeof when === 'string' ? new Date(/Z|[+-]\d\d:\d\d$/.test(when) ? when : `${when}Z`) : when
  return date.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

// ---- What a stop's row says -------------------------------------------------

export type StopTag = { label: string; solid?: boolean }
export type StopNote = { text: string; strong?: boolean }

const ACTIVITY_TAGS = { delivery: 'Delivery', brand_ambassador: 'Brand ambassador' } as const

/** The labels in front of a stop's notes: what kind of stop it is, and
 * anything unusual about whose it is. */
export function stopTags(stop: PlanStop): StopTag[] {
  const tags: StopTag[] = []
  if (stop.activity_type && stop.activity_type !== 'sales_visit') tags.push({ label: ACTIVITY_TAGS[stop.activity_type], solid: true })
  if (stop.covering_for) tags.push({ label: `Covering for ${stop.covering_for}` })
  if (stop.visited_this_week) tags.push({ label: 'Visited this week' })
  return tags
}

/** The receiving hours as printed: 'Receiving 9:00 AM – 11:00 AM'. */
function receivingLabel(hours: string): string {
  return `Receiving ${hours.replace(/\b(am|pm)\b/g, (m) => m.toUpperCase()).replace(' - ', ' – ')}`
}

/** The line under a stop's address: anything the rep must act on first
 * (marked ⚠), the store's receiving hours, and why the stop is due. */
export function stopNotes(stop: PlanStop): StopNote[] {
  const notes: StopNote[] = []
  if (stop.latitude === null || stop.longitude === null) {
    notes.push({ text: '⚠ No map pin: find it by the address. Not in the QR route.', strong: true })
  }
  if (stop.restriction_broken) {
    notes.push({ text: `⚠ ${stop.restriction_broken.replace(/\b(am|pm)\b/g, (m) => m.toUpperCase())}. Call ahead.`, strong: true })
  } else if (stop.receiving_hours) {
    notes.push({ text: receivingLabel(stop.receiving_hours) })
  }
  notes.push(...whyDue(stop))
  return notes
}

function whyDue(stop: PlanStop): StopNote[] {
  const day = stop.day_date
  const due = stop.due_date
  if (stop.manually_added) {
    if (!due) return [{ text: 'Added by your manager' }]
    return [{ text: `Added by your manager · ${day && due > day ? `not due until ${shortDate(due)}` : `due ${shortDate(due)}`}` }]
  }
  if (!due || stop.grade === 'D') return [{ text: 'On request only' }]
  const grade = stop.grade === 'TBD' ? 'New account' : stop.grade ? `Grade ${stop.grade}` : null
  const last = stop.last_visit_date ? `last visit ${shortDate(stop.last_visit_date)}` : 'first visit'
  const head = [grade, last, `due ${shortDate(due)}`].filter(Boolean).join(' · ')
  if (day && due < day) return [{ text: head }, { text: 'overdue', strong: true }]
  if (stop.no_longer_due) return [{ text: head }, { text: 'no longer due this week', strong: true }]
  return [{ text: head }]
}

// ---- Page breaks ------------------------------------------------------------

// Heights in CSS px at 96 per inch, measured in Chrome from the .sheet
// rules in index.css (change both together).
const SHEET_CONTENT = 1056 - 42 - 30 // Letter page less its top and bottom padding
const FOOTER = 31
const TABLE_HEAD = 38 // with the gap above it
const LAST_ROW = 50 // "Back at Keel Farms" or "Continued on page 2"
const FIRST_HEADER = 239
const FIRST_HEADER_NOTICE = 54 // the straight-line notice under the figures
const QR_ROW = 125 // each row of two QR codes, when a day needs 3 or more
const LATER_HEADER = 37
const SPARE = 2 // never fill a page to the last pixel

// The rep's name at the top of page 1: smaller when long, so it stays on
// one line beside the sketch (two at most).
const NAME_LINE = 35.7 // one line at the full size
const SMALL_NAME_LINE = 23.1
const SMALL_NAME_CHARS = 22

export function repNameSize(rep: string): 'large' | 'medium' | 'small' {
  return rep.length <= 13 ? 'large' : rep.length <= 17 ? 'medium' : 'small'
}

function nameExtra(rep: string): number {
  if (repNameSize(rep) !== 'small') return 0
  return Math.max(0, lines(rep.length, SMALL_NAME_CHARS) * SMALL_NAME_LINE - NAME_LINE)
}

// Characters a line holds in the stop column, by text style.
const NAME_CHARS = 38
const ADDRESS_CHARS = 52
const NOTE_CHARS = 64

const lines = (chars: number, perLine: number) => Math.max(1, Math.ceil(chars / perLine))

/** The full address line as printed. */
export function addressLine(stop: PlanStop): string {
  const place = [stop.city, stop.zip_code].filter(Boolean).join(' ')
  return stop.street_address ? `${stop.street_address}, ${place}` : place
}

/** The stop's average sale, printed under its arrival time when asked for
 * (there, it never makes a row taller). */
export function avgSaleLabel(stop: PlanStop): string | null {
  return stop.avg_sale_per_stop == null ? null : `avg $${Math.round(stop.avg_sale_per_stop).toLocaleString('en-US')}`
}

/** A stop row's estimated height. */
export function stopRowHeight(stop: PlanStop): number {
  // Tags are spaced-out capitals in a box; notes are split by a dot.
  const tags = stopTags(stop).reduce((n, t) => n + t.label.length * 1.25 + 3, 0)
  const notes = stopNotes(stop).reduce((n, note, i) => n + note.text.length + (i > 0 ? 1 : 0), 0)
  // Padding and border, then 19.55 px per name line, 18.1 per address line, 17.55 per notes line.
  const height = 11 + 19.55 * lines(stop.account_name.length, NAME_CHARS) + 18.1 * lines(addressLine(stop).length, ADDRESS_CHARS) + 2 + 17.55 * lines(tags + notes, NOTE_CHARS)
  return Math.max(height, 64)
}

/** A day's stops split into pages: as many as fit on each. `squeeze`
 * takes that many px off every page -- what the preview sets when a page it
 * drew came out taller than estimated (see RouteSheets.tsx). */
export function splitDay(
  stops: PlanStop[],
  { straightLine, mapLinks = 1, rep = '', squeeze = 0 }: { straightLine: boolean; mapLinks?: number; rep?: string; squeeze?: number },
): PlanStop[][] {
  const pages: PlanStop[][] = []
  let page: PlanStop[] = []
  let room = 0
  // A long day's 3+ QR codes stack in rows of two and can outgrow the sketch.
  const firstHeader = Math.max(
    FIRST_HEADER + (straightLine ? FIRST_HEADER_NOTICE : 0) + nameExtra(rep),
    mapLinks > 2 ? Math.ceil(mapLinks / 2) * QR_ROW : 0,
  )
  const budget = (first: boolean) => SHEET_CONTENT - FOOTER - TABLE_HEAD - LAST_ROW - (first ? firstHeader : LATER_HEADER) - SPARE - squeeze
  room = budget(true)
  for (const stop of stops) {
    const height = stopRowHeight(stop)
    if (page.length > 0 && height > room) {
      pages.push(page)
      page = []
      room = budget(false)
    }
    page.push(stop)
    room -= height
  }
  if (page.length > 0) pages.push(page)
  return pages
}

// ---- Which pages ------------------------------------------------------------

/** The reps that have stops, in name order. */
export function sheetReps(plan: WeekPlan): string[] {
  return Object.keys(plan.routes)
    .filter((rep) => plan.routes[rep].length > 0)
    .sort()
}

/** The days any of `reps` has stops, in date order. */
export function sheetDays(plan: WeekPlan, reps: string[]): string[] {
  const days = reps.flatMap((rep) => (plan.days_by_rep[rep] ?? []).filter((d) => d.stops > 0).map((d) => d.day_date))
  return [...new Set(days.filter((d): d is string => d !== null))].sort()
}

/** The key `buildPages`'s `squeeze` uses for one rep's day. */
export const dayKey = (rep: string, date: string) => `${rep}|${date}`

/** Every page to print, grouped by rep (overview first, then the days in
 * order), so the printed stack splits into one bundle per rep. */
export function buildPages(plan: WeekPlan, choice: SheetsChoice, squeeze: Record<string, number> = {}): SheetPage[] {
  const straightLine = plan.distances === 'straight_line'
  const pages: SheetPage[] = []
  for (const rep of sheetReps(plan).filter((r) => choice.reps.includes(r))) {
    const days = (plan.days_by_rep[rep] ?? []).filter(
      (d) => d.day_date !== null && d.stops > 0 && (choice.day === 'week' || d.day_date === choice.day),
    )
    if (days.length === 0) continue
    if (choice.day === 'week' && choice.overview) pages.push({ kind: 'week', rep })
    for (const day of days) {
      const dayStops = plan.routes[rep]
        .filter((s) => s.day_date === day.day_date)
        .sort((a, b) => a.day_stop_order - b.day_stop_order)
      const mapLinks = dayRouteLinks(dayStops, { compact: true }).length
      const split = splitDay(dayStops, { straightLine, mapLinks, rep, squeeze: squeeze[dayKey(rep, day.day_date as string)] ?? 0 })
      split.forEach((stops, i) => pages.push({ kind: 'day', rep, day, stops, dayStops, page: i + 1, of: split.length }))
    }
  }
  return pages
}

/** Problems with the chosen days that are the manager's to fix: shown
 * before printing, never printed. */
export function sheetWarnings(plan: WeekPlan, choice: SheetsChoice): string[] {
  const out: string[] = []
  for (const rep of sheetReps(plan).filter((r) => choice.reps.includes(r))) {
    for (const d of plan.days_by_rep[rep] ?? []) {
      if (!d.day_date || d.stops === 0 || (choice.day !== 'week' && d.day_date !== choice.day)) continue
      const where = `${rep} · ${dayName(d.day_date)}`
      if (d.rep_day_off) out.push(`${where}: marked as a day off since the plan was made.`)
      else if (!d.is_usual_work_day) out.push(`${where}: not one of ${rep}'s work days.`)
      if (d.runs_past_end && d.back_at && d.end) out.push(`${where}: back about ${hourLabel(d.back_at)}, after the ${hourLabel(d.end)} end of day.`)
      if (d.over_day_limit && d.loop_miles != null) out.push(`${where}: ${Math.round(d.loop_miles)} mi round trip, over the ${d.day_limit_miles ?? 160} mi limit.`)
    }
  }
  return out
}

/** The week overview's rows: every day Monday to Saturday (and Sunday if it
 * has stops), with the rep's hours and the towns in visiting order. */
export type WeekRow =
  | { kind: 'work'; date: string; day: PlanDay; towns: string[] }
  | { kind: 'off' | 'not_working' | 'no_stops'; date: string }

export function weekRows(plan: WeekPlan, rep: string, setup: RepWeekSetup | undefined): WeekRow[] {
  const byDate = new Map((plan.days_by_rep[rep] ?? []).filter((d) => d.day_date).map((d) => [d.day_date as string, d]))
  const dates = Array.from({ length: 7 }, (_, i) => {
    const d = parseDay(plan.week_start)
    d.setDate(d.getDate() + i)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  })
  return dates
    .filter((date, i) => i < 6 || (byDate.get(date)?.stops ?? 0) > 0)
    .map((date): WeekRow => {
      const day = byDate.get(date)
      if (day && day.stops > 0) {
        const towns = plan.routes[rep]
          .filter((s) => s.day_date === date)
          .sort((a, b) => a.day_stop_order - b.day_stop_order)
          .map((s) => s.city)
        return { kind: 'work', date, day, towns: towns.filter((t, i) => t !== towns[i - 1]) }
      }
      const known = setup?.days.find((d) => d.day_date === date)
      if (known?.source === 'day_off') return { kind: 'off', date }
      if (known && !known.working) return { kind: 'not_working', date }
      return { kind: 'no_stops', date }
    })
}

/** Suggested file name for "Save as PDF" (the browser takes the page title). */
export function sheetsTitle(plan: WeekPlan, choice: SheetsChoice): string {
  const reps = sheetReps(plan).filter((r) => choice.reps.includes(r))
  if (choice.day !== 'week' && reps.length === 1) return `Keel Farms route sheet – ${reps[0]} – ${dayName(choice.day)}`
  const when = choice.day === 'week' ? `week of ${shortDate(plan.week_start)}` : dayName(choice.day)
  return `Keel Farms route sheets – ${when}`
}
