import { describe, expect, it } from 'vitest'
import { dayRouteLinks } from './routeMessage'
import {
  avgSaleLabel,
  buildPages,
  sheetWarnings,
  sheetsTitle,
  splitDay,
  stopNotes,
  stopTags,
  weekRange,
  weekRows,
  type DayPage,
} from './routeSheets'
import { dayStops, sheetDay, sheetPlan, sheetStop } from './test/routeSheetFixtures'
import type { RepWeekSetup } from './types'

const WEEK = { reps: ['Avery', 'Blake'], day: 'week', overview: true, sales: false }
const notesText = (stop: Parameters<typeof stopNotes>[0]) => stopNotes(stop).map((n) => n.text)

describe('page breaks', () => {
  const plain = { straightLine: false }

  it.each([
    [1, [1]],
    [9, [9]],
    [10, [9, 1]],
    [21, [9, 12]],
    [22, [9, 12, 1]],
    [40, [9, 12, 12, 7]],
  ])('splits a day of %i ordinary stops into pages of %j', (count, sizes) => {
    expect(splitDay(dayStops(count), plain).map((p) => p.length)).toEqual(sizes)
  })

  it('fits fewer stops on a page when their names and notes run long', () => {
    const long = dayStops(9, '2026-11-16', 1, {
      account_name: 'The Exceptionally Long Named Bottle Shop and Deli',
      receiving_hours: '9:00 am - 11:00 am',
      covering_for: 'Casey',
    })
    expect(splitDay(long, plain).length).toBe(2)
  })

  it('leaves room on page 1 for the straight-line notice and for extra QR codes', () => {
    expect(splitDay(dayStops(9), { straightLine: true }).map((p) => p.length)).toEqual([8, 1])
    expect(splitDay(dayStops(9), { ...plain, mapLinks: 4 }).map((p) => p.length)[0]).toBeLessThan(9)
  })

  it('keeps every stop, in order', () => {
    const stops = dayStops(30)
    expect(splitDay(stops, plain).flat()).toEqual(stops)
  })
})

describe('which pages', () => {
  const plan = sheetPlan({
    Blake: dayStops(3, '2026-11-17', 100),
    Avery: [...dayStops(2, '2026-11-16', 1), ...dayStops(11, '2026-11-18', 20)],
  })

  it("groups pages by rep: each rep's overview, then their days in order", () => {
    const pages = buildPages(plan, WEEK)
    expect(pages.map((p) => (p.kind === 'week' ? `${p.rep} week` : `${p.rep} ${p.day.day_date} ${p.page}/${p.of}`))).toEqual([
      'Avery week',
      'Avery 2026-11-16 1/1',
      'Avery 2026-11-18 1/2',
      'Avery 2026-11-18 2/2',
      'Blake week',
      'Blake 2026-11-17 1/1',
    ])
    const second = pages[3] as DayPage
    expect(second.stops.map((s) => s.day_stop_order)).toEqual([10, 11])
    expect(second.dayStops).toHaveLength(11)
  })

  it('prints one day, for the reps picked, without overview pages', () => {
    const pages = buildPages(plan, { ...WEEK, reps: ['Avery'], day: '2026-11-18' })
    expect(pages.map((p) => p.kind)).toEqual(['day', 'day'])
    expect(buildPages(plan, { ...WEEK, day: '2026-11-17' }).map((p) => p.rep)).toEqual(['Blake'])
  })

  it('leaves out the overview when it is switched off', () => {
    expect(buildPages(plan, { ...WEEK, overview: false }).some((p) => p.kind === 'week')).toBe(false)
  })

  it('names the PDF after what is printed', () => {
    expect(sheetsTitle(plan, WEEK)).toBe('Keel Farms route sheets – week of Nov 16')
    expect(sheetsTitle(plan, { ...WEEK, reps: ['Blake'], day: '2026-11-17' })).toBe('Keel Farms route sheet – Blake – Tue Nov 17')
    expect(sheetsTitle(plan, { ...WEEK, day: '2026-11-17' })).toBe('Keel Farms route sheets – Tue Nov 17')
  })
})

