import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAccountRecommendations, fetchOverdueAccounts, fetchPolicy, updateAccountOverride } from '../api'
import type { AccountRecommendation, OverdueAccounts, Policy } from '../types'
import { Dashboard } from './Dashboard'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchAccountRecommendations)
const mockedUpdateOverride = vi.mocked(updateAccountOverride)

function row(overrides: Partial<AccountRecommendation>): AccountRecommendation {
  return {
    account_id: 1,
    account_name: 'Alpha Vineyard',
    city: 'Plant City',
    latitude: 28.0,
    longitude: -82.1,
    rep_name: 'Rep A',
    avg_sale_per_stop: 100,
    zero_sale_rate: 0,
    avg_dwell_minutes: 10,
    visits_in_window: 5,
    recommendation: 'maintain',
    reason: 'On target.',
    recommended_visit_interval_days: 14,
    next_visit_due: '2026-09-17',
    override_interval_days: null,
    override_weekday: null,
    effective_interval_days: 14,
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

const NO_OVERDUE: OverdueAccounts = { as_of: '2026-09-30', visits_imported_through: '2026-09-29', import_age_days: 1, stale_import: false, overdue: [], not_visited: [] }

beforeEach(() => {
  vi.mocked(fetchPolicy).mockResolvedValue({ target_sale_per_stop: 120 } as Policy)
  vi.mocked(fetchOverdueAccounts).mockResolvedValue(NO_OVERDUE)
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('Dashboard', () => {
  describe('overdue accounts (S-2.4)', () => {
    function overdue(name: string, rep: string, days: number) {
      return {
        account_id: days,
        account_name: name,
        city: 'Dover',
        rep_name: rep,
        grade: 'A',
        interval_days: 7,
        last_visit_date: '2026-09-10',
        due_date: '2026-09-17',
        days_overdue: days,
      }
    }

    it('flags a weekly account ten days on as 3 days overdue and not a monthly one at twenty (TC-2.4.1)', async () => {
      mockedFetch.mockResolvedValue([
        row({ account_id: 1, account_name: 'Weekly Store', days_overdue: 3, last_visit_date: '2026-09-20' }),
        row({ account_id: 2, account_name: 'Monthly Store', days_overdue: 0, last_visit_date: '2026-09-10' }),
        row({ account_id: 3, account_name: 'On Demand Store', days_overdue: null }),
      ])
      render(<Dashboard />)

      const weekly = (await screen.findByText('Weekly Store')).closest('tr') as HTMLElement
      expect(weekly).toHaveTextContent('3 days overdue')
      expect(screen.getByText('Monthly Store').closest('tr')).not.toHaveTextContent('overdue')
      expect(screen.getByText('On Demand Store').closest('tr')).not.toHaveTextContent('overdue')

      // Most overdue first.
      await userEvent.click(screen.getByRole('columnheader', { name: /Overdue/ }))
      const names = screen.getAllByRole('row').slice(1).map((r) => r.querySelector('td')?.textContent)
      expect(names[0]).toBe('Weekly Store')
      await expectNoA11yViolations()
    })

    it('lists every overdue account, the ones not visited yet, and says when visits were last imported', async () => {
      mockedFetch.mockResolvedValue([row({})])
      vi.mocked(fetchOverdueAccounts).mockResolvedValue({
        ...NO_OVERDUE,
        visits_imported_through: '2026-09-09',
        import_age_days: 21,
        stale_import: true,
        overdue: [overdue('Long Forgotten', 'Rep A', 106), overdue('Bit Late', 'Rep B', 2)],
        not_visited: [{ account_id: 9, account_name: 'Brand New', city: 'Dover', rep_name: 'Rep A', grade: 'TBD', interval_days: null }],
      })
      render(<Dashboard />)

      await userEvent.click(await screen.findByText('Overdue (2)'))
      expect(screen.getByText('106 days overdue')).toBeInTheDocument()
      expect(screen.getByText('2 days overdue')).toBeInTheDocument()
      expect(screen.getByText(/Visits imported through Sep 9 \(21 days ago\)/)).toBeInTheDocument()
      expect(screen.getByText('Brand New')).toBeInTheDocument()
      await expectNoA11yViolations()
    })

    it("narrows the list to the rep picked in the rep pills", async () => {
      mockedFetch.mockResolvedValue([row({ rep_name: 'Rep A' }), row({ account_id: 2, account_name: 'Beta', rep_name: 'Rep B' })])
      vi.mocked(fetchOverdueAccounts).mockResolvedValue({
        ...NO_OVERDUE,
        overdue: [overdue('Long Forgotten', 'Rep A', 106), overdue('Bit Late', 'Rep B', 2)],
      })
      render(<Dashboard />)
      await screen.findByText('Overdue (2)')

      await userEvent.click(screen.getByRole('button', { name: 'Rep B' }))

      expect(screen.getByText('Overdue (1)')).toBeInTheDocument()
    })

    it('shows nothing when no account is overdue', async () => {
      mockedFetch.mockResolvedValue([row({})])
      render(<Dashboard />)
      await screen.findByText('Alpha Vineyard')

      expect(screen.queryByText(/^Overdue \(/)).not.toBeInTheDocument()
    })
  })

  it('shows a loading state, then renders fetched accounts', async () => {
    mockedFetch.mockResolvedValue([row({})])
    render(<Dashboard />)
    expect(screen.getByText(/loading recommendations/i)).toBeInTheDocument()
    expect(await screen.findByText('Alpha Vineyard')).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('shows the $/stop target the backend policy sets, and no number until it loads', async () => {
    mockedFetch.mockResolvedValue([row({})])
    vi.mocked(fetchPolicy).mockResolvedValue({ target_sale_per_stop: 150 } as Policy)
    render(<Dashboard />)
    expect(await screen.findByText('Avg $ / Stop (target $150)')).toBeInTheDocument()
    expect(screen.queryByText(/target \$120/)).not.toBeInTheDocument()
  })

  it('still shows the cards when the policy cannot be loaded', async () => {
    mockedFetch.mockResolvedValue([row({})])
    vi.mocked(fetchPolicy).mockRejectedValue(new Error('Failed to load policy (500)'))
    render(<Dashboard />)
    await screen.findByText('Alpha Vineyard')
    expect(screen.getByText('Avg $ / Stop', { selector: '.card-label' })).toBeInTheDocument()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetch.mockRejectedValue(new Error('Failed to load recommendations (500)'))
    render(<Dashboard />)
    expect(await screen.findByText(/failed to load recommendations/i)).toBeInTheDocument()
  })

  it('filters rows by the search box (account name or city)', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 1, account_name: 'Alpha Vineyard', city: 'Plant City' }),
      row({ account_id: 2, account_name: 'Beta Farm', city: 'Dover' }),
    ])
    render(<Dashboard />)
    await screen.findByText('Alpha Vineyard')

    const search = screen.getByPlaceholderText(/search account or city/i)
    await userEvent.type(search, 'Dover')

    expect(screen.getByText('Beta Farm')).toBeInTheDocument()
    expect(screen.queryByText('Alpha Vineyard')).not.toBeInTheDocument()
  })

  it('defaults to worst-status-first (Needs Review before On Target)', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 1, account_name: 'On Target Co', recommendation: 'maintain' }),
      row({ account_id: 2, account_name: 'Review Me Co', recommendation: 'review' }),
    ])
    render(<Dashboard />)
    await screen.findByText('On Target Co')

    const names = screen.getAllByRole('row').slice(1).map((r) => r.textContent)
    const reviewIndex = names.findIndex((t) => t?.includes('Review Me Co'))
    const maintainIndex = names.findIndex((t) => t?.includes('On Target Co'))
    expect(reviewIndex).toBeLessThan(maintainIndex)
  })

  it('cycles the Status column through all five pinned categories on repeated clicks', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 1, account_name: 'Review Co', recommendation: 'review' }),
      row({ account_id: 2, account_name: 'Below Co', recommendation: 'below_target' }),
      row({ account_id: 3, account_name: 'Maintain Co', recommendation: 'maintain' }),
      row({ account_id: 4, account_name: 'Increase Co', recommendation: 'increase_frequency' }),
      row({
        account_id: 5,
        account_name: 'OnDemand Co',
        recommendation: 'on_demand',
        recommended_visit_interval_days: null,
        next_visit_due: null,
      }),
    ])
    render(<Dashboard />)
    await screen.findByText('Review Co')

    const statusHeader = screen.getByRole('columnheader', { name: /status/i })
    // Already pinned to 'on_demand' by default (ACTION_ORDER's first,
    // most-severe entry); click four more times to cycle through
    // review -> below_target -> maintain -> increase_frequency.
    await waitFor(() => {
      const first = screen.getAllByRole('row')[1]
      expect(first.textContent).toContain('OnDemand Co')
    })
    await userEvent.click(statusHeader)
    await waitFor(() => {
      const first = screen.getAllByRole('row')[1]
      expect(first.textContent).toContain('Review Co')
    })
    await userEvent.click(statusHeader)
    await waitFor(() => {
      const first = screen.getAllByRole('row')[1]
      expect(first.textContent).toContain('Below Co')
    })
    await userEvent.click(statusHeader)
    await waitFor(() => {
      const first = screen.getAllByRole('row')[1]
      expect(first.textContent).toContain('Maintain Co')
    })
    await userEvent.click(statusHeader)
    await waitFor(() => {
      const first = screen.getAllByRole('row')[1]
      expect(first.textContent).toContain('Increase Co')
    })
  })

  it('disables CSV export when no rows match the filters', async () => {
    mockedFetch.mockResolvedValue([row({ account_name: 'Alpha Vineyard' })])
    render(<Dashboard />)
    await screen.findByText('Alpha Vineyard')

    const search = screen.getByPlaceholderText(/search account or city/i)
    await userEvent.type(search, 'no such account')

    expect(screen.getByText(/export csv/i)).toBeDisabled()
  })

  it('shows last year QuickBooks sales, or a dash when there is no history', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 1, account_name: 'History Co', last_year_sales: 3803.4 }),
      row({ account_id: 2, account_name: 'Brand New Co', last_year_sales: null }),
    ])
    render(<Dashboard />)
    await screen.findByText('History Co')

    expect(screen.getByRole('columnheader', { name: /last year/i })).toBeInTheDocument()
    const historyRow = screen.getByText('History Co').closest('tr')!
    expect(historyRow.textContent).toContain('$3,803')
    const newRow = screen.getByText('Brand New Co').closest('tr')!
    expect(newRow.textContent).toContain('--')
  })

  it('shows each account grade in the sponsor vocabulary and filters by grade', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 1, account_name: 'Top Co', grade: 'A', grade_action: 'Grow', grade_reason: 'Grade A: $450/month.' }),
      row({ account_id: 2, account_name: 'Quiet Co', grade: 'D', grade_action: 'Call Only', next_visit_due: null }),
    ])
    render(<Dashboard />)
    await screen.findByText('Top Co')

    expect(screen.getByText('A · Grow')).toBeInTheDocument()
    expect(screen.getByText('D · Call Only')).toBeInTheDocument()
    expect(screen.getByText('Grade A: $450/month.')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText(/filter by grade/i), 'D')

    expect(screen.queryByText('Top Co')).not.toBeInTheDocument()
    expect(screen.getByText('Quiet Co')).toBeInTheDocument()
  })

  it('autosaves the interval when the days box loses focus, then the weekday as soon as it is picked', async () => {
    mockedFetch.mockResolvedValue([row({ account_id: 7, account_name: 'Pinnable Co' })])
    mockedUpdateOverride.mockResolvedValue(undefined)
    render(<Dashboard />)
    await screen.findByText('Pinnable Co')

    await userEvent.type(screen.getByLabelText(/pinned interval days for pinnable co/i), '21')
    await userEvent.tab()
    await waitFor(() => {
      expect(mockedUpdateOverride).toHaveBeenCalledWith(7, { override_interval_days: 21, override_weekday: null })
    })
    expect(await screen.findByText('✓ Saved')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText(/pinned weekday for pinnable co/i), 'Wednesday')
    await waitFor(() => {
      expect(mockedUpdateOverride).toHaveBeenLastCalledWith(7, { override_interval_days: 21, override_weekday: 2 })
    })
    expect(mockedUpdateOverride).toHaveBeenCalledTimes(2)
  })

  it('saves the days box on Enter', async () => {
    mockedFetch.mockResolvedValue([row({ account_id: 7, account_name: 'Pinnable Co' })])
    mockedUpdateOverride.mockResolvedValue(undefined)
    render(<Dashboard />)
    await screen.findByText('Pinnable Co')

    await userEvent.type(screen.getByLabelText(/pinned interval days for pinnable co/i), '10{Enter}')

    await waitFor(() => {
      expect(mockedUpdateOverride).toHaveBeenCalledWith(7, { override_interval_days: 10, override_weekday: null })
    })
  })

  it('does not save when the value did not change', async () => {
    mockedFetch.mockResolvedValue([
      row({ account_id: 7, account_name: 'Pinnable Co', override_interval_days: 21, override_weekday: null }),
    ])
    render(<Dashboard />)
    await screen.findByText('Pinnable Co')

    await userEvent.click(screen.getByLabelText(/pinned interval days for pinnable co/i))
    await userEvent.tab()

    expect(mockedUpdateOverride).not.toHaveBeenCalled()
  })

  it('rejects an invalid interval instead of saving it', async () => {
    mockedFetch.mockResolvedValue([row({ account_id: 7, account_name: 'Pinnable Co' })])
    render(<Dashboard />)
    await screen.findByText('Pinnable Co')

    await userEvent.type(screen.getByLabelText(/pinned interval days for pinnable co/i), '0')
    await userEvent.tab()

    expect(await screen.findByText(/whole number of 1 or more/i)).toBeInTheDocument()
    expect(mockedUpdateOverride).not.toHaveBeenCalled()
  })

  it('shows an error if saving an override fails', async () => {
    mockedFetch.mockResolvedValue([row({ account_id: 7, account_name: 'Pinnable Co' })])
    mockedUpdateOverride.mockRejectedValue(new Error('Failed to update override (500)'))
    render(<Dashboard />)
    await screen.findByText('Pinnable Co')

    await userEvent.type(screen.getByLabelText(/pinned interval days for pinnable co/i), '5')
    await userEvent.tab()

    expect(await screen.findByText(/failed to update override/i)).toBeInTheDocument()
  })
})
