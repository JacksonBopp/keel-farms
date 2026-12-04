import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAccountRecommendations, fetchDashboardPeriod, fetchHealth, fetchOverdueAccounts, fetchPolicy } from './api'
import type { Policy } from './types'
import { expectNoA11yViolations } from './test/axe'

vi.mock('./api')

const mockedFetchHealth = vi.mocked(fetchHealth)
const mockedFetchAccounts = vi.mocked(fetchAccountRecommendations)

beforeEach(() => {
  mockedFetchHealth.mockResolvedValue(true)
  mockedFetchAccounts.mockResolvedValue([])
  vi.mocked(fetchPolicy).mockResolvedValue({ target_sale_per_stop: 120 } as Policy)
  vi.mocked(fetchDashboardPeriod).mockResolvedValue({ start: '2026-06-11', end: '2026-09-09', data_through: '2026-09-09' })
  vi.mocked(fetchOverdueAccounts).mockResolvedValue({ as_of: '2026-09-30', visits_imported_through: '2026-09-29', import_age_days: 1, stale_import: false, overdue: [], not_visited: [] })
})

afterEach(() => {
  vi.clearAllMocks()
  vi.unstubAllEnvs()
  vi.useRealTimers()
})

describe('App demo mode', () => {
  it('shows the Assistant tab by default (VITE_DEMO_MODE unset)', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', '')
    const { default: App } = await import('./App')
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Assistant' })).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('hides the Assistant tab when VITE_DEMO_MODE is "true" (hosted demo build only)', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    const { default: App } = await import('./App')
    render(<App />)
    await screen.findByRole('button', { name: 'Accounts' })
    expect(screen.queryByRole('button', { name: 'Assistant' })).not.toBeInTheDocument()
  })

  it('hides the screens that bring data in, since the demo server refuses imports', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    const { default: App } = await import('./App')
    render(<App />)
    await screen.findByRole('button', { name: 'Accounts' })
    expect(screen.queryByRole('button', { name: 'Imports' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Data Sources' })).not.toBeInTheDocument()
  })

  it('still shows every other tab in demo mode', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    const { default: App } = await import('./App')
    render(<App />)
    for (const label of ['Accounts', 'Routes', 'Prospects', 'Map', 'Performance', 'Activations', 'Reps']) {
      expect(await screen.findByRole('button', { name: label })).toBeInTheDocument()
    }
  })
})

describe('App backend health check', () => {
  it('does not retry in normal (non-demo) mode -- reports offline immediately with dev instructions', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', '')
    mockedFetchHealth.mockResolvedValue(false)
    const { default: App } = await import('./App')
    render(<App />)

    expect(await screen.findByText(/backend api is offline/i)).toBeInTheDocument()
    expect(screen.getByText(/uvicorn app\.main:app --host 127\.0\.0\.1 --no-proxy-headers --port 8000/)).toBeInTheDocument()
    expect(mockedFetchHealth).toHaveBeenCalledTimes(1)
  })

  it('retries repeatedly in demo mode (cold-start tolerance) before giving up', async () => {
    vi.useFakeTimers()
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    mockedFetchHealth.mockResolvedValue(false)
    const { default: App } = await import('./App')
    render(<App />)

    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.getByText(/waking up the demo server/i)).toBeInTheDocument()
    expect(mockedFetchHealth).toHaveBeenCalledTimes(1)

    // Exhaust the remaining 14 retry intervals.
    await act(() => vi.advanceTimersByTimeAsync(4000 * 14))

    expect(mockedFetchHealth).toHaveBeenCalledTimes(15)
    expect(screen.getByText(/did not respond in time/i)).toBeInTheDocument()
  })

  it('recovers once a retry succeeds, without waiting for every attempt', async () => {
    vi.useFakeTimers()
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    mockedFetchHealth.mockResolvedValueOnce(false).mockResolvedValueOnce(false).mockResolvedValue(true)
    const { default: App } = await import('./App')
    render(<App />)

    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.getByText(/waking up the demo server/i)).toBeInTheDocument()

    await act(() => vi.advanceTimersByTimeAsync(4000)) // 2nd attempt, still false
    await act(() => vi.advanceTimersByTimeAsync(4000)) // 3rd attempt, true

    expect(screen.getByRole('button', { name: 'Accounts' })).toBeInTheDocument()
    expect(mockedFetchHealth).toHaveBeenCalledTimes(3)
  })
})

describe('App theme toggle', () => {
  afterEach(() => {
    window.localStorage.removeItem('keel-farms-theme')
    delete document.documentElement.dataset.theme
    vi.unstubAllGlobals()
  })

  it('follows system changes until toggled and restores the selected theme on remount', async () => {
    const systemScheme = Object.assign(new EventTarget(), { matches: true })
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue(systemScheme))
    vi.resetModules()
    const { default: App } = await import('./App')
    const user = userEvent.setup()
    const { unmount } = render(<App />)

    const status = await screen.findByText('Backend: online')
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    expect(screen.getByRole('button', { name: 'Switch to light mode' })).toBe(status.nextElementSibling)

    function changeSystemScheme(matches: boolean) {
      systemScheme.matches = matches
      act(() => {
        systemScheme.dispatchEvent(Object.assign(new Event('change'), { matches }))
      })
    }

    changeSystemScheme(false)
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')

    await user.click(screen.getByRole('button', { name: 'Switch to dark mode' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    changeSystemScheme(true)
    changeSystemScheme(false)
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')

    unmount()
    render(<App />)
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    await user.click(screen.getByRole('button', { name: 'Switch to light mode' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
  })
})
