import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createRep, fetchReps, setRepDayOff, setRepStandardWeek, updateRep } from '../api'
import type { RepInfo } from '../types'
import { RepsView } from './RepsView'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchReps)
const mockedCreate = vi.mocked(createRep)
const mockedUpdate = vi.mocked(updateRep)
const mockedDayOff = vi.mocked(setRepDayOff)

function rep(overrides: Partial<RepInfo>): RepInfo {
  return {
    id: 1,
    name: 'Carlos',
    role: 'sales_upsell',
    hire_date: null,
    tenure_days: null,
    tenure_label: null,
    agent_code: '0001',
    is_active: true,
    needs_review: false,
    ...overrides,
  }
}

const REPS = [
  rep({}),
  rep({ id: 4, name: 'Former rep (0004)', role: 'route_pedal', agent_code: '0004', is_active: false }),
  rep({ id: 5, name: 'Agent 0009', role: null, agent_code: '0009', needs_review: true }),
  rep({ id: 6, name: 'Dana', role: null, agent_code: null }),
]

afterEach(() => {
  vi.clearAllMocks()
})

const ESTIMATED_WEEK = {
  weekdays: [0, 1, 2],
  stops_per_day: 8,
  typical_stops_per_day: 6,
  from_check_ins: true,
  description: 'Usually works Mon/Tue/Wed, about 6-8 stops a day.',
}
const UNSET_WEEK = {
  weekdays: null,
  start: null,
  end: null,
  max_stops_per_day: null,
  default_start: '08:00',
  default_end: '17:00',
}

