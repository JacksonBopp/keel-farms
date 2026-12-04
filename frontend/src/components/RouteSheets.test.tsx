import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { fetchWeekSetup } from '../api'
import { addAppStyles } from '../test/appStyles'
import { expectNoA11yViolations } from '../test/axe'
import { dayStops, sheetDay, sheetPlan, sheetStop } from '../test/routeSheetFixtures'
import type { RepWeekSetup, WeekPlan } from '../types'
import { RouteSheets } from './RouteSheets'

vi.mock('../api')

// Avery: Mon (2 stops) and Wed (11 stops, two pages); Blake: Tue (3 stops).
function plan(overrides: Partial<WeekPlan> = {}): WeekPlan {
  return sheetPlan(
    {
      Avery: [
        sheetStop({ stop_id: 1, account_name: 'Anchors Tap', street_address: '1 Example St', arrival_time: '8:25 am' }),
        sheetStop({ stop_id: 2, account_name: 'Hilltop Market', day_stop_order: 2, activity_type: 'delivery', receiving_hours: '9:00 am - 11:00 am' }),
        ...dayStops(11, '2026-11-18', 20),
      ],
      Blake: dayStops(3, '2026-11-17', 100),
    },
    overrides,
  )
}

function open(overrides: { plan?: WeekPlan; reps?: string[]; day?: string } = {}) {
  const onClose = vi.fn()
  render(<RouteSheets plan={overrides.plan ?? plan()} initialReps={overrides.reps ?? ['Avery', 'Blake']} initialDay={overrides.day ?? 'week'} onClose={onClose} />)
  return { onClose, dialog: screen.getByRole('dialog', { name: 'Print route sheets' }) }
}

const count = () => screen.getByText(/· \d+ pages?$|Nothing to print/).textContent

beforeEach(() => {
  vi.mocked(fetchWeekSetup).mockResolvedValue({ week_start: '2026-11-16', reps: [] })
})

