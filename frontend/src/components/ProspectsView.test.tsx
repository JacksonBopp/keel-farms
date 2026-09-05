import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchProspects } from '../api'
import type { Prospect } from '../types'
import { ProspectsView } from './ProspectsView'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchProspects)

function prospect(overrides: Partial<Prospect>): Prospect {
  return {
    prospect_id: 1,
    name: 'Alpha Restaurant',
    account_type: 'restaurant',
    city: 'Plant City',
    latitude: 28.0,
    longitude: -82.1,
    nearby_high_performer_count: 3,
    nearest_existing_stop_miles: 2.5,
    tier: 'high_potential',
    reason: 'Nearby high performers of the same type.',
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('ProspectsView', () => {
  it('renders fetched prospects', async () => {
    mockedFetch.mockResolvedValue([prospect({})])
    render(<ProspectsView />)
    expect(await screen.findByText('Alpha Restaurant')).toBeInTheDocument()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetch.mockRejectedValue(new Error('Failed to load prospects (500)'))
    render(<ProspectsView />)
    expect(await screen.findByText(/failed to load prospects/i)).toBeInTheDocument()
  })

  it('filters by tier', async () => {
    mockedFetch.mockResolvedValue([
      prospect({ prospect_id: 1, name: 'High Co', tier: 'high_potential' }),
      prospect({ prospect_id: 2, name: 'Low Co', tier: 'low_signal' }),
    ])
    render(<ProspectsView />)
    await screen.findByText('High Co')

    const tierSelect = screen.getAllByRole('combobox')[0]
    await userEvent.selectOptions(tierSelect, 'low_signal')

    expect(screen.getByText('Low Co')).toBeInTheDocument()
    expect(screen.queryByText('High Co')).not.toBeInTheDocument()
  })

  it('shows an N/A placeholder for prospects with unknown distance to nearest stop', async () => {
    mockedFetch.mockResolvedValue([prospect({ nearest_existing_stop_miles: null })])
    render(<ProspectsView />)
    await screen.findByText('Alpha Restaurant')
    expect(screen.getByText('N/A')).toBeInTheDocument()
  })

  it('disables CSV export when no prospects match the filters', async () => {
    mockedFetch.mockResolvedValue([prospect({ tier: 'high_potential' })])
    render(<ProspectsView />)
    await screen.findByText('Alpha Restaurant')

    const tierSelect = screen.getAllByRole('combobox')[0]
    await userEvent.selectOptions(tierSelect, 'low_signal')

    expect(screen.getByText(/export csv/i)).toBeDisabled()
  })
})
