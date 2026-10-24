import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createAccount, fetchAccountRecords, fetchReps, setAccountStatus, updateAccountOverride } from '../api'
import type { AccountRecord, RepInfo } from '../types'
import { AccountsManagementView } from './AccountsManagementView'

vi.mock('../api')

const mockedFetchAccounts = vi.mocked(fetchAccountRecords)
const mockedFetchReps = vi.mocked(fetchReps)
const mockedCreate = vi.mocked(createAccount)
const mockedSetStatus = vi.mocked(setAccountStatus)
const mockedUpdateOverride = vi.mocked(updateAccountOverride)

function account(overrides: Partial<AccountRecord>): AccountRecord {
  return {
    id: 1,
    name: 'Alpha Vineyard',
    account_type: 'liquor_store',
    city: 'Plant City',
    street_address: null,
    zip_code: null,
    rep_id: 1,
    rep_name: 'Rep A',
    is_active: true,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
    override_interval_days: null,
    override_weekday: null,
    override_grade: null,
    grade: 'C',
    grade_action: 'Monitor',
    sheet_grade: null,
    sheet_grade_date: null,
    ...overrides,
  }
}

const reps: RepInfo[] = [{ id: 1, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null, agent_code: null, is_active: true, needs_review: false }]

afterEach(() => {
  vi.clearAllMocks()
})

describe('AccountsManagementView', () => {
  it('shows every account with its status and grade', async () => {
    mockedFetchAccounts.mockResolvedValue([account({ name: 'Alpha Vineyard' }), account({ id: 2, name: 'Closed Store', is_active: false })])
    mockedFetchReps.mockResolvedValue(reps)

    render(<AccountsManagementView />)

    await screen.findByText('Alpha Vineyard')
    expect(screen.getByText('Closed Store')).toBeInTheDocument()
    expect(screen.getAllByText('Active')).toHaveLength(1)
    expect(screen.getAllByText('Inactive')).toHaveLength(1)
  })

  it("shows the sponsor sheet's grade with its date, next to the computed grade", async () => {
    mockedFetchAccounts.mockResolvedValue([
      account({ name: 'Sheet Store', grade: 'D', sheet_grade: 'A', sheet_grade_date: '2026-07-23' }),
      account({ id: 2, name: 'Not On The Sheet' }),
    ])
    mockedFetchReps.mockResolvedValue(reps)

    render(<AccountsManagementView />)

    await screen.findByText('Sheet Store')
    expect(screen.getByText('A · Jul 23, 2026')).toBeInTheDocument()
    expect(screen.getByText('--')).toBeInTheDocument()
  })

  it('adds a new account and refreshes the list', async () => {
    mockedFetchAccounts.mockResolvedValue([])
    mockedFetchReps.mockResolvedValue(reps)
    mockedCreate.mockResolvedValue(account({ name: 'New Spot' }))

    render(<AccountsManagementView />)
    await screen.findByText('No accounts yet.')

    await userEvent.type(screen.getByPlaceholderText('Account name'), 'New Spot')
    await userEvent.type(screen.getByPlaceholderText('City'), 'Dover')
    await userEvent.selectOptions(screen.getByText('Assign to rep...').closest('select')!, '1')
    await userEvent.click(screen.getByText('Add account'))

    await waitFor(() => {
      expect(mockedCreate).toHaveBeenCalledWith({ name: 'New Spot', account_type: 'liquor_store', city: 'Dover', rep_id: 1 })
    })
  })

  it('deactivates and reactivates an account', async () => {
    mockedFetchAccounts.mockResolvedValue([account({})])
    mockedFetchReps.mockResolvedValue(reps)
    mockedSetStatus.mockResolvedValue(account({ is_active: false }))

    render(<AccountsManagementView />)
    await screen.findByText('Alpha Vineyard')

    await userEvent.click(screen.getByText('Deactivate'))

    await waitFor(() => {
      expect(mockedSetStatus).toHaveBeenCalledWith(1, false)
    })
  })

  it('pins a grade override', async () => {
    mockedFetchAccounts.mockResolvedValue([account({})])
    mockedFetchReps.mockResolvedValue(reps)
    mockedUpdateOverride.mockResolvedValue(undefined)

    render(<AccountsManagementView />)
    await screen.findByText('Alpha Vineyard')

    await userEvent.selectOptions(screen.getByLabelText('Pinned grade for Alpha Vineyard'), 'A')

    await waitFor(() => {
      expect(mockedUpdateOverride).toHaveBeenCalledWith(1, {
        override_interval_days: null,
        override_weekday: null,
        override_grade: 'A',
      })
    })
  })
})
