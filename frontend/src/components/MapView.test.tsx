import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchAccountRecommendations, fetchProspects } from '../api'
import { leafletMock } from '../test/leafletMock'
import type { AccountRecommendation, Prospect } from '../types'
import { MapView } from './MapView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))
vi.mock('../api')

const mockedFetchAccounts = vi.mocked(fetchAccountRecommendations)
const mockedFetchProspects = vi.mocked(fetchProspects)

function account(overrides: Partial<AccountRecommendation>): AccountRecommendation {
  return {
    account_id: 1,
    account_name: 'Alpha Vineyard',
    city: 'Plant City',
    latitude: 28.1,
    longitude: -82.2,
    rep_name: 'Rep A',
    avg_sale_per_stop: 100,
    zero_sale_rate: 0,
    avg_dwell_minutes: 10,
    visits_in_window: 5,
    recommendation: 'review',
    reason: 'Needs review.',
    recommended_visit_interval_days: 30,
    next_visit_due: '2026-10-01',
    override_interval_days: null,
    override_weekday: null,
    effective_interval_days: 30,
    override_weekday_enforced: false,
    street_address: null,
    last_year_sales: null,
    grade: 'C',
    grade_action: 'Monitor',
    service_frequency: 'Monthly',
    monthly_sales: 100,
    grade_reason: 'Grade C: $100/month.',
    grade_flag: null,
    ...overrides,
  }
}

function prospect(overrides: Partial<Prospect>): Prospect {
  return {
    prospect_id: 1,
    name: 'Gamma Prospect',
    account_type: 'restaurant',
    city: 'Dover',
    latitude: 28.2,
    longitude: -82.3,
    street_address: null,
    license_series: null,
    chain: null,
    miles_from_home: 20,
    nearby_high_performer_count: 2,
    nearest_existing_stop_miles: 3,
    tier: 'high_potential',
    reason: 'Nearby high performers.',
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
  leafletMock.reset()
})

describe('MapView', () => {
  it('plots one marker per account/prospect, colored to match Status/Tier badges', async () => {
    mockedFetchAccounts.mockResolvedValue([
      account({ account_id: 1, recommendation: 'review' }),
      account({ account_id: 2, recommendation: 'maintain' }),
    ])
    mockedFetchProspects.mockResolvedValue([prospect({ tier: 'high_potential' })])

    render(<MapView />)
    // Home base + 2 accounts + 1 prospect, once data has loaded and the
    // marker-drawing effect has run.
    await waitFor(() => expect(leafletMock.circleMarkerCalls.length).toBeGreaterThanOrEqual(4))

    const reviewMarker = leafletMock.circleMarkerCalls.find((c) => c.opts.fillColor === '#dc2626')
    const maintainMarker = leafletMock.circleMarkerCalls.find((c) => c.opts.fillColor === '#2563eb')
    const prospectMarker = leafletMock.circleMarkerCalls.find((c) => c.opts.color === '#16a34a' && c.opts.dashArray)
    expect(reviewMarker?.opts).toMatchObject({ color: '#fff', weight: 2, fillOpacity: 1 })
    expect(maintainMarker).toBeDefined()
    expect(prospectMarker).toBeDefined()
    await expectNoA11yViolations()
  })

  it('hides account markers when "Show accounts" is unchecked', async () => {
    mockedFetchAccounts.mockResolvedValue([account({})])
    mockedFetchProspects.mockResolvedValue([])
    render(<MapView />)
    // Home base + 1 account, once data has loaded. Markers accumulate in
    // the mock across every redraw (never "removed"), so wait for the
    // data-loaded draw, then reset before measuring just the toggle's effect.
    await waitFor(() => expect(leafletMock.circleMarkerCalls.length).toBeGreaterThanOrEqual(2))
    leafletMock.reset()

    await userEvent.click(screen.getByLabelText(/show accounts/i))

    // Redrawn with just the home base marker.
    await waitFor(() => expect(leafletMock.circleMarkerCalls.length).toBe(1))
  })

  it('toggles a status category off and back on from its legend entry', async () => {
    mockedFetchAccounts.mockResolvedValue([
      account({ account_id: 1, recommendation: 'review' }),
      account({ account_id: 2, recommendation: 'below_target' }),
    ])
    mockedFetchProspects.mockResolvedValue([])
    render(<MapView />)
    await waitFor(() => expect(leafletMock.circleMarkerCalls.length).toBeGreaterThanOrEqual(3))
    leafletMock.reset()

    const needsReview = screen.getByRole('button', { name: /needs review/i })
    expect(needsReview).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(needsReview)

    // Home base + the below-target account; the review account is hidden.
    await waitFor(() => expect(leafletMock.circleMarkerCalls.length).toBe(2))
    expect(needsReview).toHaveAttribute('aria-pressed', 'false')
    expect(leafletMock.circleMarkerCalls.some((c) => c.opts.fillColor === '#dc2626')).toBe(false)

    leafletMock.reset()
    await userEvent.click(needsReview)
    await waitFor(() => expect(leafletMock.circleMarkerCalls.some((c) => c.opts.fillColor === '#dc2626')).toBe(true))
  })

  it('starts with low-signal prospects hidden', async () => {
    mockedFetchAccounts.mockResolvedValue([])
    mockedFetchProspects.mockResolvedValue([prospect({ tier: 'low_signal' })])
    render(<MapView />)

    const lowSignal = await screen.findByRole('button', { name: /low signal/i })
    expect(lowSignal).toHaveAttribute('aria-pressed', 'false')
    expect(leafletMock.circleMarkerCalls.some((c) => c.opts.dashArray)).toBe(false)

    await userEvent.click(lowSignal)
    await waitFor(() => expect(leafletMock.circleMarkerCalls.some((c) => c.opts.dashArray)).toBe(true))
  })

  it('shows an error message when the data fails to load', async () => {
    mockedFetchAccounts.mockRejectedValue(new Error('Failed to load recommendations (500)'))
    mockedFetchProspects.mockResolvedValue([])
    render(<MapView />)
    expect(await screen.findByText(/could not load map data/i)).toBeInTheDocument()
  })

  it('escapes account and prospect names in popups', async () => {
    mockedFetchAccounts.mockResolvedValue([account({ account_name: '<script>evil</script>' })])
    mockedFetchProspects.mockResolvedValue([])
    render(<MapView />)
    await screen.findByText(/show accounts/i)

    const popupText = leafletMock.popups.join(' ')
    expect(popupText).not.toContain('<script>')
  })
})
