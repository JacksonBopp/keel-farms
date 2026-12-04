import { useEffect, useLayoutEffect, useState } from 'react'
import { fetchHealth } from './api'
import { AccountsManagementView } from './components/AccountsManagementView'
import { ActivationsView } from './components/ActivationsView'
import { ChatSummary } from './components/ChatSummary'
import { Dashboard } from './components/Dashboard'
import { DataSourcesView } from './components/DataSourcesView'
import { MapView } from './components/MapView'
import { ProspectsView } from './components/ProspectsView'
import { RepPerformanceView } from './components/RepPerformanceView'
import { RepsView } from './components/RepsView'
import { ImportsView } from './components/ImportsView'
import { Button } from './components/ui/Button'
import { Icon, type IconName } from './components/ui/Icon'
import { WeekPlanView } from './components/WeekPlanView'

type Tab =
  | 'accounts'
  | 'manage-accounts'
  | 'imports'
  | 'reps'
  | 'routes'
  | 'prospects'
  | 'map'
  | 'performance'
  | 'activations'
  | 'data-sources'
  | 'assistant'

const ALL_TABS: { key: Tab; label: string }[] = [
  { key: 'accounts', label: 'Accounts' },
  { key: 'manage-accounts', label: 'Manage Accounts' },
  { key: 'imports', label: 'Imports' },
  { key: 'reps', label: 'Reps' },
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
// The public demo hides the Assistant (no hosted LLM) and the screens that
// bring data in -- its server refuses imports (backend/app/core/access.py),
// since it only ever shows sample data.
const DEMO_HIDDEN_TABS: Tab[] = ['assistant', 'imports', 'data-sources']
const TABS = DEMO_MODE ? ALL_TABS.filter((t) => !DEMO_HIDDEN_TABS.includes(t.key)) : ALL_TABS

// Grouped to match the actual business narrative (accounts -> routes ->
// a manager-editable plan, then growth and insight views) instead of one
// flat, undifferentiated row of 8 tabs. Filtered against TABS below so
// demo mode still hides Assistant exactly as before.
const NAV_GROUPS: { label: string; tabs: { key: Tab; icon: IconName }[] }[] = [
  {
    label: 'Operate',
    tabs: [
      { key: 'accounts', icon: 'list' },
      { key: 'manage-accounts', icon: 'clipboard' },
      { key: 'imports', icon: 'upload' },
      { key: 'reps', icon: 'users' },
      { key: 'routes', icon: 'route' },
    ],
  },
  {
    label: 'Grow',
    tabs: [
      { key: 'prospects', icon: 'trending-up' },
      { key: 'activations', icon: 'zap' },
      { key: 'data-sources', icon: 'search' },
    ],
  },
  {
    label: 'Insights',
    tabs: [
      { key: 'map', icon: 'map-pin' },
      { key: 'performance', icon: 'bar-chart' },
    ],
  },
  {
    label: 'Assistant',
    tabs: [{ key: 'assistant', icon: 'message-circle' }],
  },
]

// Free-tier hosts (Render) spin the backend down after idling and take
// up to ~50s to wake it back up on the next request -- retrying here
// means a client opening a cold demo link sees "waking up," not a dead
// page or a raw fetch failure inside every tab. In normal local dev the
// backend is either already running or genuinely not started, so a
// single fast check (no retry delay) gives an immediate, accurate answer
// instead of making a real "it's just off" case wait ~60s to report it.
const HEALTH_CHECK_MAX_ATTEMPTS = DEMO_MODE ? 15 : 1
const HEALTH_CHECK_INTERVAL_MS = 4000

type Theme = 'light' | 'dark'

const THEME_STORAGE_KEY = 'keel-farms-theme'
const DARK_SCHEME_QUERY = '(prefers-color-scheme: dark)'

function getSavedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null
  }
}

function getSystemTheme(): Theme {
  return window.matchMedia?.(DARK_SCHEME_QUERY).matches ? 'dark' : 'light'
}

