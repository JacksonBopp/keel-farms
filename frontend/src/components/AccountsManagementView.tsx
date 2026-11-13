import { Fragment, useEffect, useState } from 'react'
import {
  createAccount,
  fetchAccountRecords,
  fetchGradeHistory,
  fetchReps,
  setAccountStatus,
  updateAccountOverride,
  updateAccountRep,
  updateAccountReceiving,
  fetchAccountsNeedingRep,
  fetchAccountsNeedingLocation,
  reassignAccounts,
} from '../api'
import type {
  AccountGrade,
  AccountNeedingLocation,
  AccountNeedingRep,
  AccountRecord,
  AccountType,
  GradeHistoryEntry,
  RepInfo,
  SavedLocation,
} from '../types'
import { LocationEditor } from './LocationEditor'
import { Button } from './ui/Button'
import { GradeFlagBadge } from './ui/GradeFlagBadge'

const TYPE_LABELS: Record<AccountType, string> = {
  liquor_store: 'Liquor Store',
  restaurant: 'Restaurant',
  grocery: 'Grocery',
  bar: 'Bar',
  other: 'Other',
}

const GRADE_OPTIONS: (AccountGrade | '')[] = ['', 'A', 'B', 'C', 'D']

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

// A date with no time ("2026-07-23") -- read as that calendar day, not as
// midnight UTC, which would show the day before in Florida.
function formatDay(day: string): string {
  const [year, month, date] = day.split('-').map(Number)
  return new Date(year, month - 1, date).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

const CAUSE_LABELS: Record<GradeHistoryEntry['cause'], string> = {
  first: 'First grade',
  import: 'Import',
  manager: 'Manager',
}

const COLUMN_COUNT = 11

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

// '09:00' -> '9:00 am'
function clock(hhmm: string): string {
  const [h, m] = hhmm.split(':').map(Number)
  return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${h < 12 ? 'am' : 'pm'}`
}

// One line for the table: 'Closed Mon, Fri · 9:00 am - 2:00 pm', or 'Any time'.
function receivingSummary(account: AccountRecord): string {
  const parts = []
  if (account.blocked_weekdays?.length) parts.push(`Closed ${account.blocked_weekdays.map((d) => WEEKDAYS[d]).join(', ')}`)
  if (account.receiving_start || account.receiving_end) {
    parts.push(
      `${account.receiving_start ? clock(account.receiving_start) : 'open'} - ${account.receiving_end ? clock(account.receiving_end) : 'close'}`,
    )
  }
  return parts.length ? parts.join(' · ') : 'Any time'
}

// S-3.11: the days and hours the store takes visits. New route plans keep
// every stop inside them.
function ReceivingForm({ account, onSaved }: { account: AccountRecord; onSaved: () => void }) {
  const [blocked, setBlocked] = useState<number[]>(account.blocked_weekdays ?? [])
  const [start, setStart] = useState(account.receiving_start ?? '')
  const [end, setEnd] = useState(account.receiving_end ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function save() {
    setBusy(true)
    setError(null)
    try {
      await updateAccountReceiving(account.id, {
        blocked_weekdays: blocked,
        receiving_start: start || null,
        receiving_end: end || null,
      })
      onSaved()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <fieldset className="receiving-form">
      <legend>Delivery hours for {account.name}</legend>
      <div className="receiving-days" role="group" aria-label="Days the store does not take visits">
        {WEEKDAYS.map((name, day) => (
          <label key={name}>
            <input
              type="checkbox"
              checked={blocked.includes(day)}
              onChange={(e) => setBlocked(e.target.checked ? [...blocked, day] : blocked.filter((d) => d !== day))}
            />{' '}
            Closed {name}
          </label>
        ))}
      </div>
      <label>
        Receives from <input type="time" value={start} onChange={(e) => setStart(e.target.value)} />
      </label>{' '}
      <label>
        until <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} />
      </label>{' '}
      <Button variant="primary" className="btn-compact" onClick={save} disabled={busy}>
        Save hours
      </Button>
      {error && <div className="dashboard-hint data-source-error">{error}</div>}
    </fieldset>
  )
}

// Every recorded grade change for one account, newest first.
function GradeHistory({ accountId }: { accountId: number }) {
  const [entries, setEntries] = useState<GradeHistoryEntry[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    fetchGradeHistory(accountId)
      .then(setEntries)
      .catch((err: Error) => setError(err.message))
  }, [accountId])

  if (error) return <div className="dashboard-hint data-source-error">{error}</div>
  if (!entries) return <div className="dashboard-hint">Loading grade history...</div>
  if (entries.length === 0) return <div className="dashboard-hint">No grades recorded yet -- the next import records one.</div>
  return (
    <table className="accounts-management-table" aria-label="Grade history">
      <thead>
        <tr>
          <th>Date</th>
          <th>Grade</th>
          <th>Monthly sales</th>
          <th>By</th>
          <th>Why</th>
        </tr>
      </thead>
      <tbody>
        {entries.map((entry) => (
          <tr key={entry.id}>
            <td>{formatDay(entry.recorded_on)}</td>
            <td>
              {entry.previous_grade && entry.previous_grade !== entry.grade ? `${entry.previous_grade} → ${entry.grade}` : entry.grade}{' '}
              <GradeFlagBadge flag={entry.flag} />
            </td>
            <td>${entry.monthly_sales.toFixed(0)}</td>
            <td>{CAUSE_LABELS[entry.cause]}</td>
            <td className="reason-detail">{entry.reason}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// Who owns the account (S-3.3): any active rep. A rep who has left is still
// shown while they own it, but can't be picked.
function RepSelect({
  account,
  reps,
  disabled,
  onPick,
}: {
  account: AccountRecord
  reps: RepInfo[]
  disabled: boolean
  onPick: (repId: number) => void
}) {
  const active = reps.filter((r) => r.is_active)
  const current = reps.find((r) => r.id === account.rep_id)
  return (
    <select
      className="grade-select"
      value={account.rep_id}
      onChange={(e) => onPick(Number(e.target.value))}
      disabled={disabled || active.length === 0}
      aria-label={`Rep for ${account.name}`}
    >
      {(!current || !current.is_active) && (
        <option value={account.rep_id} disabled>
          {account.rep_name}
          {current ? ' (left)' : ''}
        </option>
      )}
      {active.map((r) => (
        <option key={r.id} value={r.id}>
          {r.name}
        </option>
      ))}
    </select>
  )
}

function savedLocationNote(saved: SavedLocation): string {
  return saved.outside_service_area
    ? `Saved ${saved.name}: ${saved.miles_from_keel_farms} mi from Keel Farms, outside the service area -- it won't be routed.`
    : `Saved ${saved.name}: ${saved.miles_from_keel_farms} mi from Keel Farms. Reset a week's plan to route it.`
}

// Active accounts with no map pin (S-1.8): kept off routes until a manager
// types the address or drops the pin.
function AccountsNeedingLocation({
  entries,
  onSaved,
}: {
  entries: AccountNeedingLocation[]
  onSaved: (saved: SavedLocation) => void
}) {
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState<number | null>(null)
  return (
    <section className="plan-unscheduled accounts-needing-rep" aria-labelledby="accounts-needing-location-heading">
      <h3 id="accounts-needing-location-heading">
        Needs a location ({entries.length})
      </h3>
      <p className="dashboard-hint">
        No location: these accounts have no map pin, so they can't be routed. Type the address and find it on the map, or
        drop the pin by hand.
      </p>
      <Button variant="secondary" className="btn-compact" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? 'Hide' : 'Show accounts'}
      </Button>
      {open && (
        <ul className="accounts-needing-rep-list">
          {entries.map((e) => (
            <li key={e.account_id}>
              <span>
                <strong>{e.account_name}</strong> ({e.city}, {e.rep_name}){' '}
                <span className="plan-unscheduled-detail">{e.reason}</span>
              </span>
              {editing === e.account_id ? (
                <LocationEditor
                  account={{
                    id: e.account_id,
                    name: e.account_name,
                    street_address: e.street_address,
                    city: e.city,
                    zip_code: e.zip_code,
                  }}
                  onSaved={(saved) => {
                    setEditing(null)
                    onSaved(saved)
                  }}
                  onCancel={() => setEditing(null)}
                />
              ) : (
                <Button
                  variant="ghost"
                  className="btn-compact"
                  onClick={() => setEditing(e.account_id)}
                  aria-label={`Set location of ${e.account_name}`}
                >
                  Set location
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// Active accounts whose rep has left, each with a suggested new owner
// pre-selected; the manager assigns them one by one or all at once.
function AccountsNeedingRep({
  entries,
  reps,
  onAssigned,
}: {
  entries: AccountNeedingRep[]
  reps: RepInfo[]
  onAssigned: () => void
}) {
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<Record<number, number | ''>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const active = reps.filter((r) => r.is_active)
  const choice = (e: AccountNeedingRep): number | '' => picked[e.account_id] ?? e.suggested_rep_id ?? ''
  const ready = entries.filter((e) => choice(e) !== '')

  async function assign(assignments: { account_id: number; rep_id: number }[]) {
    setBusy(true)
    setError(null)
    try {
      await reassignAccounts(assignments)
      onAssigned()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="plan-unscheduled accounts-needing-rep" aria-labelledby="accounts-needing-rep-heading">
      <h3 id="accounts-needing-rep-heading">
        {entries.length} active {entries.length === 1 ? 'account belongs' : 'accounts belong'} to a rep who has left
      </h3>
      <p className="dashboard-hint">
        They aren't routed until they have an active rep. Each has a suggested owner: the rep who visited it most, else
        the one with most accounts in its city, else the one with the nearest account.
      </p>
      <Button variant="secondary" className="btn-compact" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? 'Hide' : 'Assign reps'}
      </Button>
      {open && (
        <>
          <ul className="accounts-needing-rep-list">
            {entries.map((e) => (
              <li key={e.account_id}>
                <span>
                  <strong>{e.account_name}</strong> ({e.city}, was {e.rep_name}){' '}
                  <span className="plan-unscheduled-detail">{e.suggestion_reason ?? 'No suggestion -- pick a rep.'}</span>
                </span>
                <select
                  className="grade-select"
                  value={choice(e)}
                  onChange={(ev) => setPicked({ ...picked, [e.account_id]: ev.target.value ? Number(ev.target.value) : '' })}
                  disabled={busy}
                  aria-label={`New rep for ${e.account_name}`}
                >
                  <option value="">Pick a rep...</option>
                  {active.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
                <Button
                  variant="ghost"
                  className="btn-compact"
                  onClick={() => assign([{ account_id: e.account_id, rep_id: choice(e) as number }])}
                  disabled={busy || choice(e) === ''}
                  aria-label={`Assign ${e.account_name}`}
                >
                  Assign
                </Button>
              </li>
            ))}
          </ul>
          <Button
            variant="primary"
            className="btn-compact"
            onClick={() => assign(ready.map((e) => ({ account_id: e.account_id, rep_id: choice(e) as number })))}
            disabled={busy || ready.length === 0}
          >
            Assign all selected ({ready.length})
          </Button>
          {error && <div className="dashboard-hint data-source-error">{error}</div>}
        </>
      )}
    </section>
  )
}

function AccountRow({
  account,
  reps,
  onChange,
  onLocationSaved,
}: {
  account: AccountRecord
  reps: RepInfo[]
  onChange: () => void
  onLocationSaved: (saved: SavedLocation) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [showReceiving, setShowReceiving] = useState(false)
  const [showLocation, setShowLocation] = useState(false)
  // Each button's accessible name starts with its visible text, so a voice
  // user can say what they see ("click Edit hours") -- WCAG 2.5.3, S-N5.1.
  const historyLabel = showHistory ? 'Hide history' : 'History'
  const hoursLabel = showReceiving ? 'Close hours' : 'Edit hours'
  const locationLabel = showLocation ? 'Close location' : account.latitude == null ? 'Set location' : 'Edit location'

  async function handleToggleActive() {
    setBusy(true)
    setError(null)
    try {
      await setAccountStatus(account.id, !account.is_active)
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function handleRepChange(repId: number) {
    setBusy(true)
    setError(null)
    try {
      await updateAccountRep(account.id, repId)
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function handleGradeOverride(value: string) {
    setBusy(true)
    setError(null)
    try {
      await updateAccountOverride(account.id, {
        override_interval_days: account.override_interval_days,
        override_weekday: account.override_weekday,
        override_grade: value || null,
      })
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Fragment>
      <tr className={account.is_active ? undefined : 'account-row-inactive'}>
        <td>{account.name}</td>
        <td>{TYPE_LABELS[account.account_type]}</td>
        <td>{account.city}</td>
        <td>
          <RepSelect account={account} reps={reps} disabled={busy} onPick={handleRepChange} />
        </td>
        <td>
          <span className={`badge ${account.is_active ? 'badge-increase_frequency' : 'badge-review'}`}>
            {account.is_active ? 'Active' : 'Inactive'}
          </span>
        </td>
        <td>
          <select
            className="grade-select"
            value={account.override_grade ?? ''}
            onChange={(e) => handleGradeOverride(e.target.value)}
            disabled={busy}
            aria-label={`Pinned grade for ${account.name}`}
          >
            {GRADE_OPTIONS.map((g) => (
              <option key={g} value={g}>
                {g === '' ? `Auto (${account.grade ?? '--'})` : g}
              </option>
            ))}
          </select>{' '}
          <GradeFlagBadge flag={account.grade_flag} title={account.grade_reason ?? undefined} />
        </td>
        <td>
          {account.sheet_grade && account.sheet_grade_date
            ? `${account.sheet_grade} · ${formatDay(account.sheet_grade_date)}`
            : '--'}
        </td>
        <td className="receiving-summary">{receivingSummary(account)}</td>
        <td>{formatDate(account.created_at)}</td>
        <td>{formatDate(account.updated_at)}</td>
        <td className="account-actions-cell">
          <div className="account-actions">
            <Button
              variant="secondary"
              className={`btn-compact${account.is_active ? ' account-deactivate' : ''}`}
              onClick={handleToggleActive}
              disabled={busy}
            >
              {account.is_active ? 'Deactivate' : 'Reactivate'}
            </Button>
            <Button
              variant="secondary"
              className="btn-compact"
              onClick={() => setShowHistory(!showHistory)}
              aria-expanded={showHistory}
              aria-label={`${historyLabel} for ${account.name}`}
            >
              {historyLabel}
            </Button>
            <Button
              variant="secondary"
              className="btn-compact"
              onClick={() => setShowReceiving(!showReceiving)}
              aria-expanded={showReceiving}
              aria-label={`${hoursLabel} for ${account.name}`}
            >
              {hoursLabel}
            </Button>
            <Button
              variant="secondary"
              className="btn-compact"
              onClick={() => setShowLocation(!showLocation)}
              aria-expanded={showLocation}
              aria-label={`${locationLabel} for ${account.name}`}
            >
              {locationLabel}
            </Button>
          </div>
          {error && <div className="dashboard-hint data-source-error">{error}</div>}
        </td>
      </tr>
      {showReceiving && (
        <tr>
          <td colSpan={COLUMN_COUNT}>
            <ReceivingForm
              account={account}
              onSaved={() => {
                setShowReceiving(false)
                onChange()
              }}
            />
          </td>
        </tr>
      )}
      {showLocation && (
        <tr>
          <td colSpan={COLUMN_COUNT}>
            <LocationEditor
              account={account}
              onSaved={(saved) => {
                setShowLocation(false)
                onLocationSaved(saved)
              }}
              onCancel={() => setShowLocation(false)}
            />
          </td>
        </tr>
      )}
      {showHistory && (
        <tr>
          <td colSpan={COLUMN_COUNT}>
            {/* Keyed on updated_at, so a pin change reloads it. */}
            <GradeHistory key={account.updated_at} accountId={account.id} />
          </td>
        </tr>
      )}
    </Fragment>
  )
}

export function AccountsManagementView() {
  const [accounts, setAccounts] = useState<AccountRecord[] | null>(null)
  const [reps, setReps] = useState<RepInfo[]>([])
  const [needingRep, setNeedingRep] = useState<AccountNeedingRep[]>([])
  const [needingLocation, setNeedingLocation] = useState<AccountNeedingLocation[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [newName, setNewName] = useState('')
  const [newType, setNewType] = useState<AccountType>('liquor_store')
  const [newCity, setNewCity] = useState('')
  const [newRepId, setNewRepId] = useState<number | ''>('')
  const [adding, setAdding] = useState(false)

  function load() {
    fetchAccountRecords()
      .then((result) => {
        setAccounts(result)
        setError(null)
      })
      .catch((err: Error) => setError(err.message))
    fetchAccountsNeedingRep()
      .then(setNeedingRep)
      // Extra information; the table works without it.
      .catch(() => setNeedingRep([]))
    fetchAccountsNeedingLocation()
      .then(setNeedingLocation)
      .catch(() => setNeedingLocation([]))
  }

  function locationSaved(saved: SavedLocation) {
    setNotice(savedLocationNote(saved))
    load()
  }

  useEffect(() => {
    load()
    fetchReps().then(setReps).catch(() => undefined)
  }, [])

  async function handleAdd() {
    if (!newName.trim() || !newCity.trim() || newRepId === '') return
    setAdding(true)
    try {
      await createAccount({ name: newName.trim(), account_type: newType, city: newCity.trim(), rep_id: newRepId })
      setNewName('')
      setNewCity('')
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setAdding(false)
    }
  }

  if (error && !accounts) {
    return (
      <div className="dashboard-empty">
        <p>Could not load accounts: {error}</p>
      </div>
    )
  }

  if (!accounts) {
    return <div className="dashboard-empty">Loading accounts...</div>
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint">
        Manually add an account, or deactivate one without losing its visit history -- an inactive
        account drops out of routing and the Accounts/Dashboard view until reactivated. Pin a grade
        here to override the computed one. "Sponsor sheet" is the grade from the sponsor's route
        sheet on the date it was imported -- shown for comparison; grades come from visits. A grade
        just under its cutoff is "Watching": kept for now, and dropped if it's still under after the next
        visit or 30 days without one. "History" lists every grade change.
      </p>

      <div className="filters data-source-add-form">
        <input type="text" placeholder="Account name" value={newName} onChange={(e) => setNewName(e.target.value)} />
        <select value={newType} onChange={(e) => setNewType(e.target.value as AccountType)} aria-label="New account type">
          {Object.entries(TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <input type="text" placeholder="City" value={newCity} onChange={(e) => setNewCity(e.target.value)} />
        <select value={newRepId} onChange={(e) => setNewRepId(e.target.value ? Number(e.target.value) : '')} aria-label="Rep for the new account">
          <option value="">Assign to rep...</option>
          {reps
            .filter((rep) => rep.is_active)
            .map((rep) => (
              <option key={rep.id} value={rep.id}>
                {rep.name}
              </option>
            ))}
        </select>
        <Button
          variant="primary"
          className="export-button"
          onClick={handleAdd}
          disabled={adding || !newName.trim() || !newCity.trim() || newRepId === ''}
        >
          Add account
        </Button>
      </div>

      {error && <div className="dashboard-hint data-source-error">{error}</div>}

      {notice && (
        <div className="plan-notice plan-notice-info" role="status">
          {notice}
        </div>
      )}
      {needingLocation.length > 0 && <AccountsNeedingLocation entries={needingLocation} onSaved={locationSaved} />}
      {needingRep.length > 0 && <AccountsNeedingRep entries={needingRep} reps={reps} onAssigned={load} />}

      {accounts.length === 0 ? (
        <p className="dashboard-hint">No accounts yet.</p>
      ) : (
        <table className="accounts-management-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>City</th>
              <th>Rep</th>
              <th>Status</th>
              <th>Grade</th>
              <th title="The sponsor's route-sheet grade and when it was imported -- history only">Sponsor sheet</th>
              <th title="When the store takes visits; new route plans keep to it">Delivery hours</th>
              <th>Created</th>
              <th>Updated</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((account) => (
              <AccountRow
                key={account.id}
                account={account}
                reps={reps}
                onChange={load}
                onLocationSaved={locationSaved}
              />
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
