import { useEffect, useRef, useState } from 'react'
import {
  acceptSurveyChange,
  applyMobisoftImport,
  applyQuickbooksImport,
  fetchImportGradeChanges,
  fetchImportProblems,
  fetchImports,
  fetchReps,
  fetchSurveysForReview,
  previewMobisoftImport,
  previewQuickbooksImport,
  rejectSurveyChange,
  updateRep,
} from '../api'
import type {
  ImportBatchRecord,
  ImportGradeChanges,
  ImportPreview,
  ImportProblem,
  ImportProblemDetail,
  ImportReviewItem,
  QuickbooksPreview,
  RepInfo,
  SurveyReviewItem,
} from '../types'
import { downloadCsv } from '../csv'
import { Button } from './ui/Button'
import { GradeFlagBadge } from './ui/GradeFlagBadge'

const ROLE_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: 'Unknown' },
  { value: 'sales_upsell', label: 'Sales / Upsell' },
  { value: 'route_pedal', label: 'Route / Pedal' },
]

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' })
}

// The export is usually .xlsx (not text), so it's sent base64-encoded.
function readAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
    reader.onerror = () => reject(new Error('Could not read that file.'))
    reader.readAsDataURL(file)
  })
}

function ProblemList({ problems }: { problems: ImportProblem[] }) {
  const errors = problems.filter((p) => p.severity === 'error').length
  if (problems.length === 0) return <p className="dashboard-hint">Every row was read without a problem.</p>
  return (
    <details className="data-source-warning-details">
      <summary>
        {errors} row(s) left out, {problems.length - errors} imported with a note
      </summary>
      <ul>
        {problems.map((p) => (
          <li key={`${p.line}-${p.severity}-${p.message}`}>
            Line {p.line} ({p.severity === 'error' ? 'left out' : 'note'}): {p.message}
          </li>
        ))}
      </ul>
    </details>
  )
}

