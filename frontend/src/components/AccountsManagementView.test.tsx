import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createAccount, fetchAccountRecords, fetchGradeHistory, fetchReps, setAccountStatus, updateAccountOverride, updateAccountReceiving } from '../api'
import type { AccountRecord, GradeHistoryEntry, RepInfo } from '../types'
import { AccountsManagementView } from './AccountsManagementView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetchAccounts = vi.mocked(fetchAccountRecords)
const mockedFetchReps = vi.mocked(fetchReps)
const mockedCreate = vi.mocked(createAccount)
const mockedSetStatus = vi.mocked(setAccountStatus)
const mockedUpdateOverride = vi.mocked(updateAccountOverride)
const mockedFetchHistory = vi.mocked(fetchGradeHistory)
const mockedReceiving = vi.mocked(updateAccountReceiving)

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
    grade_reason: 'Grade C: $100/month.',
    grade_flag: null,
    sheet_grade: null,
    sheet_grade_date: null,
    ...overrides,
  }
}

function historyEntry(overrides: Partial<GradeHistoryEntry>): GradeHistoryEntry {
  return {
    id: 1,
    account_id: 1,
    account_name: 'Alpha Vineyard',
    recorded_on: '2026-07-23',
    grade: 'A',
    previous_grade: null,
    flag: null,
    monthly_sales: 450,
    reason: 'Grade A: $450/month.',
    cause: 'first',
    import_batch_id: 1,
    ...overrides,
  }
}

const reps: RepInfo[] = [{ id: 1, name: 'Rep A', role: 'route_pedal', hire_date: null, tenure_days: null, tenure_label: null, agent_code: null, is_active: true, needs_review: false }]

afterEach(() => {
  vi.clearAllMocks()
})

describe('AccountsManagementView', () => {
  it("records when a store takes visits, and shows it in the table (S-3.11)", async () => {
    mockedFetchAccounts.mockResolvedValue([
      account({ id: 1, name: 'Alpha Vineyard', blocked_weekdays: [0], receiving_start: '09:00', receiving_end: '14:30' }),
    ])
    mockedFetchReps.mockResolvedValue([])
    mockedReceiving.mockResolvedValue()
    render(<AccountsManagementView />)

    expect(await screen.findByText('Closed Mon · 9:00 am - 2:30 pm')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Delivery hours of Alpha Vineyard' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Closed Fri' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save hours' }))

    expect(mockedReceiving).toHaveBeenCalledWith(1, {
      blocked_weekdays: [0, 4],
      receiving_start: '09:00',
      receiving_end: '14:30',
    })
    await expectNoA11yViolations()
  })

  it('shows every account with its status and grade', async () => {
    mockedFetchAccounts.mockResolvedValue([account({ name: 'Alpha Vineyard' }), account({ id: 2, name: 'Closed Store', is_active: false })])
    mockedFetchReps.mockResolvedValue(reps)

    render(<AccountsManagementView />)

    await screen.findByText('Alpha Vineyard')
    expect(screen.getByText('Closed Store')).toBeInTheDocument()
    expect(screen.getAllByText('Active')).toHaveLength(1)
    expect(screen.getAllByText('Inactive')).toHaveLength(1)
    await expectNoA11yViolations()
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

  it('flags a grade that is being watched or just dropped', async () => {
    mockedFetchAccounts.mockResolvedValue([
      account({ name: 'Slipping', grade: 'A', grade_flag: 'watching', grade_reason: 'Grade A, watching: $380/month.' }),
      account({ id: 2, name: 'Fallen', grade: 'C', grade_flag: 'falling_fast' }),
      account({ id: 3, name: 'Steady' }),
    ])
    mockedFetchReps.mockResolvedValue(reps)

    render(<AccountsManagementView />)

    expect(await screen.findByText('Watching')).toHaveAttribute('title', 'Grade A, watching: $380/month.')
    expect(screen.getByText('Falling fast')).toBeInTheDocument()
    expect(screen.queryByText('Dropped a grade')).not.toBeInTheDocument()
  })

  it("opens an account's grade history, newest first", async () => {
    mockedFetchAccounts.mockResolvedValue([account({})])
    mockedFetchReps.mockResolvedValue(reps)
    mockedFetchHistory.mockResolvedValue([
      historyEntry({ id: 3, recorded_on: '2026-09-10', grade: 'B', previous_grade: 'A', flag: 'dropped', cause: 'import', reason: 'Down from A.' }),
      historyEntry({ id: 2, recorded_on: '2026-08-20', grade: 'A', previous_grade: 'A', flag: 'watching', cause: 'import' }),
      historyEntry({ id: 1, cause: 'manager' }),
    ])

    render(<AccountsManagementView />)
    await userEvent.click(await screen.findByRole('button', { name: 'Grade history of Alpha Vineyard' }))

    const table = await screen.findByRole('table', { name: 'Grade history' })
    expect(mockedFetchHistory).toHaveBeenCalledWith(1)
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => r.textContent)).toEqual([
      'Sep 10, 2026A → B Dropped a grade$450ImportDown from A.',
      'Aug 20, 2026A Watching$450ImportGrade A: $450/month.',
      'Jul 23, 2026A $450ManagerGrade A: $450/month.',
    ])
  })

  it('says when no grade has been recorded yet', async () => {
    mockedFetchAccounts.mockResolvedValue([account({})])
    mockedFetchReps.mockResolvedValue(reps)
    mockedFetchHistory.mockResolvedValue([])

    render(<AccountsManagementView />)
    await userEvent.click(await screen.findByRole('button', { name: 'Grade history of Alpha Vineyard' }))

    expect(await screen.findByText('No grades recorded yet -- the next import records one.')).toBeInTheDocument()
  })
})
