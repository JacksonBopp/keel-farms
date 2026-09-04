import { useEffect, useState } from 'react'
import { fetchHealth } from './api'
import { Dashboard } from './components/Dashboard'

function App() {
  const [apiStatus, setApiStatus] = useState<'checking' | 'online' | 'offline'>('checking')

  useEffect(() => {
    fetchHealth().then((ok) => setApiStatus(ok ? 'online' : 'offline'))
  }, [])

  return (
    <main>
      <header className="app-header">
        <h1>Keel Farms — Sales &amp; Delivery Routing Assistant</h1>
        <span className={`status-pill status-${apiStatus}`}>Backend: {apiStatus}</span>
      </header>
      {apiStatus === 'offline' ? (
        <div className="dashboard-empty">
          <p>Backend API is offline.</p>
          <p className="dashboard-hint">Start it with `uvicorn app.main:app --reload` in `backend/`.</p>
        </div>
      ) : (
        <Dashboard />
      )}
    </main>
  )
}

export default App