describe('what a stop says', () => {
  it('says why it is due: grade, last visit and due date', () => {
    expect(notesText(sheetStop({}))).toEqual(['Grade B · last visit Nov 4 · due Nov 18'])
  })

  it('marks it overdue when it was due before its day', () => {
    const notes = stopNotes(sheetStop({ due_date: '2026-11-12' }))
    expect(notes.map((n) => n.text)).toEqual(['Grade B · last visit Nov 4 · due Nov 12', 'overdue'])
    expect(notes[1].strong).toBe(true)
  })

  it('names new, on-request and manager-added stops for what they are', () => {
    expect(notesText(sheetStop({ grade: 'TBD', last_visit_date: null }))).toEqual(['New account · first visit · due Nov 18'])
    expect(notesText(sheetStop({ grade: 'D', due_date: null }))).toEqual(['On request only'])
    expect(notesText(sheetStop({ manually_added: true, due_date: '2026-12-02' }))).toEqual(['Added by your manager · not due until Dec 2'])
    expect(notesText(sheetStop({ manually_added: true, due_date: null }))).toEqual(['Added by your manager'])
  })

  it('puts what the rep must act on first, marked ⚠', () => {
    const late = sheetStop({ receiving_hours: '9:00 am - 11:00 am', restriction_broken: 'Arrives about 12:16 pm; store receives 9:00 am - 11:00 am' })
    expect(notesText(late)[0]).toBe('⚠ Arrives about 12:16 PM; store receives 9:00 AM - 11:00 AM. Call ahead.')
    expect(notesText(sheetStop({ latitude: null, longitude: null }))[0]).toBe('⚠ No map pin: find it by the address. Not in the QR route.')
  })

  it('shows receiving hours', () => {
    expect(notesText(sheetStop({ receiving_hours: '9:00 am - 11:00 am' }))[0]).toBe('Receiving 9:00 AM – 11:00 AM')
  })

  it('labels the average sale, for the sales-figures option', () => {
    expect(avgSaleLabel(sheetStop({ avg_sale_per_stop: 1234.4 }))).toBe('avg $1,234')
    expect(avgSaleLabel(sheetStop({ avg_sale_per_stop: null }))).toBeNull()
  })

  it('tags deliveries, covered accounts and visits already made', () => {
    expect(stopTags(sheetStop({ activity_type: 'delivery', covering_for: 'Casey', visited_this_week: true }))).toEqual([
      { label: 'Delivery', solid: true },
      { label: 'Covering for Casey' },
      { label: 'Visited this week' },
    ])
    expect(stopTags(sheetStop({}))).toEqual([])
  })
})

describe('warnings before printing', () => {
  it("lists the chosen days' problems that are the manager's to fix", () => {
    const plan = sheetPlan({ Avery: dayStops(2, '2026-11-16') })
    plan.days_by_rep.Avery[0] = sheetDay({ stops: 2, runs_past_end: true, back_at: '5:44 pm', end: '4:30 pm', over_day_limit: true, loop_miles: 171.4 })
    expect(sheetWarnings(plan, { ...WEEK, reps: ['Avery'] })).toEqual([
      'Avery · Mon Nov 16: back about 5:44 PM, after the 4:30 PM end of day.',
      'Avery · Mon Nov 16: 171 mi round trip, over the 160 mi limit.',
    ])
    expect(sheetWarnings(plan, { ...WEEK, reps: ['Avery'], day: '2026-11-17' })).toEqual([])
  })
})

describe('week overview', () => {
  it('lists Monday to Saturday with each day off or empty day named', () => {
    const plan = sheetPlan({ Avery: [...dayStops(2, '2026-11-16'), sheetStop({ stop_id: 9, city: 'Lakeland', day_date: '2026-11-16', day_stop_order: 3 })] })
    const setup = {
      rep_name: 'Avery',
      days: [
        { day_date: '2026-11-17', working: false, start: '', end: '', source: 'day_off' },
        { day_date: '2026-11-21', working: false, start: '', end: '', source: null },
      ],
    } as unknown as RepWeekSetup
    const rows = weekRows(plan, 'Avery', setup)
    expect(rows.map((r) => r.kind)).toEqual(['work', 'off', 'no_stops', 'no_stops', 'no_stops', 'not_working'])
    expect(rows[0].kind === 'work' && rows[0].towns).toEqual(['Plant City', 'Lakeland'])
  })

  it('names the week, across a month end too', () => {
    expect(weekRange('2026-11-16', '2026-11-22')).toBe('Week of November 16–22, 2026')
    expect(weekRange('2026-11-30', '2026-12-06')).toBe('Week of November 30– December 6, 2026')
  })
})

describe('QR links', () => {
  it('are short Google Maps links from Keel Farms and back, split past 10 legs', () => {
    const one = dayRouteLinks(dayStops(9), { compact: true })
    expect(one).toHaveLength(1)
    expect(one[0].href).toMatch(/^https:\/\/www\.google\.com\/maps\/dir\/\?api=1&origin=28\.02892,-82\.15614&destination=28\.02892,-82\.15614&travelmode=driving&waypoints=28\.03000,-82\.10000%7C/)
    expect(one[0].href.length).toBeLessThan(330)

    const two = dayRouteLinks(dayStops(11), { compact: true })
    expect(two.map((l) => [l.firstStop, l.lastStop])).toEqual([
      [1, 6],
      [7, 11],
    ])
  })
})
