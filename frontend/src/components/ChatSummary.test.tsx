import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchChatSummary, fetchReps } from '../api'
import { ChatSummary } from './ChatSummary'
import { expectNoA11yViolations } from '../test/axe'

vi.mock('../api')

const mockedFetchReps = vi.mocked(fetchReps)
const mockedFetchSummary = vi.mocked(fetchChatSummary)

afterEach(() => {
  vi.clearAllMocks()
})

describe('ChatSummary', () => {
  it('populates the rep dropdown from fetched reps', async () => {
    mockedFetchReps.mockResolvedValue([
      { id: 1, name: 'Rep A', role: 'sales_upsell', hire_date: '2024-01-01', tenure_days: 600, tenure_label: '1y 7m', agent_code: null, is_active: true, needs_review: false },
    ])
    render(<ChatSummary />)
    expect(await screen.findByRole('option', { name: 'Rep A' })).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('asks a question and renders the answer', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchSummary.mockResolvedValue({
      question: 'How many accounts need review?',
      answer: '25 accounts need review this week.',
    })
    render(<ChatSummary />)

    const input = screen.getByPlaceholderText(/summarize what needs the manager's attention/i)
    await userEvent.type(input, 'How many accounts need review?')
    await userEvent.click(screen.getByRole('button', { name: /ask/i }))

    expect(await screen.findByText('25 accounts need review this week.')).toBeInTheDocument()
    expect(mockedFetchSummary).toHaveBeenCalledWith({
      question: 'How many accounts need review?',
      rep: undefined,
      planningDays: 7,
      lookbackDays: 90,
    })
  })

  it('announces each new answer from a polite live region that is there before it (WCAG 4.1.3)', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchSummary.mockResolvedValue({ question: '', answer: 'First answer.' })
    render(<ChatSummary />)

    // Screen readers only read changes to a live region already on the page.
    const region = screen.getByRole('status')
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toBeEmptyDOMElement()

    await userEvent.click(screen.getByRole('button', { name: /ask/i }))
    expect(await within(region).findByText('First answer.')).toBeInTheDocument()

    mockedFetchSummary.mockResolvedValue({ question: '', answer: 'Second answer.' })
    await userEvent.click(screen.getByRole('button', { name: /ask/i }))
    expect(await within(region).findByText('Second answer.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toBe(region)
    expect(region).not.toHaveTextContent('First answer.')
    // Only the answer is read out, not the form around it.
    expect(within(region).queryByRole('button')).not.toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('scopes the request to the selected rep instead of sending "all"', async () => {
    mockedFetchReps.mockResolvedValue([
      { id: 1, name: 'Rep A', role: 'sales_upsell', hire_date: '2024-01-01', tenure_days: 600, tenure_label: '1y 7m', agent_code: null, is_active: true, needs_review: false },
    ])
    mockedFetchSummary.mockResolvedValue({ question: '', answer: 'Scoped answer.' })
    render(<ChatSummary />)
    await screen.findByRole('option', { name: 'Rep A' })

    await userEvent.selectOptions(screen.getByLabelText(/scope to rep/i), 'Rep A')
    await userEvent.click(screen.getByRole('button', { name: /ask/i }))

    await screen.findByText('Scoped answer.')
    expect(mockedFetchSummary).toHaveBeenCalledWith(
      expect.objectContaining({ rep: 'Rep A' }),
    )
  })

  it('shows an error message when the request fails', async () => {
    mockedFetchReps.mockResolvedValue([])
    mockedFetchSummary.mockRejectedValue(new Error('Ollama is unreachable.'))
    render(<ChatSummary />)

    await userEvent.click(screen.getByRole('button', { name: /ask/i }))

    expect(await screen.findByText('Ollama is unreachable.')).toBeInTheDocument()
  })
})
