import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import {
  acceptSurveyChange,
  applyMobisoftImport,
  applyQuickbooksImport,
  fetchImportGradeChanges,
  fetchImportProblems,
  fetchImports,
  fetchReps,
  fetchSurveysForReview,
  previewMobisoftImport,
  previewQuickbooksImport,
  rejectSurveyChange,
  updateRep,
} from '../api'
import type { GradeHistoryEntry, ImportBatchRecord, ImportPreview, RepInfo, SurveyReviewItem } from '../types'
import { ImportsView } from './ImportsView'
import { expectNoA11yViolations } from '../test/axe'
import { addAppStyles } from '../test/appStyles'

vi.mock('../api')

const mocked = {
  accept: vi.mocked(acceptSurveyChange),
  reject: vi.mocked(rejectSurveyChange),
  apply: vi.mocked(applyMobisoftImport),
  gradeChanges: vi.mocked(fetchImportGradeChanges),
  problems: vi.mocked(fetchImportProblems),
  imports: vi.mocked(fetchImports),
  reps: vi.mocked(fetchReps),
  surveys: vi.mocked(fetchSurveysForReview),
  preview: vi.mocked(previewMobisoftImport),
  updateRep: vi.mocked(updateRep),
  qbPreview: vi.mocked(previewQuickbooksImport),
  qbApply: vi.mocked(applyQuickbooksImport),
}

const COUNTS = {
  filename: 'surveys.xlsx',
  file_sha256: 'abc',
  rows_in_file: 12,
  rows_used: 8,
  rows_left_out: 4,
  surveys_new: 7,
  surveys_unchanged: 0,
  surveys_changed: 0,
  surveys_missing: 0,
  visits_added: 5,
  visits_updated: 0,
  calls_added: 1,
}

function preview(overrides: Partial<ImportPreview> = {}): ImportPreview {
  return {
    ...COUNTS,
    new_accounts: 5,
    new_agent_codes: [],
    grade_changes: [],
    graded_first_time: 0,
    already_imported_at: null,
    problems: [
      { line: 9, severity: 'error', message: 'An amount on a row with no invoice' },
      { line: 14, severity: 'note', message: 'Customer name contained a comma; row realigned' },
    ],
    ...overrides,
  }
}

function batch(overrides: Partial<ImportBatchRecord> = {}): ImportBatchRecord {
  return { ...COUNTS, id: 1, source: 'mobisoft_surveys', imported_at: '2026-10-14T15:00:00Z', ...overrides }
}

