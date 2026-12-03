import { useEffect, useRef, useState } from 'react'
import {
  createDataSource,
  deleteDataSource,
  fetchDataSources,
  previewRouteImport,
  refreshDataSource,
  setDataSourceEnabled,
  uploadDataSourceCsv,
} from '../api'
import type { DataSource, DataSourceKind, RouteImportChangeSummary } from '../types'
import { Button } from './ui/Button'

const KIND_LABELS: Record<DataSourceKind, string> = {
  florida_abt: 'Florida ABT Public License Feed',
  csv_upload: 'CSV Upload',
}

function formatTimestamp(iso: string | null): string {
  if (!iso) return 'Never'
  return new Date(iso).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function splitRefreshMessage(message: string | null): { summary: string | null; warnings: string[] } {
  if (!message) return { summary: null, warnings: [] }
  const warningMarker = "\nWarnings:\n"
  if (message.includes(warningMarker)) {
    const [summary, warningText] = message.split(warningMarker)
    return {
      summary,
      warnings: warningText.split("\n").filter(Boolean).map((line) => line.replace(/^-\s*/, "")),
    }
  }
  if (message.startsWith("Manager review required:\n")) {
    return {
      summary: "Manager review required.",
      warnings: message
        .slice("Manager review required:\n".length)
        .split("\n")
        .filter(Boolean)
        .map((line) => line.replace(/^-\s*/, "")),
    }
  }
  return { summary: message, warnings: [] }
}

function SourceRow({
  source,
  onChange,
}: {
  source: DataSource
  onChange: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [lastResultMessage, setLastResultMessage] = useState<string | null>(null)
  const [expandedReview, setExpandedReview] = useState<'new' | 'updated' | 'review' | 'grades' | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const refreshMessage = splitRefreshMessage(source.last_refresh_message)
  const refreshSucceeded = source.last_refresh_status === 'success'
  const [pendingRoute, setPendingRoute] = useState<{
    filename: string
    content: string
    issues: string[]
    changeSummary?: RouteImportChangeSummary
  } | null>(null)

  async function handleRefresh(approve = false) {
    setBusy(true)
    setError(null)
    setLastResultMessage(null)
    try {
      const result = await refreshDataSource(source.id, approve)
      if (!approve && result.stats.change_summary) {
        setPendingRoute({
          filename: '',
          content: '',
          issues: [],
          changeSummary: result.stats.change_summary,
        })
      }
      setLastResultMessage(
        result.source.last_refresh_message ??
          `Added ${result.stats.created}, skipped ${result.stats.skipped}` +
            (result.stats.errors.length ? ` (${result.stats.errors.length} warning(s))` : ''),
      )
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function handleToggleEnabled() {
    setBusy(true)
    setError(null)
    try {
      await setDataSourceEnabled(source.id, !source.enabled)
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function handleRemove() {
    setBusy(true)
    setError(null)
    try {
      await deleteDataSource(source.id)
      onChange()
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  function handleFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    setBusy(true)
    setError(null)
    const reader = new FileReader()
    reader.onload = async () => {
      try {
        const content = String(reader.result)
        await uploadDataSourceCsv(source.id, content)
        const report = await previewRouteImport(file.name, content)
        if (report.is_route_sheet) {
          if (report.missing_columns.length) {
            throw new Error(`Route sheet is missing required columns. ${report.issues.join(' ')}`)
          }
          setPendingRoute({
            filename: file.name,
            content,
            issues: report.issues,
            changeSummary: report.change_summary,
          })
          setLastResultMessage('Manager approval is required before this route sheet is imported.')
        } else {
          onChange()
        }
      } catch (err) {
        setError((err as Error).message)
      } finally {
        setBusy(false)
        if (fileInputRef.current) fileInputRef.current.value = ''
      }
    }
    reader.onerror = () => {
      setError('Could not read that file.')
      setBusy(false)
    }
    reader.readAsText(file)
  }

  async function approveRouteImport() {
    if (!pendingRoute) return
    setBusy(true)
    setError(null)
    try {
      const result = await refreshDataSource(source.id, true)
      setPendingRoute(null)
      setLastResultMessage(result.source.last_refresh_message)
      onChange()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="route-card data-source-card">
      <div className="route-stop-header">
        <span className="route-stop-name">{source.name}</span>
        <span className={`badge ${source.enabled ? 'badge-increase_frequency' : 'badge-review'}`}>
          {source.enabled ? 'Enabled' : 'Disabled'}
        </span>
      </div>
      <div className="route-stop-city">{KIND_LABELS[source.kind]}</div>
      <div className="route-stop-reason">
        Last refreshed: {formatTimestamp(source.last_refreshed_at)}
        {/* Always on the page, so a refresh's result is read out when it lands. */}
        <span role="status" className="data-source-success data-source-message">
          {refreshSucceeded && refreshMessage.summary && ` -- ${refreshMessage.summary}`}
        </span>
        {!refreshSucceeded && refreshMessage.summary && (
          <span className="data-source-error data-source-message"> -- {refreshMessage.summary}</span>
        )}
        {refreshMessage.warnings.length > 0 && (
          <details className="data-source-warning-details">
            <summary>Warnings ({refreshMessage.warnings.length})</summary>
            <ul>
              {refreshMessage.warnings.map((warning) => <li key={warning}>{warning}</li>)}
            </ul>
          </details>
        )}
      </div>
      {lastResultMessage && lastResultMessage !== source.last_refresh_message && (
        <div className="dashboard-hint">{lastResultMessage}</div>
      )}
      {error && <div className="dashboard-hint data-source-error">{error}</div>}

      <div className="data-source-actions">
        {source.kind === 'csv_upload' && (
          <>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv"
              onChange={handleFileChosen}
              disabled={busy}
              id={`csv-upload-${source.id}`}
              className="data-source-file-input"
            />
            <label
              htmlFor={`csv-upload-${source.id}`}
              className={`btn ${source.has_uploaded_file ? 'btn-secondary' : 'btn-primary'}`}
              aria-disabled={busy}
            >
              {source.has_uploaded_file ? 'Replace file' : 'Choose file'}
            </label>
          </>
        )}
        <Button
          variant={source.last_refresh_status === 'review_required' ? 'primary' : 'secondary'}
          onClick={() => handleRefresh(source.last_refresh_status === 'review_required')}
          disabled={
            busy || !source.enabled || (source.kind === 'csv_upload' && !source.has_uploaded_file)
          }
        >
          {source.last_refresh_status === 'review_required'
            ? 'Approve and import'
            : source.upload_type === 'route_sheet'
              ? 'Review import'
              : 'Refresh now'}
        </Button>
        <Button variant="secondary" onClick={handleToggleEnabled} disabled={busy}>
          {source.enabled ? 'Disable' : 'Enable'}
        </Button>
        <Button variant="secondary" className="account-deactivate" onClick={handleRemove} disabled={busy}>
          Remove
        </Button>
      </div>
      {pendingRoute && (
        <div className="dashboard-hint">
          <strong>Manager review required:</strong>
          {pendingRoute.changeSummary && (
            <div className="data-source-review-summary">
              {(
                [
                  ['new', `${pendingRoute.changeSummary.new_accounts} new account(s) would be added.`, pendingRoute.changeSummary.new_account_details],
                  ['updated', `${pendingRoute.changeSummary.changed_accounts} existing account(s) would be updated.`, pendingRoute.changeSummary.changed_account_details],
                  ['review', `${pendingRoute.changeSummary.review_items.length} item(s) need manual review.`, pendingRoute.changeSummary.review_items],
                  [
                    'grades',
                    `${pendingRoute.changeSummary.grade_differences.length} account(s) are graded differently in the sheet (for review -- importing won't change grades).`,
                    pendingRoute.changeSummary.grade_differences,
                  ],
                ] as const
              ).map(([key, label, details]) => (
                <div key={key}>
                  <button
                    type="button"
                    className="data-source-review-toggle"
                    aria-expanded={expandedReview === key}
                    onClick={() => setExpandedReview(expandedReview === key ? null : key)}
                  >
                    {label}
                  </button>
                  {expandedReview === key && (
                    <ul className="data-source-review-details">
                      {details.length ? details.map((detail) => <li key={detail}>{detail}</li>) : <li>No details to show.</li>}
                    </ul>
                  )}
                </div>
              ))}
              <div>{pendingRoute.changeSummary.matched_accounts} existing account(s) were matched.</div>
            </div>
          )}
          <ul>
            {pendingRoute.issues.map((issue) => <li key={issue}>{issue}</li>)}
          </ul>
          <Button variant="primary" onClick={approveRouteImport} disabled={busy}>
            Approve and import
          </Button>
        </div>
      )}
    </div>
  )
}

export function DataSourcesView() {
  const [sources, setSources] = useState<DataSource[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [newName, setNewName] = useState('')
  const [newKind, setNewKind] = useState<DataSourceKind>('florida_abt')
  const [adding, setAdding] = useState(false)

  function load() {
    fetchDataSources()
      .then((result) => {
        setSources(result)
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
    try {
      await createDataSource(newName.trim(), newKind)
      setNewName('')
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setAdding(false)
    }
  }

  if (error && !sources) {
    return (
      <div className="dashboard-empty">
        <p>Could not load data sources: {error}</p>
      </div>
    )
  }

  if (!sources) {
    return <div className="dashboard-empty">Loading data sources...</div>
  }

  return (
    <div className="dashboard">
      <p className="dashboard-hint">
        Where Prospects tab candidates come from. Add or remove sources here -- useful especially
        once Keel hands over a real export to import, without needing a code change to use it.
        Refreshing a source adds new candidates to the Prospects tab; it never overwrites existing
        ones.
      </p>

      <div className="filters data-source-add-form">
        <input
          type="text"
          placeholder="Source name (e.g. 'Keel Q3 Export')"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
        />
        <select value={newKind} onChange={(e) => setNewKind(e.target.value as DataSourceKind)} aria-label="Source type">
          <option value="florida_abt">{KIND_LABELS.florida_abt}</option>
          <option value="csv_upload">{KIND_LABELS.csv_upload}</option>
        </select>
        <Button variant="primary" className="export-button" onClick={handleAdd} disabled={adding || !newName.trim()}>
          Add source
        </Button>
      </div>

      {sources.length === 0 ? (
        <p className="dashboard-hint">No data sources configured yet.</p>
      ) : (
        <div className="route-columns">
          {sources.map((source) => (
            <SourceRow key={source.id} source={source} onChange={load} />
          ))}
        </div>
      )}

    </div>
  )
}
