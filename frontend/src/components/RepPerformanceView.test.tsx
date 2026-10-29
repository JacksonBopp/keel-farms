import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchRepPerformance } from '../api'
import type { RepPerformance } from '../types'
import { RepPerformanceView } from './RepPerformanceView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchRepPerformance)

function rep(overrides: Partial<RepPerformance>): RepPerformance {
  return {
    rep_name: 'Rep A',
    role: 'route_pedal',
    visits_in_window: 20,
    accounts_visited: 15,
    avg_sale_per_stop: 130,
    zero_sale_rate: 0.1,
    avg_dwell_minutes: 12,
    total_revenue: 2600,
    new_pods_count: 3,
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('RepPerformanceView', () => {
  it('renders fetched rep performance rows', async () => {
    mockedFetch.mockResolvedValue([rep({})])
    render(<RepPerformanceView />)
    expect(await screen.findByText('Rep A')).toBeInTheDocument()
    expect(screen.getByText('Route / Pedal')).toBeInTheDocument()
    expect(screen.getByText('$130')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: /new pods/i })).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetch.mockRejectedValue(new Error('Failed to load rep performance (500)'))
    render(<RepPerformanceView />)
    expect(await screen.findByText(/failed to load rep performance/i)).toBeInTheDocument()
  })

  it('shows "No visits" instead of a dollar figure for reps with no visits in the window', async () => {
    mockedFetch.mockResolvedValue([
      rep({
        rep_name: 'Idle Rep',
        avg_sale_per_stop: null,
        zero_sale_rate: null,
        avg_dwell_minutes: null,
        total_revenue: 0,
      }),
    ])
    render(<RepPerformanceView />)
    expect(await screen.findByText('No visits')).toBeInTheDocument()
  })

  it('sorts idle (null-average) reps last regardless of direction', async () => {
    mockedFetch.mockResolvedValue([
      rep({ rep_name: 'Idle Rep', avg_sale_per_stop: null, zero_sale_rate: null, avg_dwell_minutes: null }),
      rep({ rep_name: 'Active Rep', avg_sale_per_stop: 50 }),
    ])
    render(<RepPerformanceView />)
    await screen.findByText('Active Rep')

    // Default sort is Avg $/Stop ascending (low to high) -- even so, the
    // idle rep with no data should not win by sorting to the front.
    const rows = screen.getAllByRole('row').slice(1)
    expect(rows[0].textContent).toContain('Active Rep')
    expect(rows[1].textContent).toContain('Idle Rep')
  })

  it('re-fetches when the time window filter changes', async () => {
    mockedFetch.mockResolvedValue([rep({})])
    render(<RepPerformanceView />)
    await screen.findByText('Rep A')

    const lookbackSelect = screen.getAllByRole('combobox')[0]
    await userEvent.selectOptions(lookbackSelect, '30')

    expect(mockedFetch).toHaveBeenLastCalledWith(30)
  })

  it('disables CSV export when there are no reps', async () => {
    mockedFetch.mockResolvedValue([])
    render(<RepPerformanceView />)
    expect(await screen.findByText(/no reps found/i)).toBeInTheDocument()
    expect(screen.getByText(/export csv/i)).toBeDisabled()
  })
})
