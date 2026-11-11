import { useEffect, useState } from 'react'
import { createRep, fetchReps, setRepDayOff, updateRep } from '../api'
import type { RepInfo } from '../types'
import { Button } from './ui/Button'

const ROLE_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: 'Unknown' },
  { value: 'sales_upsell', label: 'Sales / Upsell' },
  { value: 'route_pedal', label: 'Route / Pedal' },
]

function RoleSelect({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      {ROLE_OPTIONS.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  )
}

// 'Tue Nov 17' for a YYYY-MM-DD day, read as a local date (not UTC).
function formatDayOff(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
}

// Days the rep can't work (S-3.10): new route plans give them no stops then.
function DaysOff({ rep, onChange }: { rep: RepInfo; onChange: () => void }) {
  const [day, setDay] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function change(iso: string, off: boolean) {
    setBusy(true)
    setError(null)
    try {
      await setRepDayOff(rep.id, iso, off)
      if (off) setDay('')
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rep-days-off">
      {(rep.days_off ?? []).map((iso) => (
        <span key={iso} className="rep-day-off">
          {formatDayOff(iso)}
          <button
            type="button"
            className="rep-day-off-remove"
            onClick={() => change(iso, false)}
            disabled={busy}
            aria-label={`${rep.name} is available ${formatDayOff(iso)}`}
          >
            ×
          </button>
        </span>
      ))}
      <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label={`Day off for ${rep.name}`} />
      <Button variant="secondary" className="btn-compact" onClick={() => change(day, true)} disabled={busy || !day}>
        Add day off
      </Button>
      {error && <div className="dashboard-hint data-source-error">{error}</div>}
    </div>
  )
}

function RepRow({ rep, onChange }: { rep: RepInfo; onChange: () => void }) {
  const [name, setName] = useState(rep.name)
  const [role, setRole] = useState(rep.role ?? '')
  const [hireDate, setHireDate] = useState(rep.hire_date ?? '')
  const [agentCode, setAgentCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Only what was edited is sent. Saving also tells the app a manager has
  // reviewed this rep (it clears "needs a name").
  const changes = {
    ...(name.trim() !== rep.name ? { name: name.trim() } : {}),
    ...(role !== (rep.role ?? '') ? { role: role || null } : {}),
    ...(hireDate !== (rep.hire_date ?? '') ? { hire_date: hireDate || null } : {}),
    ...(agentCode.trim() ? { agent_code: agentCode.trim() } : {}),
  }
  const dirty = Object.keys(changes).length > 0

  async function save(body: Parameters<typeof updateRep>[1]) {
    setBusy(true)
    setError(null)
    try {
      await updateRep(rep.id, body)
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <tr className={rep.is_active ? undefined : 'account-row-inactive'}>
      <td>
        <div className="rep-name-cell">
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} aria-label={`Name of ${rep.name}`} />
          {rep.needs_review && <span className="badge badge-review">Needs a name</span>}
        </div>
      </td>
      <td>
        <RoleSelect value={role} onChange={setRole} label={`Role of ${rep.name}`} />
      </td>
      <td>
        {rep.agent_code ? (
          <span className="rep-code">{rep.agent_code}</span>
        ) : (
          <input
            className="rep-code-input"
            type="text"
            placeholder="e.g. 0005"
            value={agentCode}
            onChange={(e) => setAgentCode(e.target.value)}
            aria-label={`Agent code for ${rep.name}`}
          />
        )}
      </td>
      <td>
        <input type="date" value={hireDate} onChange={(e) => setHireDate(e.target.value)} aria-label={`Hire date of ${rep.name}`} />
      </td>
      <td>
        <DaysOff rep={rep} onChange={onChange} />
      </td>
      <td>
        <span className={`badge ${rep.is_active ? 'badge-increase_frequency' : 'badge-review'}`}>
          {rep.is_active ? 'Active' : 'Left'}
        </span>
        {!rep.is_active && (rep.active_accounts ?? 0) > 0 && (
          <div className="dashboard-hint rep-needs-reassign">
            {rep.active_accounts} {rep.active_accounts === 1 ? 'account needs' : 'accounts need'} a new rep -- assign
            them on Manage Accounts.
          </div>
        )}
      </td>
      <td className="account-actions-cell">
        <div className="account-actions">
          <Button
            variant="primary"
            className="btn-compact"
            onClick={() => save(changes)}
            disabled={busy || !dirty || !name.trim()}
          >
            Save
          </Button>
          <Button
            variant="secondary"
            className={`btn-compact${rep.is_active ? ' account-deactivate' : ''}`}
            onClick={() => save({ is_active: !rep.is_active })}
            disabled={busy}
          >
            {rep.is_active ? 'Mark as left' : 'Mark as active'}
          </Button>
        </div>
        {error && <div className="dashboard-hint data-source-error">{error}</div>}
      </td>
    </tr>
  )
}

export function RepsView() {
  const [reps, setReps] = useState<RepInfo[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [newName, setNewName] = useState('')
  const [newRole, setNewRole] = useState('')
  const [newCode, setNewCode] = useState('')
  const [newHireDate, setNewHireDate] = useState('')
  const [adding, setAdding] = useState(false)

  function load() {
    fetchReps()
      .then((result) => {
        setReps(result)
        setError(null)
      })
      .catch((err: Error) => setError(err.message))
  }

  useEffect(() => {
    load()
  }, [])

  async function handleAdd() {
    if (!newName.trim()) return
    setAdding(true)
    setError(null)
    try {
      await createRep({
        name: newName.trim(),
        role: newRole || null,
        agent_code: newCode.trim() || null,
        hire_date: newHireDate || null,
      })
      setNewName('')
      setNewRole('')
      setNewCode('')
      setNewHireDate('')
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setAdding(false)
    }
  }

  if (error && !reps) {
    return (
      <div className="dashboard-empty">
        <p>Could not load reps: {error}</p>
      </div>
    )
  }

  if (!reps) {
    return <div className="dashboard-empty">Loading reps...</div>
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint">
        Reps are matched to Mobisoft surveys by agent code. A new code in an import is added as "Agent NNNN" for you to
        name here -- its visits are already counted. You can add a new hire before their first survey, but you don't
        have to. An agent code can be set once and not changed. A rep marked as left keeps their visit history; their
        accounts move to the rep the sponsor's route sheet names on the next import.
      </p>

      <div className="filters data-source-add-form">
        <input type="text" placeholder="Rep name" value={newName} onChange={(e) => setNewName(e.target.value)} />
        <RoleSelect value={newRole} onChange={setNewRole} label="Role of the new rep" />
        <input
          type="text"
          placeholder="Agent code (optional)"
          value={newCode}
          onChange={(e) => setNewCode(e.target.value)}
          aria-label="Agent code of the new rep"
        />
        <input type="date" value={newHireDate} onChange={(e) => setNewHireDate(e.target.value)} aria-label="Hire date of the new rep" />
        <Button variant="primary" className="export-button" onClick={handleAdd} disabled={adding || !newName.trim()}>
          Add rep
        </Button>
      </div>

      {error && <div className="dashboard-hint data-source-error">{error}</div>}

      {reps.length === 0 ? (
        <p className="dashboard-hint">No reps yet.</p>
      ) : (
        <div className="table-wrap">
          <table className="accounts-management-table reps-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Role</th>
                <th>Agent code</th>
                <th>Hire date</th>
                <th>Days off</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {reps.map((rep) => (
                // Keyed on the values too, so a reload resets the row's fields.
                <RepRow key={`${rep.id}-${rep.name}-${rep.role}-${rep.hire_date}-${rep.agent_code}`} rep={rep} onChange={load} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
