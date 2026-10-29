import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchProspects } from '../api'
import type { Prospect } from '../types'
import { ProspectsView } from './ProspectsView'
import { expectNoA11yViolations } from '../test/axe'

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
    street_address: null,
    license_series: null,
    chain: null,
    miles_from_home: 4.2,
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
    await expectNoA11yViolations()
  })

  it('searches by name, city, or address', async () => {
    mockedFetch.mockResolvedValue([
      prospect({ prospect_id: 1, name: 'Alpha Restaurant', city: 'Plant City' }),
      prospect({ prospect_id: 2, name: 'Beta Tavern', city: 'Lakeland', street_address: '9 Lake Shore Dr' }),
    ])
    render(<ProspectsView />)
    await screen.findByText('Alpha Restaurant')

    await userEvent.type(screen.getByLabelText('Search prospects'), 'lake shore')

    expect(screen.queryByText('Alpha Restaurant')).not.toBeInTheDocument()
    expect(screen.getByText('Beta Tavern')).toBeInTheDocument()
  })

  it('pages through large prospect lists', async () => {
    mockedFetch.mockResolvedValue(
      Array.from({ length: 250 }, (_, i) =>
        prospect({ prospect_id: i, name: `Prospect ${String(i).padStart(3, '0')}`, license_series: '4COP' }),
      ),
    )
    render(<ProspectsView />)
    await screen.findByText(/250 prospects/)
    expect(screen.getByText('Showing 200 of 250')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Show 50 more' }))

    expect(screen.queryByText(/Showing/)).not.toBeInTheDocument()
  })

  it('shows the next step and links to act on a prospect', async () => {
    mockedFetch.mockResolvedValue([
      prospect({ next_step: 'Carlos already stops at Bottles Pub, 0.4 mi away -- drop in with samples.' }),
    ])
    render(<ProspectsView />)

    expect(await screen.findByText(/carlos already stops at bottles pub/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Directions' })).toHaveAttribute('target', '_blank')
    expect(screen.getByRole('link', { name: 'Map' }).getAttribute('href')).toContain('google.com/maps')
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
