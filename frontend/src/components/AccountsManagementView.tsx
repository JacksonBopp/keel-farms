import { useEffect, useState } from 'react'
import { createAccount, fetchAccountRecords, fetchReps, setAccountStatus, updateAccountOverride } from '../api'
import type { AccountGrade, AccountRecord, AccountType, RepInfo } from '../types'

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

function AccountRow({ account, onChange }: { account: AccountRecord; onChange: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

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
        </select>
      </td>
      <td>
        {account.sheet_grade && account.sheet_grade_date
          ? `${account.sheet_grade} · ${formatDay(account.sheet_grade_date)}`
          : '--'}
      </td>
      <td>{formatDate(account.created_at)}</td>
      <td>{formatDate(account.updated_at)}</td>
      <td>
        <button className="sort-direction-toggle" onClick={handleToggleActive} disabled={busy}>
          {account.is_active ? 'Deactivate' : 'Reactivate'}
        </button>
        {error && <div className="dashboard-hint data-source-error">{error}</div>}
      </td>
    </tr>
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
        sheet on the date it was imported -- shown for comparison; grades come from visits.
      </p>

      <div className="filters data-source-add-form">
        <input type="text" placeholder="Account name" value={newName} onChange={(e) => setNewName(e.target.value)} />
        <select value={newType} onChange={(e) => setNewType(e.target.value as AccountType)}>
          {Object.entries(TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <input type="text" placeholder="City" value={newCity} onChange={(e) => setNewCity(e.target.value)} />
        <select value={newRepId} onChange={(e) => setNewRepId(e.target.value ? Number(e.target.value) : '')}>
          <option value="">Assign to rep...</option>
          {reps.map((rep) => (
            <option key={rep.id} value={rep.id}>
              {rep.name}
            </option>
          ))}
        </select>
        <button
          className="export-button"
          onClick={handleAdd}
          disabled={adding || !newName.trim() || !newCity.trim() || newRepId === ''}
        >
          Add account
        </button>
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
