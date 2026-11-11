import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  createAccount,
  fetchAccountRecords,
  fetchAccountsNeedingRep,
  fetchGradeHistory,
  fetchReps,
  reassignAccounts,
  setAccountStatus,
  updateAccountOverride,
  updateAccountReceiving,
  updateAccountRep,
} from '../api'
import type { AccountNeedingRep, AccountRecord, GradeHistoryEntry, RepInfo } from '../types'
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

beforeEach(() => {
  vi.mocked(fetchAccountsNeedingRep).mockResolvedValue([])
})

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

  describe('who owns an account (S-3.3)', () => {
    const team: RepInfo[] = [
      { ...reps[0] },
      { ...reps[0], id: 2, name: 'Rep B' },
      { ...reps[0], id: 3, name: 'Former Rep', is_active: false },
    ]

    function needing(overrides: Partial<AccountNeedingRep>): AccountNeedingRep {
      return {
        account_id: 5,
        account_name: 'Orphaned Store',
        city: 'Lakeland',
        rep_id: 3,
        rep_name: 'Former Rep',
        suggested_rep_id: 2,
        suggested_rep_name: 'Rep B',
        suggestion_reason: 'Visited it 4 times.',
        ...overrides,
      }
    }

    it("changes an account's rep from its row, offering only active reps", async () => {
      mockedFetchAccounts.mockResolvedValue([account({})])
      mockedFetchReps.mockResolvedValue(team)
      vi.mocked(updateAccountRep).mockResolvedValue(account({ rep_id: 2, rep_name: 'Rep B' }))
      render(<AccountsManagementView />)

      const select = await screen.findByRole('combobox', { name: 'Rep for Alpha Vineyard' })
      expect(within(select).queryByRole('option', { name: /former rep/i })).not.toBeInTheDocument()
      await userEvent.selectOptions(select, '2')

      expect(updateAccountRep).toHaveBeenCalledWith(1, 2)
      await waitFor(() => expect(mockedFetchAccounts).toHaveBeenCalledTimes(2))
    })

    it('shows a rep who has left as the current owner, but not as a choice', async () => {
      mockedFetchAccounts.mockResolvedValue([account({ rep_id: 3, rep_name: 'Former Rep' })])
      mockedFetchReps.mockResolvedValue(team)
      render(<AccountsManagementView />)

      const select = await screen.findByRole('combobox', { name: 'Rep for Alpha Vineyard' })
      expect(within(select).getByRole('option', { name: 'Former Rep (left)' })).toBeDisabled()
      // Nor can a new account be given to them.
      expect(
        within(screen.getByRole('combobox', { name: 'Rep for the new account' })).queryByRole('option', {
          name: 'Former Rep',
        }),
      ).not.toBeInTheDocument()
    })

    it('lists accounts whose rep has left with a suggested owner, and assigns them', async () => {
      mockedFetchAccounts.mockResolvedValue([account({ id: 5, name: 'Orphaned Store', rep_id: 3, rep_name: 'Former Rep' })])
      mockedFetchReps.mockResolvedValue(team)
      vi.mocked(fetchAccountsNeedingRep).mockResolvedValue([
        needing({}),
        needing({
          account_id: 6,
          account_name: 'No Clues Store',
          suggested_rep_id: null,
          suggested_rep_name: null,
          suggestion_reason: null,
        }),
      ])
      vi.mocked(reassignAccounts).mockResolvedValue([])
      render(<AccountsManagementView />)

      const panel = await screen.findByRole('region', { name: /2 active accounts belong to a rep who has left/i })
      await userEvent.click(within(panel).getByRole('button', { name: 'Assign reps' }))
      expect(within(panel).getByText('Visited it 4 times.')).toBeInTheDocument()
      expect(within(panel).getByText('No suggestion -- pick a rep.')).toBeInTheDocument()
      expect(within(panel).getByRole('combobox', { name: 'New rep for Orphaned Store' })).toHaveValue('2')
      expect(within(panel).getByRole('button', { name: 'Assign No Clues Store' })).toBeDisabled()
      await expectNoA11yViolations()

      await userEvent.click(within(panel).getByRole('button', { name: 'Assign Orphaned Store' }))
      expect(reassignAccounts).toHaveBeenLastCalledWith([{ account_id: 5, rep_id: 2 }])

      await userEvent.selectOptions(within(panel).getByRole('combobox', { name: 'New rep for No Clues Store' }), '1')
      await userEvent.click(within(panel).getByRole('button', { name: 'Assign all selected (2)' }))
      expect(reassignAccounts).toHaveBeenLastCalledWith([
        { account_id: 5, rep_id: 2 },
        { account_id: 6, rep_id: 1 },
      ])
    })

    it('shows no panel when every active account has an active rep', async () => {
      mockedFetchAccounts.mockResolvedValue([account({})])
      mockedFetchReps.mockResolvedValue(team)
      render(<AccountsManagementView />)

      await screen.findByRole('combobox', { name: 'Rep for Alpha Vineyard' })
      expect(screen.queryByRole('region', { name: /belong to a rep who has left/i })).not.toBeInTheDocument()
    })
  })
})
