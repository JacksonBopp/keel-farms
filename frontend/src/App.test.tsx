import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAccountRecommendations, fetchHealth } from './api'

vi.mock('./api')

const mockedFetchHealth = vi.mocked(fetchHealth)
const mockedFetchAccounts = vi.mocked(fetchAccountRecommendations)

beforeEach(() => {
  mockedFetchHealth.mockResolvedValue(true)
  mockedFetchAccounts.mockResolvedValue([])
})

afterEach(() => {
  vi.clearAllMocks()
  vi.unstubAllEnvs()
})

describe('App demo mode', () => {
  it('shows the Assistant tab by default (VITE_DEMO_MODE unset)', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', '')
    const { default: App } = await import('./App')
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Assistant' })).toBeInTheDocument()
  })

  it('hides the Assistant tab when VITE_DEMO_MODE is "true" (hosted demo build only)', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    const { default: App } = await import('./App')
    render(<App />)
    await screen.findByRole('button', { name: 'Accounts' })
    expect(screen.queryByRole('button', { name: 'Assistant' })).not.toBeInTheDocument()
  })

  it('still shows every other tab in demo mode', async () => {
    vi.resetModules()
    vi.stubEnv('VITE_DEMO_MODE', 'true')
    const { default: App } = await import('./App')
    render(<App />)
    for (const label of ['Accounts', 'Routes', 'Prospects', 'Map', 'Performance', 'Activations']) {
      expect(await screen.findByRole('button', { name: label })).toBeInTheDocument()
    }
  })
})
