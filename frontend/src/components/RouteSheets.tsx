import '@fontsource/atkinson-hyperlegible/400.css'
import '@fontsource/atkinson-hyperlegible/700.css'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { fetchWeekSetup } from '../api'
import { dayRouteLinks } from '../routeMessage'
import {
  addressLine,
  avgSaleLabel,
  buildPages,
  dayKey,
  dayName,
  hourLabel,
  longDate,
  repNameSize,
  sheetDays,
  sheetReps,
  sheetsTitle,
  sheetWarnings,
  splitClock,
  stampLabel,
  stopNotes,
  stopTags,
  weekRange,
  weekRows,
  type DayPage,
  type SheetsChoice,
} from '../routeSheets'
import type { PlanStop, RepWeekSetup, WeekPlan } from '../types'
import { QrCode } from './QrCode'
import { RouteSketch, type SketchLoop } from './RouteSketch'
import { Button } from './ui/Button'

const SHEET_WIDTH = 816 // US Letter at 96 px per inch
const WEEKDAY_DASH = ['1 3', '', '7 4', '2 3', '10 3 2 3', '5 2', '9 2 1 2'] // Sun..Sat

type Props = {
  plan: WeekPlan
  // What to start with: the reps on screen, and 'week' or one day.
  initialReps: string[]
  initialDay: string
  onClose: () => void
}

/** Print preview for an approved week's route sheets: pick reps and days,
 * see the exact pages, then print them or save them as a PDF from the
 * browser's print window. Covers the app while open; only the sheets print. */