// An import's grade changes, drops first (the backend's order).
function GradeChangeList({ changes, label }: { changes: ImportGradeChanges; label: string }) {
  const { grade_changes: rows, graded_first_time: firstTime } = changes
  const drops = rows.filter((c) => c.flag === 'dropped' || c.flag === 'falling_fast').length
  const watching = rows.filter((c) => c.flag === 'watching').length
  const firstNote = firstTime > 0 ? `; ${firstTime} account(s) graded for the first time` : ''
  if (rows.length === 0) return <p className="dashboard-hint">{`${label}: none${firstNote}.`}</p>
  return (
    <details className="data-source-warning-details" open={drops > 0}>
      <summary>
        {`${label}: ${rows.length} (${drops} dropped a grade, ${watching} now watched)${firstNote}`}
      </summary>
      <ul>
        {rows.map((c) => (
          <li key={c.id}>
            {c.account_name}: {c.previous_grade && c.previous_grade !== c.grade ? `${c.previous_grade} → ${c.grade}` : c.grade}{' '}
            <GradeFlagBadge flag={c.flag} /> <span className="reason-detail">{c.reason}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

const REVIEW_COLUMNS: { key: keyof ImportReviewItem; header: string }[] = [
  { key: 'account_name', header: 'Account' },
  { key: 'reason', header: 'Reason' },
  { key: 'detail', header: 'What to check' },
]

// S-1.7 / S-1.8: accounts to check by hand after an import. None of the
// uncertain matches was merged; accounts with no location aren't routed.
function ReviewList({ items }: { items: ImportReviewItem[] }) {
  return (
    <details className="dashboard-hint" aria-label="Review list">
      <summary>
        {items.length} account{items.length === 1 ? '' : 's'} to review -- none of the uncertain matches was merged
      </summary>
      <Button variant="secondary" className="btn-compact" onClick={() => downloadCsv('review-list.csv', items, REVIEW_COLUMNS)}>
        Download review list (CSV)
      </Button>
      <table className="accounts-management-table">
        <thead>
          <tr>
            {REVIEW_COLUMNS.map((c) => (
              <th key={c.key}>{c.header}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={`${item.account_name}-${item.reason}`}>
              <td>{item.account_name}</td>
              <td>{item.reason}</td>
              <td>{item.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

function UploadPanel({ onImported }: { onImported: () => void }) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [pending, setPending] = useState<{ filename: string; contentBase64: string; preview: ImportPreview } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [appliedChanges, setAppliedChanges] = useState<ImportGradeChanges | null>(null)
  const [reviewItems, setReviewItems] = useState<ImportReviewItem[]>([])

  async function handleFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    setBusy(true)
    setError(null)
    setMessage(null)
    setAppliedChanges(null)
    setReviewItems([])
    setPending(null)
    try {
      const contentBase64 = await readAsBase64(file)
      const preview = await previewMobisoftImport(file.name, contentBase64)
      setPending({ filename: file.name, contentBase64, preview })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  async function handleApply() {
    if (!pending) return
    setBusy(true)
    setError(null)
    try {
      const result = await applyMobisoftImport(pending.filename, pending.contentBase64)
      setPending(null)
      setMessage(
        `Imported ${result.filename}: ${result.surveys_new} new survey(s), ${result.visits_added} visit(s) added, ` +
          `${result.visits_updated} updated, ${result.calls_added} call(s) added.`,
      )
      setAppliedChanges(result)
      setReviewItems(result.review_items ?? [])
      onImported()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const preview = pending?.preview
  return (
    <section className="route-card data-source-card">
      <div className="route-stop-header">
        <span className="route-stop-name">Upload a Mobisoft export</span>
      </div>
      <p className="dashboard-hint">
        Choose the Sales Surveys export (.xlsx or .csv). Each export is the full history: you'll see what it would
        change before anything is saved.
      </p>
      <div className="data-source-actions">
        <input
          ref={fileInputRef}
          type="file"
          accept=".xlsx,.csv"
          onChange={handleFileChosen}
          disabled={busy}
          id="mobisoft-upload"
          className="data-source-file-input"
        />
        <label htmlFor="mobisoft-upload" className="btn btn-primary" aria-disabled={busy}>
          {busy && !pending ? 'Checking file...' : 'Choose file'}
        </label>
      </div>
      {error && <div className="dashboard-hint data-source-error">{error}</div>}
      {message && <div className="dashboard-hint">{message}</div>}
      {appliedChanges && <GradeChangeList changes={appliedChanges} label="Grade changes from this import" />}
      {reviewItems.length > 0 && <ReviewList items={reviewItems} />}

      {preview && (
        <div className="dashboard-hint" aria-label="Import preview">
          <strong>{preview.filename} would:</strong>
          <ul>
            <li>
              add {preview.surveys_new} new survey(s) -- {preview.visits_added} visit(s), {preview.calls_added} call(s)
              {preview.visits_updated > 0 && `, and update ${preview.visits_updated} visit(s) with a new survey on the same day`}
            </li>
            <li>leave {preview.surveys_unchanged} survey(s) as they are</li>
            <li>hold {preview.surveys_changed} changed survey(s) for review (not applied)</li>
            <li>flag {preview.surveys_missing} survey(s) no longer in the export (not deleted)</li>
            <li>add {preview.new_accounts} new account(s)</li>
            {preview.new_agent_codes.length > 0 && (
              <li>add a rep to name for new agent code(s) {preview.new_agent_codes.join(', ')}</li>
            )}
          </ul>
          <ProblemList problems={preview.problems} />
          <GradeChangeList changes={preview} label="Grade changes it would make" />
          {preview.already_imported_at && (
            <div className="data-source-error">
              This exact file was already imported on {formatDateTime(preview.already_imported_at)} -- importing it
              again isn't allowed.
            </div>
          )}
          <div className="data-source-actions">
            <Button variant="primary" onClick={handleApply} disabled={busy || Boolean(preview.already_imported_at)}>
              Import
            </Button>
            <Button variant="secondary" onClick={() => setPending(null)} disabled={busy}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </section>
  )
}

const money = (value: number) => `$${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`

// The monthly QuickBooks Sales by Customer Summary: last year's sales per
// customer, which decide whether a fallen-off account is Drop or Call Only.
function QuickbooksUploadPanel({ onImported }: { onImported: () => void }) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [pending, setPending] = useState<{ filename: string; contentBase64: string; preview: QuickbooksPreview } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [appliedChanges, setAppliedChanges] = useState<ImportGradeChanges | null>(null)

  async function handleFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    setBusy(true)
    setError(null)
    setMessage(null)
    setAppliedChanges(null)
    setPending(null)
    try {
      const contentBase64 = await readAsBase64(file)
      const preview = await previewQuickbooksImport(file.name, contentBase64)
      setPending({ filename: file.name, contentBase64, preview })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  async function handleApply() {
    if (!pending) return
    setBusy(true)
    setError(null)
    try {
      const result = await applyQuickbooksImport(pending.filename, pending.contentBase64)
      setPending(null)
      setMessage(
        `Imported ${result.filename}: ${result.months_added} month(s) added, ${result.months_updated} updated, ` +
          `${result.months_unchanged} unchanged.`,
      )
      setAppliedChanges(result)
      onImported()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const preview = pending?.preview
  return (
    <section className="route-card data-source-card">
      <div className="route-stop-header">
        <span className="route-stop-name">Upload a QuickBooks sales export</span>
      </div>
      <p className="dashboard-hint">
        Choose the Sales by Customer Summary exported as Excel (.xlsx), one year per file. Uploading a year again
        updates its months in place.
      </p>
      <div className="data-source-actions">
        <input
          ref={fileInputRef}
          type="file"
          accept=".xlsx"
          onChange={handleFileChosen}
          disabled={busy}
          id="quickbooks-upload"
          className="data-source-file-input"
        />
        <label htmlFor="quickbooks-upload" className="btn btn-primary" aria-disabled={busy}>
          {busy && !pending ? 'Checking file...' : 'Choose QuickBooks file'}
        </label>
      </div>
      {error && <div className="dashboard-hint data-source-error">{error}</div>}
      {message && <div className="dashboard-hint">{message}</div>}
      {appliedChanges && <GradeChangeList changes={appliedChanges} label="Grade changes from this import" />}

      {preview && (
        <div className="dashboard-hint" aria-label="QuickBooks import preview">
          <strong>
            {preview.filename} ({preview.years.join(', ')}) would:
          </strong>
          <ul>
            <li>
              add {preview.months_added} customer-month(s), update {preview.months_updated}, and leave{' '}
              {preview.months_unchanged} as they are
            </li>
            <li>
              link {preview.linked_customers} of {preview.customers} customer(s) to an account
            </li>
          </ul>
          {preview.unlinked_customers > 0 && (
            <details>
              <summary>
                {preview.unlinked_customers} customer(s) have no account in the app (stored, but they don't affect a
                grade)
              </summary>
              <ul>
                {preview.unlinked.map((u) => (
                  <li key={u.customer}>
                    {u.customer}: {money(u.total)}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <div className="data-source-actions">
            <Button variant="primary" onClick={handleApply} disabled={busy}>
              Import
            </Button>
            <Button variant="secondary" onClick={() => setPending(null)} disabled={busy}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </section>
  )
}

function RepToName({ rep, onSaved }: { rep: RepInfo; onSaved: () => void }) {
  const [name, setName] = useState(rep.name)
  const [role, setRole] = useState(rep.role ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleSave() {
    setBusy(true)
    setError(null)
    try {
      await updateRep(rep.id, { name: name.trim(), role: role || null })
      onSaved()
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <tr>
      <td>{rep.agent_code ?? '--'}</td>
      <td>
        <input type="text" value={name} onChange={(e) => setName(e.target.value)} aria-label={`Name for agent ${rep.agent_code}`} />
      </td>
      <td>
        <select value={role} onChange={(e) => setRole(e.target.value)} aria-label={`Role for agent ${rep.agent_code}`}>
          {ROLE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </td>
      <td>
        <Button variant="primary" className="btn-compact" onClick={handleSave} disabled={busy || !name.trim()}>
          Save
        </Button>
        {error && <div className="dashboard-hint data-source-error">{error}</div>}
      </td>
    </tr>
  )
}

type Decision = 'accept' | 'reject'

function SurveyRow({
  survey,
  decisions,
  showChanges,
  onDecided,
}: {
  survey: SurveyReviewItem
  decisions: Decision[]
  showChanges: boolean
  onDecided: (message: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function decide(decision: Decision) {
    setBusy(true)
    setError(null)
    try {
      if (decision === 'accept') {
        const result = await acceptSurveyChange(survey.survey_id)
        onDecided(`Survey ${survey.survey_id} accepted${result.effects.length ? `: ${result.effects.join(', ')}` : ''}.`)
      } else {
        await rejectSurveyChange(survey.survey_id)
        onDecided(`Survey ${survey.survey_id} rejected -- the app keeps its values.`)
      }
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <tr>
      <td>{survey.survey_id}</td>
      <td>{survey.customer}</td>
      <td>{survey.visit_date}</td>
      <td>{survey.agent_code}</td>
      {showChanges && <td>{survey.changes.join('; ')}</td>}
      {decisions.length > 0 && (
        <td>
          <div className="account-actions">
            {decisions.map((decision) => (
              <Button
                key={decision}
                variant={decision === 'accept' ? 'primary' : 'secondary'}
                className={`btn-compact${decision === 'reject' ? ' account-deactivate' : ''}`}
                onClick={() => decide(decision)}
                disabled={busy}
              >
                {decision === 'accept' ? 'Accept' : 'Reject'}
              </Button>
            ))}
          </div>
          {error && <div className="dashboard-hint data-source-error">{error}</div>}
        </td>
      )}
    </tr>
  )
}

function SurveyList({
  title,
  hint,
  surveys,
  decisions = [],
  onDecided = () => undefined,
}: {
  title: string
  hint: string
  surveys: SurveyReviewItem[]
  decisions?: Decision[]
  onDecided?: (message: string) => void
}) {
  if (surveys.length === 0) return null
  const showChanges = surveys.some((s) => s.changes.length > 0)
  return (
    <section className="route-card data-source-card">
      <div className="route-stop-header">
        <span className="route-stop-name">
          {title} ({surveys.length})
        </span>
      </div>
      <p className="dashboard-hint">{hint}</p>
      <table className="accounts-management-table">
        <thead>
          <tr>
            <th>Survey</th>
            <th>Customer</th>
            <th>Visit date</th>
            <th>Agent</th>
            {showChanges && <th>What changed</th>}
            {decisions.length > 0 && <th />}
          </tr>
        </thead>
        <tbody>
          {surveys.map((s) => (
            <SurveyRow key={s.survey_id} survey={s} decisions={decisions} showChanges={showChanges} onDecided={onDecided} />
          ))}
        </tbody>
      </table>
    </section>
  )
}

function HistoryRow({ batch }: { batch: ImportBatchRecord }) {
  const [problems, setProblems] = useState<ImportProblemDetail[] | null>(null)
  const [gradeChanges, setGradeChanges] = useState<ImportGradeChanges | null>(null)
  const [open, setOpen] = useState<'problems' | 'grades' | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function toggle(panel: 'problems' | 'grades') {
    setOpen(open === panel ? null : panel)
    setError(null)
    try {
      if (panel === 'problems' && problems === null) setProblems(await fetchImportProblems(batch.id))
      if (panel === 'grades' && gradeChanges === null) setGradeChanges(await fetchImportGradeChanges(batch.id))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <>
      <tr>
        <td>{formatDateTime(batch.imported_at)}</td>
        <td>{batch.filename}</td>
        <td>
          {batch.rows_used} of {batch.rows_in_file}
        </td>
        <td>
          {batch.surveys_new} / {batch.surveys_unchanged} / {batch.surveys_changed} / {batch.surveys_missing}
        </td>
        <td>
          {batch.visits_added} added, {batch.visits_updated} updated
        </td>
        <td>{batch.calls_added}</td>
        <td>
          <div className="account-actions">
            <Button variant="secondary" className="btn-compact" onClick={() => toggle('problems')} aria-expanded={open === 'problems'}>
              {open === 'problems' ? 'Hide' : 'Problem rows'}
            </Button>
            <Button variant="secondary" className="btn-compact" onClick={() => toggle('grades')} aria-expanded={open === 'grades'}>
              {open === 'grades' ? 'Hide' : 'Grade changes'}
            </Button>
          </div>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={7}>
            {error && <div className="dashboard-hint data-source-error">{error}</div>}
            {open === 'problems' && problems && <ProblemList problems={problems} />}
            {open === 'grades' && gradeChanges && <GradeChangeList changes={gradeChanges} label="Grade changes" />}
          </td>
        </tr>
      )}
    </>
  )
}

export function ImportsView() {
  const [history, setHistory] = useState<ImportBatchRecord[] | null>(null)
  const [repsToName, setRepsToName] = useState<RepInfo[]>([])
  const [changed, setChanged] = useState<SurveyReviewItem[]>([])
  const [rejected, setRejected] = useState<SurveyReviewItem[]>([])
  const [missing, setMissing] = useState<SurveyReviewItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [decisionMessage, setDecisionMessage] = useState<string | null>(null)

  function load() {
    Promise.all([
      fetchImports(),
      fetchReps(),
      fetchSurveysForReview('changed'),
      fetchSurveysForReview('rejected'),
      fetchSurveysForReview('missing'),
    ])
      .then(([imports, reps, changedSurveys, rejectedSurveys, missingSurveys]) => {
        setHistory(imports)
        setRepsToName(reps.filter((r) => r.needs_review))
        setChanged(changedSurveys)
        setRejected(rejectedSurveys)
        setMissing(missingSurveys)
        setError(null)
      })
      .catch((err: Error) => setError(err.message))
  }

  function handleDecided(message: string) {
    setDecisionMessage(message)
    load()
  }

  useEffect(() => {
    load()
  }, [])

  return (
    <div className="dashboard">
      <UploadPanel onImported={load} />
      <QuickbooksUploadPanel onImported={load} />
      {error && <div className="dashboard-hint data-source-error">Could not load imports: {error}</div>}

      {repsToName.length > 0 && (
        <section className="route-card data-source-card">
          <div className="route-stop-header">
            <span className="route-stop-name">New reps to name ({repsToName.length})</span>
          </div>
          <p className="dashboard-hint">
            These agent codes first appeared in an import. Their visits are already counted; naming them here updates
            every visit and account they're on.
          </p>
          <table className="accounts-management-table">
            <thead>
              <tr>
                <th>Agent code</th>
                <th>Name</th>
                <th>Role</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {repsToName.map((rep) => (
                <RepToName key={rep.id} rep={rep} onSaved={load} />
              ))}
            </tbody>
          </table>
        </section>
      )}

      {decisionMessage && <div className="dashboard-hint">{decisionMessage}</div>}
      <SurveyList
        title="Changed in Mobisoft"
        hint="The latest export has different values for these surveys. They're held, not applied, until you decide: Accept uses the new values and recomputes the visits; Reject keeps the app's values."
        surveys={changed}
        decisions={['accept', 'reject']}
        onDecided={handleDecided}
      />
      <SurveyList
        title="Changes you turned down"
        hint="The app keeps its values for these surveys, and later uploads with the same change won't ask again. You can still accept one."
        surveys={rejected}
        decisions={['accept']}
        onDecided={handleDecided}
      />
      <SurveyList
        title="No longer in the export"
        hint="These surveys were in an earlier export but not the latest one -- possibly deleted in Mobisoft. Their visits are kept."
        surveys={missing}
      />

      <section className="route-card data-source-card">
        <div className="route-stop-header">
          <span className="route-stop-name">Import history</span>
        </div>
        {history === null ? (
          !error && <p className="dashboard-hint">Loading imports...</p>
        ) : history.length === 0 ? (
          <p className="dashboard-hint">No imports yet.</p>
        ) : (
          <table className="accounts-management-table">
            <thead>
              <tr>
                <th>Imported</th>
                <th>File</th>
                <th>Rows used</th>
                <th>Surveys new / unchanged / changed / missing</th>
                <th>Visits</th>
                <th>Calls</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {history.map((batch) => (
                <HistoryRow key={batch.id} batch={batch} />
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}