function rep(overrides: Partial<RepInfo>): RepInfo {
  return {
    id: 1,
    name: 'Avery',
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

function survey(overrides: Partial<SurveyReviewItem>): SurveyReviewItem {
  return {
    survey_id: '5004',
    status: 'changed',
    customer: 'Synthetic Tavern',
    visit_date: '2026-03-03',
    agent_code: '0002',
    changes: ['invoice 9003 amount: 120.0 -> 125.0'],
    first_import_id: 1,
    last_seen_import_id: 2,
    ...overrides,
  }
}

function gradeChange(overrides: Partial<GradeHistoryEntry>): GradeHistoryEntry {
  return {
    id: 1,
    account_id: 1,
    account_name: 'Synthetic Tavern',
    recorded_on: '2026-10-14',
    grade: 'B',
    previous_grade: 'A',
    flag: 'falling_fast',
    monthly_sales: 300,
    reason: 'Down from A, 25% under its $400/month cutoff.',
    cause: 'import',
    import_batch_id: 1,
    ...overrides,
  }
}

const GRADE_CHANGES = [
  gradeChange({}),
  gradeChange({ id: 2, account_name: 'Synthetic Bar', grade: 'A', flag: 'watching', reason: 'Grade A, watching.' }),
  gradeChange({ id: 3, account_name: 'Synthetic Deli', grade: 'A', previous_grade: 'B', flag: null, reason: 'Grade A.' }),
]

async function chooseFile(content = 'abc') {
  const input = await screen.findByLabelText('Choose file')
  await userEvent.upload(input, new File([content], 'surveys.xlsx'))
}

beforeEach(() => {
  mocked.imports.mockResolvedValue([])
  mocked.reps.mockResolvedValue([])
  mocked.surveys.mockResolvedValue([])
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('ImportsView', () => {
  it('previews a QuickBooks sales export, then imports it', async () => {
    const qbPreview = {
      filename: '2025 Sales Data.xlsx',
      years: [2025],
      customers: 3,
      customer_months: 5,
      months_added: 5,
      months_updated: 0,
      months_unchanged: 0,
      linked_customers: 1,
      unlinked_customers: 2,
      unlinked: [
        { customer: 'Old Mill Market', total: 1800 },
        { customer: 'Pinecrest Liquors', total: 0 },
      ],
    }
    mocked.qbPreview.mockResolvedValue(qbPreview)
    mocked.qbApply.mockResolvedValue({ ...qbPreview, grade_changes: [], graded_first_time: 1 })
    render(<ImportsView />)

    await userEvent.upload(await screen.findByLabelText('Choose QuickBooks file'), new File(['abc'], '2025 Sales Data.xlsx'))

    const panel = await screen.findByLabelText('QuickBooks import preview')
    expect(mocked.qbPreview).toHaveBeenCalledWith('2025 Sales Data.xlsx', 'YWJj')
    expect(within(panel).getByText(/add 5 customer-month\(s\), update 0/)).toBeInTheDocument()
    expect(within(panel).getByText('link 1 of 3 customer(s) to an account')).toBeInTheDocument()
    expect(within(panel).getByText('Old Mill Market: $1,800')).toBeInTheDocument()
    expect(mocked.qbApply).not.toHaveBeenCalled()

    await userEvent.click(within(panel).getByRole('button', { name: 'Import' }))

    expect(mocked.qbApply).toHaveBeenCalledWith('2025 Sales Data.xlsx', 'YWJj')
    expect(await screen.findByText(/Imported 2025 Sales Data.xlsx: 5 month\(s\) added/)).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('shows why a QuickBooks file was refused', async () => {
    mocked.qbPreview.mockRejectedValue(new Error('sales.xlsx: no month header row found'))
    render(<ImportsView />)

    await userEvent.upload(await screen.findByLabelText('Choose QuickBooks file'), new File(['abc'], 'sales.xlsx'))

    expect(await screen.findByText('sales.xlsx: no month header row found')).toBeInTheDocument()
    expect(screen.queryByLabelText('QuickBooks import preview')).not.toBeInTheDocument()
  })

  it('rings the button a file input is drawn as when Tab reaches the input (WCAG 2.4.7)', async () => {
    onTestFinished(addAppStyles())
    const user = userEvent.setup()
    render(<ImportsView />)
    const input = await screen.findByLabelText('Choose file')
    const shown = screen.getByText('Choose file', { selector: 'label' })

    // The input itself is clipped to 1px, so its own ring can't be seen.
    // (No look at the label before this: jsdom caches computed styles and
    // doesn't clear them when focus moves.)
    for (let i = 0; i < 40 && document.activeElement !== input; i++) await user.tab()
    expect(input).toHaveFocus()
    expect(getComputedStyle(shown).boxShadow).toBe('var(--focus-ring)')

    // The ring rides on the label coming straight after its input. jsdom's
    // :focus-visible guess didn't match a second Tab-focused input here, so
    // the QuickBooks one is checked by that instead.
    const inputs = document.querySelectorAll('input.data-source-file-input')
    expect(inputs).toHaveLength(2)
    for (const fileInput of inputs) {
      expect(fileInput.nextElementSibling).toBe(document.querySelector(`label[for="${fileInput.id}"]`))
    }
  })

  it('previews a file, then imports it once confirmed', async () => {
    mocked.preview.mockResolvedValue(preview())
    mocked.apply.mockResolvedValue({ ...preview(), batch_id: 1 })
    render(<ImportsView />)

    await chooseFile()

    const panel = await screen.findByLabelText('Import preview')
    expect(mocked.preview).toHaveBeenCalledWith('surveys.xlsx', 'YWJj') // "abc", base64
    expect(within(panel).getByText(/add 7 new survey\(s\) -- 5 visit\(s\), 1 call\(s\)/)).toBeInTheDocument()
    expect(within(panel).getByText('1 row(s) left out, 1 imported with a note')).toBeInTheDocument()
    expect(mocked.apply).not.toHaveBeenCalled()

    await userEvent.click(within(panel).getByRole('button', { name: 'Import' }))

    expect(mocked.apply).toHaveBeenCalledWith('surveys.xlsx', 'YWJj')
    expect(await screen.findByText(/Imported surveys.xlsx: 7 new survey/)).toBeInTheDocument()
    await waitFor(() => expect(mocked.imports).toHaveBeenCalledTimes(2)) // the page reloads
    await expectNoA11yViolations()
  })

  it('lists the accounts to review once imported (S-1.7, S-1.8)', async () => {
    mocked.preview.mockResolvedValue(preview())
    mocked.apply.mockResolvedValue({
      ...preview(),
      batch_id: 1,
      review_items: [
        { account_name: 'Twin Pines', reason: 'Ambiguous match', detail: 'name fits more than one QuickBooks customer' },
        { account_name: 'No Pin Liquors', reason: 'No location', detail: 'no map location -- check the address' },
      ],
    })
    render(<ImportsView />)

    await chooseFile()
    await userEvent.click(within(await screen.findByLabelText('Import preview')).getByRole('button', { name: 'Import' }))

    const list = await screen.findByLabelText('Review list')
    expect(within(list).getByText(/2 accounts to review -- none of the uncertain matches was merged/)).toBeInTheDocument()
    expect(within(list).getByText('Ambiguous match')).toBeInTheDocument()
    expect(within(list).getByText('No location')).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: 'Download review list (CSV)' })).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it("won't import a file that was already imported", async () => {
    mocked.preview.mockResolvedValue(preview({ already_imported_at: '2026-10-01T09:30:00Z' }))
    render(<ImportsView />)

    await chooseFile()

    const panel = await screen.findByLabelText('Import preview')
    expect(within(panel).getByText(/already imported on/)).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Import' })).toBeDisabled()
  })

  it('shows why a file was refused', async () => {
    mocked.preview.mockRejectedValue(new Error('Missing required column(s): DocNum'))
    render(<ImportsView />)

    await chooseFile()

    expect(await screen.findByText('Missing required column(s): DocNum')).toBeInTheDocument()
    expect(screen.queryByLabelText('Import preview')).not.toBeInTheDocument()
  })

  it('lists only the reps that need a name, and saves a name and role', async () => {
    mocked.reps.mockResolvedValue([rep({}), rep({ id: 5, name: 'Agent 0009', role: null, agent_code: '0009', needs_review: true })])
    mocked.updateRep.mockResolvedValue(rep({ id: 5, name: 'Dana' }))
    render(<ImportsView />)

    const nameInput = await screen.findByLabelText('Name for agent 0009')
    expect(screen.getByText('New reps to name (1)')).toBeInTheDocument()
    await userEvent.clear(nameInput)
    await userEvent.type(nameInput, 'Dana')
    await userEvent.selectOptions(screen.getByLabelText('Role for agent 0009'), 'route_pedal')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(mocked.updateRep).toHaveBeenCalledWith(5, { name: 'Dana', role: 'route_pedal' })
  })

  it('shows changed and missing surveys with what changed', async () => {
    mocked.surveys.mockImplementation(async (status) =>
      status === 'changed'
        ? [survey({})]
        : status === 'missing'
          ? [survey({ survey_id: '5010', status: 'missing', customer: 'Synthetic Spirits, Inc.', changes: [] })]
          : [],
    )
    render(<ImportsView />)

    expect(await screen.findByText('Changed in Mobisoft (1)')).toBeInTheDocument()
    expect(screen.getByText('invoice 9003 amount: 120.0 -> 125.0')).toBeInTheDocument()
    expect(screen.getByText('No longer in the export (1)')).toBeInTheDocument()
    expect(screen.getByText('Synthetic Spirits, Inc.')).toBeInTheDocument()
  })

  it("shows an import's problem rows on request", async () => {
    mocked.imports.mockResolvedValue([batch()])
    mocked.problems.mockResolvedValue([
      { line: 9, severity: 'error', message: 'An amount on a row with no invoice', raw_cells: { InvocieAmount: '4082026' } },
    ])
    render(<ImportsView />)

    await userEvent.click(await screen.findByRole('button', { name: 'Problem rows' }))

    expect(mocked.problems).toHaveBeenCalledWith(1)
    expect(await screen.findByText('1 row(s) left out, 0 imported with a note')).toBeInTheDocument()
  })

  it('accepts a changed survey and shows what it changed', async () => {
    mocked.surveys.mockImplementation(async (status) => (status === 'changed' ? [survey({})] : []))
    mocked.accept.mockResolvedValue({ survey_id: '5004', effects: ['visit on 2026-03-03 updated'] })
    render(<ImportsView />)

    await userEvent.click(await screen.findByRole('button', { name: 'Accept' }))

    expect(mocked.accept).toHaveBeenCalledWith('5004')
    expect(await screen.findByText('Survey 5004 accepted: visit on 2026-03-03 updated.')).toBeInTheDocument()
    await waitFor(() => expect(mocked.imports).toHaveBeenCalledTimes(2)) // the page reloads
  })

  it('rejects a changed survey', async () => {
    mocked.surveys.mockImplementation(async (status) => (status === 'changed' ? [survey({})] : []))
    mocked.reject.mockResolvedValue({ survey_id: '5004', effects: [] })
    render(<ImportsView />)

    await userEvent.click(await screen.findByRole('button', { name: 'Reject' }))

    expect(mocked.reject).toHaveBeenCalledWith('5004')
    expect(await screen.findByText('Survey 5004 rejected -- the app keeps its values.')).toBeInTheDocument()
  })

  it('lists turned-down changes with only an Accept button', async () => {
    mocked.surveys.mockImplementation(async (status) => (status === 'rejected' ? [survey({ status: 'rejected' })] : []))
    render(<ImportsView />)

    expect(await screen.findByText('Changes you turned down (1)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })

  it('shows why a decision failed', async () => {
    mocked.surveys.mockImplementation(async (status) => (status === 'changed' ? [survey({})] : []))
    mocked.accept.mockRejectedValue(new Error('Another import is running -- try again when it finishes'))
    render(<ImportsView />)

    await userEvent.click(await screen.findByRole('button', { name: 'Accept' }))

    expect(await screen.findByText('Another import is running -- try again when it finishes')).toBeInTheDocument()
  })

  it('lists the grade changes an import would make, drops first', async () => {
    mocked.preview.mockResolvedValue(preview({ grade_changes: GRADE_CHANGES, graded_first_time: 2 }))
    render(<ImportsView />)

    await chooseFile()

    const panel = await screen.findByLabelText('Import preview')
    expect(
      within(panel).getByText(
        'Grade changes it would make: 3 (1 dropped a grade, 1 now watched); 2 account(s) graded for the first time',
      ),
    ).toBeInTheDocument()
    const items = within(panel).getAllByRole('listitem').filter((li) => li.textContent?.startsWith('Synthetic'))
    expect(items.map((li) => li.textContent)).toEqual([
      'Synthetic Tavern: A → B Falling fast Down from A, 25% under its $400/month cutoff.',
      'Synthetic Bar: A Watching Grade A, watching.',
      'Synthetic Deli: B → A  Grade A.',
    ])
  })

  it('shows the grade changes once imported', async () => {
    mocked.preview.mockResolvedValue(preview())
    mocked.apply.mockResolvedValue({ ...preview({ grade_changes: [], graded_first_time: 5 }), batch_id: 1 })
    render(<ImportsView />)

    await chooseFile()
    await userEvent.click(within(await screen.findByLabelText('Import preview')).getByRole('button', { name: 'Import' }))

    expect(await screen.findByText('Grade changes from this import: none; 5 account(s) graded for the first time.')).toBeInTheDocument()
  })

  it("shows an earlier import's grade changes on request", async () => {
    mocked.imports.mockResolvedValue([batch()])
    mocked.gradeChanges.mockResolvedValue({ grade_changes: GRADE_CHANGES.slice(0, 1), graded_first_time: 0 })
    render(<ImportsView />)

    await userEvent.click(await screen.findByRole('button', { name: 'Grade changes' }))

    expect(mocked.gradeChanges).toHaveBeenCalledWith(1)
    expect(await screen.findByText('Grade changes: 1 (1 dropped a grade, 0 now watched)')).toBeInTheDocument()
  })
})
