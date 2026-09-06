import { useEffect, useState } from 'react'
import { fetchHealth } from './api'
import { ActivationsView } from './components/ActivationsView'
import { ChatSummary } from './components/ChatSummary'
import { Dashboard } from './components/Dashboard'
import { DataSourcesView } from './components/DataSourcesView'
import { MapView } from './components/MapView'
import { ProspectsView } from './components/ProspectsView'
import { RepPerformanceView } from './components/RepPerformanceView'
import { RoutesView } from './components/RoutesView'

type Tab =
  | 'accounts'
  | 'routes'
  | 'prospects'
  | 'map'
  | 'performance'
  | 'activations'
  | 'data-sources'
  | 'assistant'

const ALL_TABS: { key: Tab; label: string }[] = [
  { key: 'accounts', label: 'Accounts' },
  { key: 'routes', label: 'Routes' },
  { key: 'prospects', label: 'Prospects' },
  { key: 'map', label: 'Map' },
  { key: 'performance', label: 'Performance' },
  { key: 'activations', label: 'Activations' },
  { key: 'data-sources', label: 'Data Sources' },
  { key: 'assistant', label: 'Assistant' },
]

// Set only on the hosted demo build (see docs/deploy-demo.md) -- the
// Assistant tab needs a local Ollama instance that a temporary public
// deploy has no way to run, so it's hidden there rather than shown with
// a permanent "could not reach the backend" error. Normal local dev and
// the real deployment (once there is one) are unaffected: this env var
// is never set for them, so every tab shows as it always has.
const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === 'true'
const TABS = DEMO_MODE ? ALL_TABS.filter((t) => t.key !== 'assistant') : ALL_TABS

// Free-tier hosts (Render) spin the backend down after idling and take
// up to ~50s to wake it back up on the next request -- retrying here
// means a client opening a cold demo link sees "waking up," not a dead
// page or a raw fetch failure inside every tab. In normal local dev the
// backend is either already running or genuinely not started, so a
// single fast check (no retry delay) gives an immediate, accurate answer
// instead of making a real "it's just off" case wait ~60s to report it.
const HEALTH_CHECK_MAX_ATTEMPTS = DEMO_MODE ? 15 : 1
const HEALTH_CHECK_INTERVAL_MS = 4000

function App() {
  const [apiStatus, setApiStatus] = useState<'checking' | 'online' | 'offline'>('checking')
  const [tab, setTab] = useState<Tab>('accounts')

  useEffect(() => {
    let cancelled = false

    async function checkHealth() {
      for (let attempt = 1; attempt <= HEALTH_CHECK_MAX_ATTEMPTS; attempt++) {
        const ok = await fetchHealth()
        if (cancelled) return
        if (ok) {
          setApiStatus('online')
          return
        }
        if (attempt < HEALTH_CHECK_MAX_ATTEMPTS) {
          await new Promise((resolve) => setTimeout(resolve, HEALTH_CHECK_INTERVAL_MS))
        }
      }
      if (!cancelled) setApiStatus('offline')
    }

    checkHealth()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <main>
      <header className="app-header">
        <div className="brand">
          <span className="brand-logo-wrap">
            <img src="/keel-farms-logo.webp" alt="Keel Farms" className="brand-logo" />
          </span>
          <h1>Keel Farms: Sales &amp; Delivery Routing Assistant</h1>
        </div>
        <span className={`status-pill status-${apiStatus}`}>Backend: {apiStatus}</span>
      </header>
      {apiStatus === 'online' ? (
        <>
          <nav className="tabs">
            {TABS.map((t) => (
              <button
                key={t.key}
                className={tab === t.key ? 'tab-active' : ''}
                onClick={() => setTab(t.key)}
              >
                {t.label}
              </button>
            ))}
          </nav>
          {tab === 'accounts' && <Dashboard />}
          {tab === 'routes' && <RoutesView />}
          {tab === 'prospects' && <ProspectsView />}
          {tab === 'map' && <MapView />}
          {tab === 'performance' && <RepPerformanceView />}
          {tab === 'activations' && <ActivationsView />}
          {tab === 'data-sources' && <DataSourcesView />}
          {tab === 'assistant' && <ChatSummary />}
        </>
      ) : apiStatus === 'checking' ? (
        <div className="dashboard-empty">
          <p>{DEMO_MODE ? 'Waking up the demo server...' : 'Connecting to backend...'}</p>
          {DEMO_MODE && (
            <p className="dashboard-hint">
              This can take up to a minute after the demo has been idle -- thanks for your patience.
            </p>
          )}
        </div>
      ) : (
        <div className="dashboard-empty">
          <p>Backend API is offline.</p>
          <p className="dashboard-hint">
            {DEMO_MODE
              ? 'The demo server did not respond in time. Try refreshing the page in a minute.'
              : 'Start it with `uvicorn app.main:app --reload` in `backend/`.'}
          </p>
        </div>
      )}
    </main>
  )
}

export default App