// What Tab can reach inside the dialog.
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export function RouteSheets({ plan, initialReps, initialDay, onClose }: Props) {
  const allReps = sheetReps(plan)
  const allDays = sheetDays(plan, allReps)
  const [reps, setReps] = useState<string[]>(() => {
    const picked = allReps.filter((r) => initialReps.includes(r))
    return picked.length > 0 ? picked : allReps
  })
  const [chosenDay, setDay] = useState(allDays.includes(initialDay) ? initialDay : 'week')
  const [overview, setOverview] = useState(true)
  const [sales, setSales] = useState(false)
  const [setup, setSetup] = useState<RepWeekSetup[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [printedAt] = useState(() => new Date())
  // Px taken off a day's pages after one came out taller than estimated.
  const [squeeze, setSqueeze] = useState<Record<string, number>>({})
  const titleRef = useRef<HTMLHeadingElement>(null)
  const dialogRef = useRef<HTMLDivElement>(null)
  const deskRef = useRef<HTMLDivElement>(null)

  const repDays = sheetDays(plan, reps)
  // A day picked for some reps may have no stops for others.
  const day = chosenDay === 'week' || repDays.includes(chosenDay) ? chosenDay : 'week'
  const choice: SheetsChoice = { reps, day, overview, sales }
  const pages = buildPages(plan, choice, squeeze)
  const warnings = sheetWarnings(plan, choice)
  const repCount = new Set(pages.map((p) => p.rep)).size

  // The rep's days off and work days, for the week overview's empty days.
  useEffect(() => {
    let cancelled = false
    fetchWeekSetup(plan.week_start)
      .then((data) => {
        if (!cancelled) setSetup(data.reps)
      })
      .catch(() => {}) // the overview just says "No stops" instead
    return () => {
      cancelled = true
    }
  }, [plan.week_start])

  // Open as a dialog: focus moves in, Esc closes, Tab stays inside (the page
  // behind is covered, so focus there would be invisible), the page behind
  // doesn't scroll, and focus goes back where it was on close.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    titleRef.current?.focus()
    document.body.classList.add('route-sheets-open')
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
      if (e.key !== 'Tab' || !dialogRef.current) return
      const items = [...dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)]
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement as HTMLElement | null
      const inList = active != null && items.includes(active)
      if (e.shiftKey && (active === first || !inList)) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && (active === last || !inList)) {
        e.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.body.classList.remove('route-sheets-open')
      document.removeEventListener('keydown', onKey)
      before?.focus?.()
    }
  }, [onClose])

  // The page breaks are estimates; if a drawn sheet overflows its page (a
  // name that wraps more than expected, say), split that day again with
  // less room per page. Printing uses this same layout, so nothing is cut.
  // Checked whenever a sheet's table changes size, e.g. once the font loads.
  // Re-checked after every re-split too, until nothing overflows.
  const layoutKey =
    pages.map((p) => (p.kind === 'day' ? `${dayKey(p.rep, p.day.day_date as string)}:${p.stops.length}` : p.rep)).join(',') +
    JSON.stringify(squeeze)
  useLayoutEffect(() => {
    const desk = deskRef.current
    if (!desk || typeof ResizeObserver === 'undefined') return
    let live = true
    const check = () => {
      // Not while the sheet font is still loading: the stand-in is wider.
      if (!live || (document.fonts && document.fonts.status !== 'loaded')) return
      const over = [...desk.querySelectorAll<HTMLElement>('.sheet[data-day]')]
        .filter((sheet) => sheet.scrollHeight > sheet.clientHeight + 1)
        .map((sheet) => sheet.dataset.day as string)
      if (over.length === 0) return
      setSqueeze((prev) => {
        const grow = over.filter((key) => (prev[key] ?? 0) < 600)
        return grow.length === 0 ? prev : { ...prev, ...Object.fromEntries(grow.map((key) => [key, (prev[key] ?? 0) + 24])) }
      })
    }
    const observer = new ResizeObserver(check)
    desk.querySelectorAll('.sheet[data-day] table').forEach((table) => observer.observe(table))
    document.fonts?.ready.then(check)
    return () => {
      live = false
      observer.disconnect()
    }
  }, [layoutKey])

  // Shrink the Letter pages to fit a narrow window (printing uses full size).
  useLayoutEffect(() => {
    const desk = deskRef.current
    if (!desk || typeof ResizeObserver === 'undefined') return
    const fit = () => desk.style.setProperty('--sheet-zoom', String(Math.min(1, Math.max(0.3, (desk.clientWidth - 32) / SHEET_WIDTH))))
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(desk)
    return () => observer.disconnect()
  }, [])

  const print = () => printAs(sheetsTitle(plan, choice))

  function toggleRep(rep: string) {
    if (reps.includes(rep)) {
      if (reps.length === 1) {
        setNotice('Keep at least one rep on.')
        return
      }
      setReps(reps.filter((r) => r !== rep))
    } else {
      setReps(allReps.filter((r) => r === rep || reps.includes(r)))
    }
    setNotice(null)
  }

  const footerLeft = `${plan.status === 'approved' ? 'Approved plan' : 'Plan'}, last changed ${stampLabel(plan.updated_at)} · Printed ${stampLabel(printedAt)}`
  const setupByRep = new Map(setup.map((r) => [r.rep_name, r]))

  return createPortal(
    <div ref={dialogRef} className="route-sheets" role="dialog" aria-modal="true" aria-labelledby="route-sheets-title">
      <div className="route-sheets-bar">
        <div className="route-sheets-top">
          <div className="route-sheets-title">
            <h2 id="route-sheets-title" ref={titleRef} tabIndex={-1}>
              Print route sheets
            </h2>
            <span className="route-sheets-week">{weekRange(plan.week_start, plan.week_end)}</span>
            <span className="plan-status plan-status-approved">Approved ✓</span>
          </div>
          <div className="route-sheets-actions">
            <Button variant="secondary" onClick={onClose}>
              Close
            </Button>
            <Button variant="primary" onClick={print} disabled={pages.length === 0}>
              Print / Save as PDF
            </Button>
          </div>
        </div>
        <div className="route-sheets-controls">
          <div className="route-sheets-group" role="group" aria-labelledby="route-sheets-reps">
            <span className="route-sheets-label" id="route-sheets-reps">
              Reps
            </span>
            {allReps.map((rep) => (
              <button key={rep} type="button" className="route-sheets-chip" aria-pressed={reps.includes(rep)} onClick={() => toggleRep(rep)}>
                {rep}
              </button>
            ))}
          </div>
          <div className="route-sheets-group" role="group" aria-labelledby="route-sheets-days">
            <span className="route-sheets-label" id="route-sheets-days">
              Days
            </span>
            <span className="route-sheets-seg">
              <button type="button" aria-pressed={day === 'week'} onClick={() => setDay('week')}>
                Whole week
              </button>
              {allDays.map((iso) => (
                <button
                  key={iso}
                  type="button"
                  aria-pressed={day === iso}
                  disabled={!repDays.includes(iso)}
                  title={repDays.includes(iso) ? undefined : 'No stops for these reps'}
                  onClick={() => setDay(iso)}
                >
                  {dayName(iso).replace(/^(\w+) \w+ /, '$1 ')}
                </button>
              ))}
            </span>
          </div>
          <div className="route-sheets-group">
            <label className={`route-sheets-check${day === 'week' ? '' : ' is-off'}`} title={day === 'week' ? undefined : 'Week overview pages come with whole-week prints'}>
              <input type="checkbox" checked={overview} disabled={day !== 'week'} onChange={(e) => setOverview(e.target.checked)} />
              Week overview page
            </label>
            <label className="route-sheets-check">
              <input type="checkbox" checked={sales} onChange={(e) => setSales(e.target.checked)} />
              Sales figures
            </label>
          </div>
          <span className="route-sheets-count" aria-live="polite">
            {pages.length > 0
              ? `${repCount} ${repCount === 1 ? 'rep' : 'reps'} · ${pages.length} ${pages.length === 1 ? 'page' : 'pages'}`
              : 'Nothing to print'}
          </span>
        </div>
        {warnings.length > 0 && (
          <div className="plan-notice plan-notice-warning route-sheets-warn">
            <strong>Check before printing.</strong> These stay on your screen; they don't appear on the sheets.
            <ul>
              {warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </div>
        )}
        <p className="route-sheets-hint" role="status">
          {notice ?? 'Print opens your browser\'s print window: pick a printer, or "Save as PDF" to keep a file.'}
        </p>
      </div>

      <div className="route-sheets-desk" ref={deskRef}>
        {pages.map((page, i) => (
          <section className="route-sheets-frame" key={`${page.rep}-${page.kind === 'day' ? `${page.day.day_date}-${page.page}` : 'week'}`}>
            <div className="route-sheets-cap">
              <span>
                Sheet {i + 1} of {pages.length}
              </span>
              <span>
                {page.rep} ·{' '}
                {page.kind === 'week'
                  ? 'Week overview'
                  : `${dayName(page.day.day_date as string)}${page.of > 1 ? `, page ${page.page} of ${page.of}` : ''}`}
              </span>
            </div>
            {page.kind === 'week' ? (
              <WeekSheet plan={plan} rep={page.rep} setup={setupByRep.get(page.rep)} sales={sales} footerLeft={footerLeft} />
            ) : (
              <DaySheet plan={plan} page={page} sales={sales} footerLeft={footerLeft} />
            )}
          </section>
        ))}
        {pages.length === 0 && <p className="route-sheets-empty">No stops for the reps and days picked.</p>}
      </div>
    </div>,
    document.body,
  )
}

