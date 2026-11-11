import { Fragment, useEffect, useState } from 'react'
import {
  createAccount,
  fetchAccountRecords,
  fetchGradeHistory,
  fetchReps,
  setAccountStatus,
  updateAccountOverride,
  updateAccountReceiving,
} from '../api'
import type { AccountGrade, AccountRecord, AccountType, GradeHistoryEntry, RepInfo } from '../types'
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

function AccountRow({ account, onChange }: { account: AccountRecord; onChange: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [showReceiving, setShowReceiving] = useState(false)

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
        <td>{account.rep_name}</td>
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
              aria-label={`Grade history of ${account.name}`}
            >
              {showHistory ? 'Hide history' : 'History'}
            </Button>
            <Button
              variant="secondary"
              className="btn-compact"
              onClick={() => setShowReceiving(!showReceiving)}
              aria-expanded={showReceiving}
              aria-label={`Delivery hours of ${account.name}`}
            >
              {showReceiving ? 'Close hours' : 'Edit hours'}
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
          {reps.map((rep) => (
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
              <AccountRow key={account.id} account={account} onChange={load} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