describe('RouteSheets', () => {
  it("shows every page of the week, each rep's overview first", async () => {
    const { dialog } = open()

    expect(count()).toBe('2 reps · 6 pages')
    const captions = within(dialog)
      .getAllByText(/^Sheet \d+ of 6$/)
      .map((el) => el.nextElementSibling?.textContent)
    expect(captions).toEqual([
      'Avery · Week overview',
      'Avery · Mon Nov 16',
      'Avery · Wed Nov 18, page 1 of 2',
      'Avery · Wed Nov 18, page 2 of 2',
      'Blake · Week overview',
      'Blake · Tue Nov 17',
    ])
    await expectNoA11yViolations()
  })

  it("prints each stop's arrival, address, notes and a Google Maps QR code", () => {
    open({ reps: ['Avery'], day: '2026-11-16' })

    const row = screen.getByText('Hilltop Market').closest('tr') as HTMLElement
    expect(within(row).getByText('Delivery')).toBeInTheDocument()
    expect(within(row).getByText('Receiving 9:00 AM – 11:00 AM')).toBeInTheDocument()
    const first = screen.getByText('Anchors Tap').closest('tr') as HTMLElement
    expect(within(first).getByText('1 Example St, Plant City 33563')).toBeInTheDocument()
    expect(within(first).getByText('8:25')).toBeInTheDocument()
    expect(screen.getByText('Monday, November 16, 2026')).toBeInTheDocument()
    expect(screen.getByText('Back at Keel Farms')).toBeInTheDocument()
    const qr = document.querySelector('.sheet-qr svg') as SVGElement
    expect(qr.dataset.qr).toMatch(/^https:\/\/www\.google\.com\/maps\/dir\/\?api=1&/)
  })

  it('leaves room for a two-digit arrival hour before the stop name (TC-4.3.2)', () => {
    onTestFinished(addAppStyles())
    open({ reps: ['Avery'], day: '2026-11-16' })

    // jsdom lays nothing out, so the arrival's width comes from Chrome: the
    // widest two-digit hour ("10:19 AM") at the sheet's size is 76.9px in
    // Atkinson Hyperlegible and 87.3px in Verdana, the font stack's fallback,
    // which the TC-4.3.2 PDF printed in (and where it ran into the name).
    // The column is the same width on screen and on paper.
    const WIDEST_ARRIVAL_PX = 87.3
    const row = screen.getByText('Anchors Tap').closest('tr') as HTMLElement
    const time = within(row).getByText('8:25').closest('td') as HTMLElement
    const stop = time.nextElementSibling as HTMLElement
    const column = parseFloat(getComputedStyle(document.querySelector('col.sheet-col-time')!).width)
    const timeStarts = parseFloat(getComputedStyle(time).paddingLeft)
    const nameStarts = column + parseFloat(getComputedStyle(stop).paddingLeft)
    expect(nameStarts - (timeStarts + WIDEST_ARRIVAL_PX)).toBeGreaterThanOrEqual(8)
  })

  it('narrows to the reps and day picked', async () => {
    const user = userEvent.setup()
    open()

    await user.click(screen.getByRole('button', { name: 'Blake', pressed: true }))
    expect(count()).toBe('1 rep · 4 pages')
    expect(screen.getByRole('button', { name: 'Tue 17' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Wed 18' }))
    expect(count()).toBe('1 rep · 2 pages')
    // An overview comes only with the whole week.
    expect(screen.getByRole('checkbox', { name: 'Week overview page' })).toBeDisabled()

    // The last rep can't be switched off.
    await user.click(screen.getByRole('button', { name: 'Avery', pressed: true }))
    expect(screen.getByRole('status')).toHaveTextContent('Keep at least one rep on.')
    expect(count()).toBe('1 rep · 2 pages')
  })

  it('opens on the rep and day it was asked for', () => {
    open({ reps: ['Blake'], day: '2026-11-17' })

    expect(screen.getByRole('button', { name: 'Blake', pressed: true })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Avery', pressed: false })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tue 17', pressed: true })).toBeInTheDocument()
    expect(count()).toBe('1 rep · 1 page')
  })

  it('leaves out the overview pages, and adds average sales, when asked', async () => {
    const user = userEvent.setup()
    open()

    expect(screen.queryByText('avg $142')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Sales figures' }))
    expect(screen.getAllByText('avg $142').length).toBeGreaterThan(0)

    await user.click(screen.getByRole('checkbox', { name: 'Week overview page' }))
    expect(count()).toBe('2 reps · 4 pages')
  })

  it("lists a day's problems above the sheets, not on them", () => {
    const late = plan()
    late.days_by_rep.Blake[0] = sheetDay({ day_date: '2026-11-17', stops: 3, runs_past_end: true, back_at: '5:44 pm', end: '4:30 pm' })
    const { dialog } = open({ plan: late })

    const warning = within(dialog).getByText(/check before printing/i).closest('div') as HTMLElement
    expect(warning).toHaveTextContent('Blake · Tue Nov 17: back about 5:44 PM, after the 4:30 PM end of day.')
    expect(dialog.querySelector('.route-sheets-desk')).not.toHaveTextContent(/after the 4:30 PM end of day/)
  })

  it('says when the miles are straight-line', () => {
    open({ plan: plan({ distances: 'straight_line' }), reps: ['Blake'], day: '2026-11-17' })
    expect(screen.getByText(/estimates from straight-line distances/)).toBeInTheDocument()
  })

  it("names a rep's day off on the week overview", async () => {
    vi.mocked(fetchWeekSetup).mockResolvedValue({
      week_start: '2026-11-16',
      reps: [{ rep_name: 'Blake', days: [{ day_date: '2026-11-18', working: false, start: '', end: '', source: 'day_off' }] } as unknown as RepWeekSetup],
    })
    open({ reps: ['Blake'] })

    expect(await screen.findByText('Day off')).toBeInTheDocument()
    expect(vi.mocked(fetchWeekSetup)).toHaveBeenCalledWith('2026-11-16')
  })

  it('prints with a file name for the PDF, then puts the page title back', async () => {
    const user = userEvent.setup()
    const titles: string[] = []
    const print = vi.spyOn(window, 'print').mockImplementation(() => titles.push(document.title))
    onTestFinished(() => print.mockRestore())
    document.title = 'KeelRoute'
    open({ reps: ['Blake'], day: '2026-11-17' })

    await user.click(screen.getByRole('button', { name: 'Print / Save as PDF' }))

    expect(titles).toEqual(['Keel Farms route sheet – Blake – Tue Nov 17'])
    window.dispatchEvent(new Event('afterprint'))
    expect(document.title).toBe('KeelRoute')
  })

  it('keeps Tab and Shift+Tab inside the dialog', async () => {
    const user = userEvent.setup()
    render(<button type="button">Behind the dialog</button>)
    const { dialog } = open()
    const inside = () => dialog.contains(document.activeElement)

    // From the title (where focus starts), Shift+Tab wraps to the last control.
    await user.tab({ shift: true })
    expect(inside()).toBe(true)
    // A full cycle forwards never reaches the page behind.
    for (let i = 0; i < 40; i++) {
      await user.tab()
      expect(inside()).toBe(true)
    }
    expect(screen.getByRole('button', { name: 'Behind the dialog' })).not.toHaveFocus()
  })

  it('closes with Close or the Escape key', async () => {
    const user = userEvent.setup()
    const { onClose } = open()

    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })
})
