import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchReps, fetchRoutes } from '../api'
import { leafletMock } from '../test/leafletMock'
import type { RepInfo, RepRoute, RouteStop } from '../types'
import { RoutesView } from './RoutesView'

vi.mock('leaflet', async () => ({ default: (await import('../test/leafletMock')).L }))
vi.mock('../api')

const mockedFetchReps = vi.mocked(fetchReps)
const mockedFetchRoutes = vi.mocked(fetchRoutes)

function stop(overrides: Partial<RouteStop>): RouteStop {
  return {
    account_id: 1,
    account_name: 'Alpha Vineyard',
    city: 'Plant City',
    latitude: 28.1,
    longitude: -82.2,
    days_since_last_visit: 10,
    recommendation: 'maintain',
    reason: 'On target.',
    distance_from_previous_miles: 5,
    stop_order: 1,
    effective_interval_days: 14,
    override_weekday: null,
    override_weekday_enforced: false,
    street_address: null,
    grade: 'B',
    grade_action: 'Maintain',
    ...overrides,
  }
}

function route(stops: RouteStop[]): RepRoute {
  return { stops, route_geometry: null }
}

const REPS: RepInfo[] = [
  { id: 1, name: 'Rep A', role: 'route_pedal', hire_date: '2024-01-01', tenure_days: 600, tenure_label: '1y 7m', agent_code: null, is_active: true, needs_review: false },
  { id: 2, name: 'Rep B', role: 'route_pedal', hire_date: '2023-01-01', tenure_days: 900, tenure_label: '2y 5m', agent_code: null, is_active: true, needs_review: false },
]

afterEach(() => {
  vi.clearAllMocks()
  leafletMock.reset()
})

describe('RoutesView', () => {
  it('renders each rep as a route card with its stop count and tenure', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchRoutes.mockResolvedValue({
      'Rep A': route([stop({ account_name: 'Alpha Vineyard' })]),
      'Rep B': route([]),
    })
    render(<RoutesView />)

    expect(await screen.findByText('Alpha Vineyard')).toBeInTheDocument()
    expect(screen.getByText(/with company: 1y 7m/i)).toBeInTheDocument()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchRoutes.mockRejectedValue(new Error('Failed to load routes (500)'))
    render(<RoutesView />)
    expect(await screen.findByText(/failed to load routes/i)).toBeInTheDocument()
  })

  it('filters route cards by the rep pill', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchRoutes.mockResolvedValue({
      'Rep A': route([stop({ account_name: 'Alpha Vineyard' })]),
      'Rep B': route([stop({ account_name: 'Beta Farm' })]),
    })
    render(<RoutesView />)
    await screen.findByText('Alpha Vineyard')
    expect(screen.getByText('Beta Farm')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Rep A' }))

    expect(screen.getByText('Alpha Vineyard')).toBeInTheDocument()
    expect(screen.queryByText('Beta Farm')).not.toBeInTheDocument()
  })

  it('leaves a former rep out of All Reps but keeps their pill', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchRoutes.mockResolvedValue({
      'Rep A': route([stop({ account_name: 'Alpha Vineyard' })]),
      'Former rep (0004)': route([stop({ account_id: 9, account_name: 'Orphan Store' })]),
    })
    render(<RoutesView />)
    await screen.findByText('Alpha Vineyard')
    expect(screen.queryByText('Orphan Store')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Former rep (0004)' }))
    expect(screen.getByText('Orphan Store')).toBeInTheDocument()
  })

  it('groups each rep route under day headings', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchRoutes.mockResolvedValue({
      'Rep A': route([
        stop({ account_id: 1, account_name: 'Alpha Vineyard', stop_order: 1, day: 1 }),
        stop({ account_id: 2, account_name: 'Beta Farm', stop_order: 2, day: 1 }),
        stop({ account_id: 3, account_name: 'Gamma Market', stop_order: 3, day: 2 }),
      ]),
    })
    render(<RoutesView />)
    await screen.findByText('Alpha Vineyard')
    expect(screen.getByText('Day 1')).toBeInTheDocument()
    expect(screen.getByText('Day 2')).toBeInTheDocument()
    expect(screen.getByText('(2 stops)', { exact: false })).toBeInTheDocument()
  })

  it('shows the rep schedule, real dates, and stops that did not fit', async () => {
    mockedFetchReps.mockResolvedValue(REPS)
    mockedFetchRoutes.mockResolvedValue({
      'Rep A': {
        stops: [stop({ account_name: 'Alpha Vineyard', day: 1, day_label: 'Thu Oct 1' })],
        route_geometry: null,
        overflow: [stop({ account_id: 7, account_name: 'Later Market', grade: 'C', grade_action: 'Monitor' })],
        schedule: 'Usually works Mon/Tue/Thu, about 7-10 stops a day.',
        capacity: 30,
      },
    })
    render(<RoutesView />)

    expect(await screen.findByText('Thu Oct 1')).toBeInTheDocument()
    expect(screen.getByText(/usually works mon\/tue\/thu/i)).toBeInTheDocument()
    expect(screen.getByText(/1 more due stop didn't fit/i)).toBeInTheDocument()
    expect(screen.getByText('Later Market')).toBeInTheDocument()
  })

  it('shows a hint and disables CSV export when no stops are due', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchRoutes.mockResolvedValue({})
    render(<RoutesView />)
    expect(await screen.findByText(/no stops are due/i)).toBeInTheDocument()
    expect(screen.getByText(/export csv/i)).toBeDisabled()
  })
})