/** Opens the browser's print window with `title` as the page title, which
 * the browser offers as the PDF's file name; puts the old title back after. */
async function printAs(title: string) {
  // Wait for the sheet font, or the first print can fall back to another.
  await document.fonts?.ready
  const before = document.title
  document.title = title
  const restore = () => {
    document.title = before
    window.removeEventListener('afterprint', restore)
  }
  window.addEventListener('afterprint', restore)
  window.print()
}

function Figures({ items, grid }: { items: [string, ReactNode][]; grid?: boolean }) {
  return (
    <div className={`sheet-figs${grid ? ' sheet-figs-grid' : ''}`}>
      {items.map(([label, value]) => (
        <div className="sheet-fig" key={label}>
          <span className="sheet-fig-k">{label}</span>
          <span className="sheet-fig-v">{value}</span>
        </div>
      ))}
    </div>
  )
}

function Clock({ label }: { label: string | null | undefined }) {
  if (!label) return <>—</>
  const { time, ampm } = splitClock(label)
  return (
    <>
      {time} <small>{ampm}</small>
    </>
  )
}

function StraightLineNotice({ plan }: { plan: WeekPlan }) {
  if (plan.distances !== 'straight_line') return null
  return <p className="sheet-notice">Miles and times are estimates from straight-line distances: road routing was unavailable.</p>
}