describe('RepsView', () => {
  it("sets a rep's standard week from the check-in suggestion (S-3.5)", async () => {
    mockedFetch.mockResolvedValue([rep({ standard_week: UNSET_WEEK, estimated_week: ESTIMATED_WEEK })])
    vi.mocked(setRepStandardWeek).mockResolvedValue(rep({}))
    render(<RepsView />)

    const summary = await screen.findByText('Mon/Tue/Wed (estimated) · 08:00-17:00 · up to 8 stops (estimated)')
    await userEvent.click(summary)
    expect(screen.getByText(/Suggested from check-ins: Usually works Mon\/Tue\/Wed/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Use suggestion' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Sat' }))
    await userEvent.type(screen.getByLabelText('End'), '15:00')
    await userEvent.click(screen.getByRole('button', { name: 'Save week' }))
    expect(vi.mocked(setRepStandardWeek)).toHaveBeenCalledWith(1, {
      weekdays: [0, 1, 2, 5],
      start: null,
      end: '15:00',
      max_stops_per_day: 8,
    })

    await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(vi.mocked(setRepStandardWeek)).toHaveBeenLastCalledWith(1, {
      weekdays: null,
      start: null,
      end: null,
      max_stops_per_day: null,
    })
    await expectNoA11yViolations()
  })

  it('summarises a standard week a manager set', async () => {
    mockedFetch.mockResolvedValue([
      rep({
        standard_week: { ...UNSET_WEEK, weekdays: [0, 3], start: '07:00', max_stops_per_day: 12 },
        estimated_week: ESTIMATED_WEEK,
      }),
    ])
    render(<RepsView />)

    expect(await screen.findByText('Mon/Thu · 07:00-17:00 · up to 12 stops')).toBeInTheDocument()
  })

  it('marks a rep unavailable on a day, and available again (S-3.10)', async () => {
    mockedFetch.mockResolvedValue([rep({ days_off: ['2026-11-17'] })])
    mockedDayOff.mockResolvedValue(rep({}))
    render(<RepsView />)

    expect(await screen.findByText(/Tue, Nov 17|Tue Nov 17/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Day off for Carlos'), '2026-11-20')
    await userEvent.click(screen.getByRole('button', { name: 'Add day off' }))
    expect(mockedDayOff).toHaveBeenCalledWith(1, '2026-11-20', true)

    await userEvent.click(screen.getByRole('button', { name: /Carlos is available/ }))
    expect(mockedDayOff).toHaveBeenCalledWith(1, '2026-11-17', false)
    await expectNoA11yViolations()
  })

  it('says when a rep who has left still owns active accounts (S-3.3)', async () => {
    mockedFetch.mockResolvedValue([
      rep({ id: 1, name: 'Gone With Accounts', is_active: false, active_accounts: 7 }),
      rep({ id: 2, name: 'Gone Clean', is_active: false, active_accounts: 0 }),
      rep({ id: 3, name: 'Still Here', is_active: true, active_accounts: 40 }),
    ])
    render(<RepsView />)

    expect(await screen.findByText(/7 accounts need a new rep -- assign them on Manage Accounts/)).toBeInTheDocument()
    expect(screen.getAllByText(/need(s)? a new rep/)).toHaveLength(1)
  })

  it('lists every rep with their code and status, flagging the ones to name', async () => {
    mockedFetch.mockResolvedValue(REPS)

    render(<RepsView />)

    expect(await screen.findByDisplayValue('Agent 0009')).toBeInTheDocument()
    expect(screen.getByText('0004')).toBeInTheDocument()
    expect(screen.getAllByText('Active')).toHaveLength(3)
    expect(screen.getByText('Left')).toBeInTheDocument()
    expect(screen.getAllByText('Needs a name')).toHaveLength(1)
    // Only a rep without a code gets a field to set one.
    expect(screen.getByLabelText('Agent code for Dana')).toBeInTheDocument()
    expect(screen.queryByLabelText('Agent code for Carlos')).not.toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('names a rep from a new agent code, sending only what changed', async () => {
    mockedFetch.mockResolvedValue(REPS)
    mockedUpdate.mockResolvedValue(rep({ id: 5, name: 'Sam' }))
    render(<RepsView />)

    const name = await screen.findByLabelText('Name of Agent 0009')
    await userEvent.clear(name)
    await userEvent.type(name, 'Sam')
    await userEvent.selectOptions(screen.getByLabelText('Role of Agent 0009'), 'route_pedal')
    const saveButtons = screen.getAllByRole('button', { name: 'Save' })
    expect(saveButtons[0]).toBeDisabled() // nothing edited on Carlos's row
    await userEvent.click(saveButtons[2])

    expect(mockedUpdate).toHaveBeenCalledWith(5, { name: 'Sam', role: 'route_pedal' })
    await waitFor(() => expect(mockedFetch).toHaveBeenCalledTimes(2))
  })

  it('gives an agent code to a rep that has none', async () => {
    mockedFetch.mockResolvedValue(REPS)
    mockedUpdate.mockResolvedValue(rep({ id: 6, name: 'Dana', agent_code: '0005' }))
    render(<RepsView />)

    await userEvent.type(await screen.findByLabelText('Agent code for Dana'), '5')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[3])

    expect(mockedUpdate).toHaveBeenCalledWith(6, { agent_code: '5' })
  })

  it('marks a rep as left, and back', async () => {
    mockedFetch.mockResolvedValue(REPS)
    mockedUpdate.mockResolvedValue(rep({}))
    render(<RepsView />)

    await userEvent.click((await screen.findAllByRole('button', { name: 'Mark as left' }))[0])
    await userEvent.click(screen.getByRole('button', { name: 'Mark as active' }))

    expect(mockedUpdate).toHaveBeenNthCalledWith(1, 1, { is_active: false })
    expect(mockedUpdate).toHaveBeenNthCalledWith(2, 4, { is_active: true })
  })

  it('adds a new hire', async () => {
    mockedFetch.mockResolvedValue([])
    mockedCreate.mockResolvedValue(rep({ id: 7, name: 'New Hire' }))
    render(<RepsView />)

    await userEvent.type(await screen.findByPlaceholderText('Rep name'), 'New Hire')
    await userEvent.selectOptions(screen.getByLabelText('Role of the new rep'), 'sales_upsell')
    await userEvent.type(screen.getByLabelText('Agent code of the new rep'), '0005')
    await userEvent.click(screen.getByRole('button', { name: 'Add rep' }))

    expect(mockedCreate).toHaveBeenCalledWith({ name: 'New Hire', role: 'sales_upsell', agent_code: '0005', hire_date: null })
    await waitFor(() => expect(mockedFetch).toHaveBeenCalledTimes(2))
  })

  it('shows why a change was refused', async () => {
    mockedFetch.mockResolvedValue(REPS)
    mockedUpdate.mockRejectedValue(new Error('Another rep is already called Carlos'))
    render(<RepsView />)

    const name = await screen.findByLabelText('Name of Dana')
    await userEvent.clear(name)
    await userEvent.type(name, 'Carlos')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[3])

    expect(await screen.findByText('Another rep is already called Carlos')).toBeInTheDocument()
  })
})
