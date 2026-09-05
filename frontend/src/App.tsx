import { useEffect, useState } from 'react'
import { fetchHealth } from './api'
import { ActivationsView } from './components/ActivationsView'
import { ChatSummary } from './components/ChatSummary'
import { Dashboard } from './components/Dashboard'
import { MapView } from './components/MapView'
import { ProspectsView } from './components/ProspectsView'
import { RepPerformanceView } from './components/RepPerformanceView'
import { RoutesView } from './components/RoutesView'

type Tab = 'accounts' | 'routes' | 'prospects' | 'map' | 'performance' | 'activations' | 'assistant'

const ALL_TABS: { key: Tab; label: string }[] = [
  { key: 'accounts', label: 'Accounts' },
  { key: 'routes', label: 'Routes' },
  { key: 'prospects', label: 'Prospects' },
  { key: 'map', label: 'Map' },
  { key: 'performance', label: 'Performance' },
  { key: 'activations', label: 'Activations' },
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

function App() {
  const [apiStatus, setApiStatus] = useState<'checking' | 'online' | 'offline'>('checking')
  const [tab, setTab] = useState<Tab>('accounts')

  useEffect(() => {
    fetchHealth().then((ok) => setApiStatus(ok ? 'online' : 'offline'))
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
      {apiStatus === 'offline' ? (
        <div className="dashboard-empty">
          <p>Backend API is offline.</p>
          <p className="dashboard-hint">Start it with `uvicorn app.main:app --reload` in `backend/`.</p>
        </div>
      ) : (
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
          {tab === 'assistant' && <ChatSummary />}
        </>
      )}
    </main>
  )
}

export default App
