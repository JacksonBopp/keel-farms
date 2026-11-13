import { useEffect, useState } from 'react'
import { fetchWeekSetup, setRepWorkDay } from '../api'
import type { RepWeekSetup as RepWeekRow, WeekSetup } from '../types'

const SOURCE_LABELS: Record<string, string> = {
  day_off: 'Day off',
  this_week: 'This week',
  standard: 'Standard',
  estimated: 'Estimated',
}

// 'Mon 16' for a YYYY-MM-DD day, read as a local date (not UTC).
function dayHeading(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' })
}

function DayCell({
  rep,
  day,
  disabled,
  onChange,
}: {
  rep: RepWeekRow
  day: RepWeekRow['days'][number]
  disabled: boolean
  onChange: (change: Parameters<typeof setRepWorkDay>[2]) => void
}) {
  const [start, setStart] = useState(day.start)
  const [end, setEnd] = useState(day.end)
  const label = `${rep.rep_name} ${dayHeading(day.day_date)}`

  // Hours are saved when the field is left, not on every keystroke.
  function saveHours() {
    if (start && end && (start !== day.start || end !== day.end)) onChange({ working: true, start, end })
  }

  return (
    <td className={day.working ? 'week-setup-working' : 'week-setup-off'}>
      <label className="week-setup-toggle">
        <input
          type="checkbox"
          checked={day.working}
          disabled={disabled}
          onChange={(e) => onChange({ working: e.target.checked })}
          aria-label={`${label}: working`}
        />
        {day.working ? 'Working' : 'Off'}
      </label>
      {day.working && (
        <div className="week-setup-hours">
          <input
            type="time"
            value={start}
            disabled={disabled}
            onChange={(e) => setStart(e.target.value)}
            onBlur={saveHours}
            aria-label={`${label}: start`}
          />
          <input
            type="time"
            value={end}
            disabled={disabled}
            onChange={(e) => setEnd(e.target.value)}
            onBlur={saveHours}
            aria-label={`${label}: end`}
          />
        </div>
      )}
      {day.source && <span className={`week-setup-source week-setup-source-${day.source}`}>{SOURCE_LABELS[day.source]}</span>}
      {(day.source === 'this_week' || day.source === 'day_off') && !disabled && (
        <button
          type="button"
          className="week-setup-reset"
          onClick={() => onChange(null)}
          aria-label={`${label}: back to the standard week`}
          title="Back to the standard week"
        >
          ↺
        </button>
      )}
    </td>
  )
}

/** Who works which day of the plan's week, their hours and stops a day
 * (S-3.5, S-3.10), set before generating the plan. Pre-filled from each
 * rep's standard week, or their check-ins when none is set. Every change
 * saves at once; `onChanged` reloads the suggestion. */
export function RepWeekSetup({
  weekStart,
  readOnly,
  onChanged,
}: {
  weekStart: string
  readOnly: boolean
  onChanged: () => void
}) {
  const [setup, setSetup] = useState<WeekSetup | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchWeekSetup(weekStart)
      .then((result) => {
        if (!cancelled) setSetup(result)
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message)
      })
    return () => {
      cancelled = true
    }
  }, [weekStart])

  async function change(repId: number, day: string, value: Parameters<typeof setRepWorkDay>[2]) {
    setBusy(true)
    setError(null)
    try {
      setSetup(await setRepWorkDay(repId, day, value))
      onChanged()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const shown = setup && setup.week_start === weekStart ? setup : null
  const capacity = shown ? shown.reps.reduce((sum, r) => sum + r.capacity, 0) : 0
  const estimated = shown ? shown.reps.some((r) => r.days_estimated || r.stops_estimated) : false

  return (
    <details className="week-setup">
      <summary>
        Who's working this week
        {shown && (
          <span className="week-setup-total">
            {' '}
            -- room for {capacity} stops{estimated && ', partly estimated from check-ins'}
          </span>
        )}
      </summary>
      {error && <div className="plan-notice plan-notice-error">{error}</div>}
      {!shown ? (
        !error && <p className="dashboard-hint">Loading...</p>
      ) : (
        <>
          <p className="dashboard-hint">
            Each rep's standard week (Reps tab), or their check-ins where none is set. Change a day for this week
            only; the suggested route follows at once, and a saved plan on Reset to suggested.
          </p>
          <div className="table-wrap" role="region" aria-label="Rep week setup table" tabIndex={0}>
            <table className="week-setup-table">
              <thead>
                <tr>
                  <th>Rep</th>
                  {shown.reps[0]?.days.map((d) => <th key={d.day_date}>{dayHeading(d.day_date)}</th>)}
                  <th>Room this week</th>
                </tr>
              </thead>
              <tbody>
                {shown.reps.map((rep) => (
                  <tr key={rep.rep_id}>
                    <th scope="row">{rep.rep_name}</th>
                    {rep.days.map((day) => (
                      <DayCell
                        key={`${day.day_date}-${day.working}-${day.start}-${day.end}`}
                        rep={rep}
                        day={day}
                        disabled={readOnly || busy}
                        onChange={(value) => change(rep.rep_id, day.day_date, value)}
                      />
                    ))}
                    <td>
                      {rep.capacity} stops ({rep.stops_per_day} a day)
                      {(rep.days_estimated || rep.stops_estimated) && (
                        <span className="plan-badge" title={rep.description}>
                          Estimated from check-ins
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </details>
  )
}
