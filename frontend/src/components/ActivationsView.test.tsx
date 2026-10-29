import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchActivationCandidates } from '../api'
import type { ActivationCandidate } from '../types'
import { ActivationsView } from './ActivationsView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchActivationCandidates)

function candidate(overrides: Partial<ActivationCandidate>): ActivationCandidate {
  return {
    area_label: 'Near Plant City',
    latitude: 28.03,
    longitude: -82.15,
    account_count: 4,
    avg_sale_per_stop: 180,
    accounts_flagged_increase_frequency: 2,
    reason: '4 active accounts within roughly 5 miles of each other, averaging $180/stop.',
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('ActivationsView', () => {
  it('renders fetched activation candidates ranked with their area label', async () => {
    mockedFetch.mockResolvedValue([candidate({})])
    render(<ActivationsView />)
    expect(await screen.findByText(/#1 Near Plant City/)).toBeInTheDocument()
    expect(screen.getByText('$180/stop')).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetch.mockRejectedValue(new Error('Failed to load activation candidates (500)'))
    render(<ActivationsView />)
    expect(await screen.findByText(/failed to load activation candidates/i)).toBeInTheDocument()
  })

  it('shows a hint instead of a list when there are no candidates', async () => {
    mockedFetch.mockResolvedValue([])
    render(<ActivationsView />)
    expect(await screen.findByText(/no cluster of accounts currently meets/i)).toBeInTheDocument()
    expect(screen.getByText(/export csv/i)).toBeDisabled()
  })

  it('re-fetches when the time window filter changes', async () => {
    mockedFetch.mockResolvedValue([candidate({})])
    render(<ActivationsView />)
    await screen.findByText(/#1 Near Plant City/)

    await userEvent.selectOptions(screen.getByRole('combobox'), '30')

    expect(mockedFetch).toHaveBeenLastCalledWith(30)
  })

  it('only mentions accounts flagged for increased frequency when there are any', async () => {
    mockedFetch.mockResolvedValue([candidate({ accounts_flagged_increase_frequency: 0 })])
    render(<ActivationsView />)
    await screen.findByText(/#1 Near Plant City/)
    expect(screen.queryByText(/flagged for increased frequency/)).not.toBeInTheDocument()
  })
})