function sketchStops(stops: PlanStop[]) {
  return stops
    .filter((s) => s.latitude !== null && s.longitude !== null)
    .map((s) => ({ n: s.day_stop_order, lat: s.latitude as number, lon: s.longitude as number, town: s.city }))
}

function DaySheet({ plan, page, sales, footerLeft }: { plan: WeekPlan; page: DayPage; sales: boolean; footerLeft: string }) {
  const { rep, day, stops, dayStops } = page
  const date = day.day_date as string
  const last = stops[stops.length - 1]
  const isLastPage = page.page === page.of
  const legMiles = dayStops.reduce((n, s) => n + s.distance_from_previous_miles, 0)
  const backMiles = day.loop_miles != null ? Math.max(0, day.loop_miles - legMiles) : null
  const links = dayRouteLinks(dayStops, { compact: true })
  const qrSize = links.length > 1 ? 92 : 112

  return (
    <article className="sheet" data-day={dayKey(rep, date)}>
      {page.page === 1 ? (
        <header className="sheet-head">
          <div className="sheet-who">
            <span className="sheet-eyebrow">Keel Farms · Route sheet</span>
            <span className={`sheet-name is-${repNameSize(rep)}`}>{rep}</span>
            <span className="sheet-date">{longDate(date)}</span>
            <Figures
              grid
              items={[
                ['Stops', day.stops],
                ['Leave', <Clock key="leave" label={day.start} />],
                ['Back about', <Clock key="back" label={day.back_at} />],
                [
                  'Round trip',
                  <>
                    {Math.round(day.loop_miles ?? day.miles)} <small>mi</small>
                  </>,
                ],
              ]}
            />
            <StraightLineNotice plan={plan} />
          </div>
          <RouteSketch
            loops={[{ stops: sketchStops(dayStops), path: day.route_geometry }]}
            width={links.length > 1 ? 214 : 250}
            height={200}
            numbered
            label={`Sketch of ${rep}'s route on ${longDate(date)}`}
          />
          <div className={`sheet-qrs${links.length > 1 ? ' sheet-qrs-many' : ''}`}>
            {links.map((link, i) => (
              <div className="sheet-qr" key={link.href}>
                <QrCode value={link.href} size={qrSize} />
                <span className="sheet-qr-cap">
                  {links.length === 1 ? (
                    <>
                      <b>Scan for directions</b>
                      <br />
                      Google Maps, from Keel Farms and back
                    </>
                  ) : (
                    <>
                      <b>Part {i + 1}:</b> {link.firstStop === link.lastStop ? `stop ${link.firstStop}` : `stops ${link.firstStop}–${link.lastStop}`}
                      {i === links.length - 1 ? ', then home' : ''}
                    </>
                  )}
                </span>
              </div>
            ))}
          </div>
        </header>
      ) : (
        <header className="sheet-head-cont">
          <span>
            <span className="sheet-name">{rep}</span> <span className="sheet-date">· {longDate(date)} · continued</span>
          </span>
          <span className="sheet-date">
            Stops {stops[0].day_stop_order}–{last.day_stop_order} of {day.stops}
          </span>
        </header>
      )}

      <table className="sheet-stops">
        <colgroup>
          <col className="sheet-col-num" />
          <col className="sheet-col-time" />
          <col />
          <col className="sheet-col-done" />
          <col className="sheet-col-notes" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">#</th>
            <th scope="col">Arrive</th>
            <th scope="col">Stop</th>
            <th scope="col" className="sheet-done">
              Done
            </th>
            <th scope="col">Notes / order</th>
          </tr>
        </thead>
        <tbody>
          {stops.map((stop) => {
            const tags = stopTags(stop)
            const notes = stopNotes(stop)
            const avg = sales ? avgSaleLabel(stop) : null
            return (
              <tr key={stop.stop_id} className={`sheet-stop${stop.visited_this_week ? ' is-visited' : ''}`}>
                <td>
                  <span className="sheet-num">{stop.day_stop_order}</span>
                </td>
                <td>
                  <div className="sheet-time">
                    <Clock label={stop.arrival_time} />
                  </div>
                  <div className="sheet-leg">
                    {stop.latitude === null ? 'no pin' : `+${stop.distance_from_previous_miles.toFixed(1)} mi`}
                  </div>
                  {avg && <div className="sheet-leg">{avg}</div>}
                </td>
                <td>
                  <div className="sheet-acct">{stop.account_name}</div>
                  <div className="sheet-addr">{addressLine(stop)}</div>
                  <div className="sheet-detail">
                    {tags.map((t) => (
                      <span key={t.label} className={`sheet-tag${t.solid ? ' is-solid' : ''}`}>
                        {t.label}
                      </span>
                    ))}
                    {notes.map((note, i) => (
                      <span key={note.text}>
                        {i > 0 && <span className="sheet-sep">·</span>}
                        {note.strong ? <strong>{note.text}</strong> : note.text}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="sheet-done">
                  <span className="sheet-box" aria-hidden="true" />
                </td>
                <td>
                  <div className="sheet-lines" />
                </td>
              </tr>
            )
          })}
          <tr className="sheet-end">
            {isLastPage ? (
              <>
                <td>
                  <span className="sheet-home" aria-hidden="true">
                    ★
                  </span>
                </td>
                <td>
                  <div className="sheet-time">
                    <Clock label={day.back_at} />
                  </div>
                </td>
                <td colSpan={3}>
                  <b>Back at Keel Farms</b>
                  {backMiles !== null && ` · ${backMiles.toFixed(1)} mi from stop ${last.day_stop_order}`}
                </td>
              </>
            ) : (
              <>
                <td />
                <td />
                <td colSpan={3}>
                  <b>Continued on page {page.page + 1} →</b> stops {last.day_stop_order + 1}–{day.stops}
                </td>
              </>
            )}
          </tr>
        </tbody>
      </table>

      <footer className="sheet-foot">
        <span>{footerLeft}</span>
        <span>
          <b>{rep}</b> · {dayName(date)} · Page {page.page} of {page.of}
        </span>
      </footer>
    </article>
  )
}

function WeekSheet({
  plan,
  rep,
  setup,
  sales,
  footerLeft,
}: {
  plan: WeekPlan
  rep: string
  setup: RepWeekSetup | undefined
  sales: boolean
  footerLeft: string
}) {
  const rows = weekRows(plan, rep, setup)
  const work = rows.filter((r) => r.kind === 'work')
  const stops = work.reduce((n, r) => n + r.day.stops, 0)
  const miles = work.reduce((n, r) => n + (r.day.loop_miles ?? r.day.miles), 0)
  const revenue = work.reduce((n, r) => n + r.day.est_revenue, 0)
  const hours = new Set(work.map((r) => `${r.day.start ? hourLabel(r.day.start) : '?'}–${r.day.end ? hourLabel(r.day.end) : '?'}`))
  const loops: SketchLoop[] = work.map((r) => {
    const weekday = new Date(`${r.date}T00:00:00`).getDay()
    return {
      stops: sketchStops(plan.routes[rep].filter((s) => s.day_date === r.date)),
      path: r.day.route_geometry,
      dash: WEEKDAY_DASH[weekday],
      tag: dayName(r.date).slice(0, 3),
    }
  })
  // One set of hours goes in the header; a column only when they vary.
  const sameHours = hours.size === 1
  const columns = 5 + (sales ? 1 : 0) + (sameHours ? 0 : 1)

  return (
    <article className="sheet">
      <header className="sheet-week-head">
        <span className="sheet-eyebrow">Keel Farms · Week overview</span>
        <span className="sheet-name">{rep}</span>
        <span className="sheet-date">{weekRange(plan.week_start, plan.week_end)}</span>
        <Figures
          items={[
            ['Work days', work.length],
            ['Stops', stops],
            [
              'Miles',
              <>
                {Math.round(miles)} <small>mi</small>
              </>,
            ],
            ['Hours', sameHours ? [...hours][0] : 'Varies by day'],
          ]}
        />
        <StraightLineNotice plan={plan} />
      </header>
      <table className="sheet-week">
        <thead>
          <tr>
            <th scope="col">Day</th>
            {!sameHours && <th scope="col">Hours</th>}
            <th scope="col" className="is-num">
              Stops
            </th>
            <th scope="col" className="is-num">
              Miles
            </th>
            <th scope="col" className="is-num">
              Back about
            </th>
            {sales && (
              <th scope="col" className="is-num">
                Est. sales
              </th>
            )}
            <th scope="col">Towns, in order</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) =>
            row.kind === 'work' ? (
              <tr key={row.date}>
                <td className="is-day">{dayName(row.date)}</td>
                {!sameHours && <td>{row.day.start && row.day.end ? `${hourLabel(row.day.start)}–${hourLabel(row.day.end)}` : '—'}</td>}
                <td className="is-num">{row.day.stops}</td>
                <td className="is-num">{Math.round(row.day.loop_miles ?? row.day.miles)} mi</td>
                <td className="is-num">{row.day.back_at ? hourLabel(row.day.back_at) : '—'}</td>
                {sales && <td className="is-num">${Math.round(row.day.est_revenue).toLocaleString('en-US')}</td>}
                <td className="sheet-towns">{row.towns.join(' → ')}</td>
              </tr>
            ) : (
              <tr key={row.date} className="is-off">
                <td className="is-day">{dayName(row.date)}</td>
                <td colSpan={columns - 1}>{row.kind === 'off' ? 'Day off' : row.kind === 'not_working' ? 'Not a work day' : 'No stops'}</td>
              </tr>
            ),
          )}
          <tr className="is-total">
            <td>Week</td>
            {!sameHours && <td />}
            <td className="is-num">{stops}</td>
            <td className="is-num">{Math.round(miles)} mi</td>
            <td />
            {sales && <td className="is-num">${Math.round(revenue).toLocaleString('en-US')}</td>}
            <td />
          </tr>
        </tbody>
      </table>
      {loops.length > 0 && (
        <div className="sheet-week-map">
          <span className="sheet-sub">The week on a map</span>
          <RouteSketch loops={loops} width={728} height={300} legend label={`Sketch of ${rep}'s week, one loop per day`} />
        </div>
      )}
      <div className="sheet-week-notes">
        <span className="sheet-sub">Notes for the week</span>
        <div className="sheet-lines" />
      </div>
      <footer className="sheet-foot">
        <span>{footerLeft}</span>
        <span>
          <b>{rep}</b> · Week of {dayName(plan.week_start).slice(4)} · Overview
        </span>
      </footer>
    </article>
  )
}
