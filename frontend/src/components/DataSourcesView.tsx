import { useEffect, useRef, useState } from 'react'
import {
  createDataSource,
  deleteDataSource,
  fetchDataSources,
  refreshDataSource,
  setDataSourceEnabled,
  uploadDataSourceCsv,
} from '../api'
import type { DataSource, DataSourceKind } from '../types'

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
  const fileInputRef = useRef<HTMLInputElement>(null)

  async function handleRefresh() {
    setBusy(true)
    setError(null)
    setLastResultMessage(null)
    try {
      const result = await refreshDataSource(source.id)
      setLastResultMessage(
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
        await uploadDataSourceCsv(source.id, String(reader.result))
        onChange()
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
        {source.last_refresh_status === 'error' && (
          <span className="data-source-error"> -- {source.last_refresh_message}</span>
        )}
      </div>
      {lastResultMessage && <div className="dashboard-hint">{lastResultMessage}</div>}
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
            <label htmlFor={`csv-upload-${source.id}`} className="sort-direction-toggle">
              {source.has_uploaded_file ? 'Replace file' : 'Choose file'}
            </label>
          </>
        )}
        <button
          className="sort-direction-toggle"
          onClick={handleRefresh}
          disabled={busy || !source.enabled || (source.kind === 'csv_upload' && !source.has_uploaded_file)}
        >
          Refresh now
        </button>
        <button className="sort-direction-toggle" onClick={handleToggleEnabled} disabled={busy}>
          {source.enabled ? 'Disable' : 'Enable'}
        </button>
        <button className="sort-direction-toggle" onClick={handleRemove} disabled={busy}>
          Remove
        </button>
      </div>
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
        <select value={newKind} onChange={(e) => setNewKind(e.target.value as DataSourceKind)}>
          <option value="florida_abt">{KIND_LABELS.florida_abt}</option>
          <option value="csv_upload">{KIND_LABELS.csv_upload}</option>
        </select>
        <button className="export-button" onClick={handleAdd} disabled={adding || !newName.trim()}>
          Add source
        </button>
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