function App() {
  const [apiStatus, setApiStatus] = useState<'checking' | 'online' | 'offline'>('checking')
  const [tab, setTab] = useState<Tab>('accounts')
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [themePreference, setThemePreference] = useState(getSavedTheme)
  const [systemTheme, setSystemTheme] = useState(getSystemTheme)
  const theme = themePreference ?? systemTheme
  const nextTheme = theme === 'dark' ? 'light' : 'dark'

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  useEffect(() => {
    const scheme = window.matchMedia?.(DARK_SCHEME_QUERY)
    if (!scheme) return

    function updateSystemTheme(event: MediaQueryListEvent) {
      setSystemTheme(event.matches ? 'dark' : 'light')
    }

    scheme.addEventListener('change', updateSystemTheme)
    return () => scheme.removeEventListener('change', updateSystemTheme)
  }, [])

  function toggleTheme() {
    setThemePreference(nextTheme)
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, nextTheme)
    } catch {
      // The toggle still works for this visit if browser storage is blocked.
    }
  }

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

  const visibleGroups = NAV_GROUPS.map((group) => ({
    ...group,
    tabs: group.tabs.filter((t) => TABS.some((visible) => visible.key === t.key)),
  })).filter((group) => group.tabs.length > 0)

  const labelFor = (key: Tab) => TABS.find((t) => t.key === key)?.label ?? key

  return (
    <div className="app-shell">
      {apiStatus === 'online' && (
        <>
          <button
            className="sidebar-toggle"
            onClick={() => setSidebarOpen((open) => !open)}
            aria-label={sidebarOpen ? 'Close navigation' : 'Open navigation'}
            aria-expanded={sidebarOpen}
          >
            <Icon name={sidebarOpen ? 'x' : 'menu'} />
          </button>
          <div
            className={`sidebar-scrim${sidebarOpen ? ' sidebar-scrim-open' : ''}`}
            onClick={() => setSidebarOpen(false)}
          />
          <nav className={`sidebar${sidebarOpen ? ' sidebar-open' : ''}`}>
            {visibleGroups.map((group) => (
              <div className="nav-group" key={group.label}>
                <div className="nav-group-label">{group.label}</div>
                {group.tabs.map((t) => (
                  <button
                    key={t.key}
                    className={tab === t.key ? 'nav-item nav-item-active' : 'nav-item'}
                    onClick={() => {
                      setTab(t.key)
                      setSidebarOpen(false)
                    }}
                  >
                    <Icon name={t.icon} />
                    {labelFor(t.key)}
                  </button>
                ))}
              </div>
            ))}
          </nav>
        </>
      )}

      <div className="app-content">
        <header className="app-header">
          <div className="brand">
            <span className="brand-logo-wrap">
              <img src="/keel-farms-logo.webp" alt="Keel Farms" className="brand-logo" />
            </span>
            <div className="brand-title">
              <h1>Keel Farms: Sales &amp; Delivery Routing Assistant</h1>
              <span className="beta-badge">BETA</span>
            </div>
          </div>
          <div className="app-header-actions">
            <span className={`status-pill status-${apiStatus}`}>Backend: {apiStatus}</span>
            <Button type="button" onClick={toggleTheme} aria-label={`Switch to ${nextTheme} mode`}>
              {nextTheme === 'light' ? 'Light mode' : 'Dark mode'}
            </Button>
          </div>
        </header>

        <main className="app-main">
          {apiStatus === 'online' ? (
            <>
              {tab === 'accounts' && <Dashboard />}
              {tab === 'manage-accounts' && <AccountsManagementView />}
              {tab === 'imports' && <ImportsView />}
              {tab === 'reps' && <RepsView />}
              {tab === 'routes' && <WeekPlanView />}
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
                  : 'Start it with `python -m uvicorn app.main:app --host 127.0.0.1 --no-proxy-headers --port 8000` in `backend/`.'}
              </p>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}

export default App
