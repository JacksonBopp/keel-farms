import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import {
  createDataSource,
  deleteDataSource,
  fetchDataSources,
  previewRouteImport,
  refreshDataSource,
  setDataSourceEnabled,
  uploadDataSourceCsv,
} from '../api'
import type { DataSource, RouteImportFormatReport } from '../types'
import { DataSourcesView } from './DataSourcesView'
import { expectNoA11yViolations } from '../test/axe'
import { addAppStyles, textContrast } from '../test/appStyles'

vi.mock('../api')

const mockedFetch = vi.mocked(fetchDataSources)
const mockedCreate = vi.mocked(createDataSource)
const mockedDelete = vi.mocked(deleteDataSource)
const mockedSetEnabled = vi.mocked(setDataSourceEnabled)
const mockedUpload = vi.mocked(uploadDataSourceCsv)
const mockedRefresh = vi.mocked(refreshDataSource)
const mockedPreviewRouteImport = vi.mocked(previewRouteImport)

function source(overrides: Partial<DataSource> = {}): DataSource {
  return {
    id: 1,
    name: 'Florida ABT Feed',
    kind: 'florida_abt',
    enabled: true,
    has_uploaded_file: false,
    last_refreshed_at: null,
    last_refresh_status: null,
    last_refresh_message: null,
    ...overrides,
  }
}

function routeFormat(overrides: Partial<RouteImportFormatReport> = {}): RouteImportFormatReport {
  return {
    filename: 'routes.csv',
    rows: 1,
    headers: ['Account Name', 'Address', 'Suggested Service Frequency', 'Rep'],
    missing_columns: [],
    unknown_columns: [],
    renamed_columns: [],
    duplicate_columns: [],
    issues: [],
    requires_approval: false,
    is_route_sheet: false,
    ...overrides,
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('DataSourcesView', () => {
  it('renders configured sources', async () => {
    mockedFetch.mockResolvedValue([source({})])
    render(<DataSourcesView />)
    expect(await screen.findByText('Florida ABT Feed')).toBeInTheDocument()
    expect(screen.getByText('Florida ABT Public License Feed', { selector: '.route-stop-city' })).toBeInTheDocument()
    await expectNoA11yViolations()
  })

  it('shows an error message when the fetch fails', async () => {
    mockedFetch.mockRejectedValue(new Error('Failed to load data sources (500)'))
    render(<DataSourcesView />)
    expect(await screen.findByText(/failed to load data sources/i)).toBeInTheDocument()
  })

  it('shows a hint when there are no sources yet', async () => {
    mockedFetch.mockResolvedValue([])
    render(<DataSourcesView />)
    expect(await screen.findByText(/no data sources configured yet/i)).toBeInTheDocument()
  })

  it('adds a new source with the chosen name and kind', async () => {
    mockedFetch.mockResolvedValue([])
    mockedCreate.mockResolvedValue(source({ id: 2, name: 'Keel Export', kind: 'csv_upload' }))
    render(<DataSourcesView />)
    await screen.findByText(/no data sources configured yet/i)

    await userEvent.type(screen.getByPlaceholderText(/source name/i), 'Keel Export')
    await userEvent.selectOptions(screen.getByRole('combobox'), 'csv_upload')
    await userEvent.click(screen.getByRole('button', { name: /add source/i }))

    expect(mockedCreate).toHaveBeenCalledWith('Keel Export', 'csv_upload')
  })

  it('disables "Refresh now" for a CSV source with no file uploaded yet', async () => {
    mockedFetch.mockResolvedValue([source({ kind: 'csv_upload', has_uploaded_file: false })])
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')
    expect(screen.getByRole('button', { name: /refresh now/i })).toBeDisabled()
  })

  it('enables "Refresh now" for the Florida ABT source without needing a file', async () => {
    mockedFetch.mockResolvedValue([source({ kind: 'florida_abt' })])
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')
    expect(screen.getByRole('button', { name: /refresh now/i })).toBeEnabled()
  })

  it('refreshes a source and shows the resulting stats', async () => {
    mockedFetch.mockResolvedValue([source({})])
    mockedRefresh.mockResolvedValue({
      source: source({ last_refresh_status: 'success' }),
      stats: { created: 3, skipped: 2, errors: [] },
    })
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    await userEvent.click(screen.getByRole('button', { name: /refresh now/i }))

    expect(await screen.findByText(/added 3, skipped 2/i)).toBeInTheDocument()
  })

  it('toggles enabled/disabled', async () => {
    mockedFetch.mockResolvedValue([source({ enabled: true })])
    mockedSetEnabled.mockResolvedValue(source({ enabled: false }))
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    await userEvent.click(screen.getByRole('button', { name: /^disable$/i }))

    expect(mockedSetEnabled).toHaveBeenCalledWith(1, false)
  })

  it('removes a source', async () => {
    mockedFetch.mockResolvedValue([source({})])
    mockedDelete.mockResolvedValue(undefined)
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    await userEvent.click(screen.getByRole('button', { name: /remove/i }))

    await waitFor(() => expect(mockedDelete).toHaveBeenCalledWith(1))
  })

  it('shows the last refresh error message when a refresh previously failed', async () => {
    mockedFetch.mockResolvedValue([
      source({ last_refresh_status: 'error', last_refresh_message: 'Could not reach the feed.' }),
    ])
    render(<DataSourcesView />)
    expect(await screen.findByText(/could not reach the feed/i)).toHaveClass('data-source-error')
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
  })

  it('shows error messages in a colour readable in both themes (WCAG 1.4.3)', async () => {
    onTestFinished(addAppStyles())
    mockedFetch.mockResolvedValue([
      source({ last_refresh_status: 'error', last_refresh_message: 'Could not reach the feed.' }),
    ])
    render(<DataSourcesView />)
    const error = await screen.findByText(/could not reach the feed/i)
    for (const theme of ['light', 'dark'] as const) {
      expect(textContrast(error, theme), theme).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('announces a successful refresh as a status, not an error, readable in both themes', async () => {
    onTestFinished(addAppStyles())
    const done = 'Added 2 new prospect(s), skipped 0 already-seen record(s).'
    const refreshed = source({ last_refreshed_at: '2026-12-03T16:00:00Z', last_refresh_status: 'success', last_refresh_message: done })
    mockedFetch.mockResolvedValueOnce([source({})]).mockResolvedValue([refreshed])
    mockedRefresh.mockResolvedValue({ source: refreshed, stats: { created: 2, skipped: 0, errors: [] } })
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    // Present (and empty) before the refresh, so the change is read out.
    const status = screen.getByRole('status')
    expect(status).toBeEmptyDOMElement()
    await userEvent.click(screen.getByRole('button', { name: /refresh now/i }))

    await waitFor(() => expect(status).toHaveTextContent(done))
    expect(status).not.toHaveClass('data-source-error')
    expect(document.querySelector('.data-source-error')).not.toBeInTheDocument()
    for (const theme of ['light', 'dark'] as const) {
      expect(textContrast(status, theme), theme).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('rings the Choose file button when Tab reaches its file input (WCAG 2.4.7)', async () => {
    onTestFinished(addAppStyles())
    const user = userEvent.setup()
    mockedFetch.mockResolvedValue([source({ kind: 'csv_upload', has_uploaded_file: true })])
    render(<DataSourcesView />)

    const input = await screen.findByLabelText('Replace file')
    const shown = screen.getByText('Replace file', { selector: 'label' })

    // The input itself is clipped to 1px, so its own ring can't be seen.
    // (No look at the label before this: jsdom caches computed styles and
    // doesn't clear them when focus moves.)
    for (let i = 0; i < 40 && document.activeElement !== input; i++) await user.tab()
    expect(input).toHaveFocus()
    expect(getComputedStyle(shown).boxShadow).toBe('var(--focus-ring)')
  })

  it('puts persisted warnings in a collapsed dropdown', async () => {
    mockedFetch.mockResolvedValue([
      source({
        last_refresh_status: 'success',
        last_refresh_message: 'Imported route sheet: 0 account(s) created.\nWarnings:\n- Ambiguous rep\n- Confirm account match',
      }),
    ])
    render(<DataSourcesView />)

    const warnings = await screen.findByText('Warnings (2)')
    const details = warnings.closest('details')
    expect(details).not.toHaveAttribute('open')
    await userEvent.click(warnings)
    expect(details).toHaveAttribute('open')
    expect(screen.getByText('Ambiguous rep')).toBeInTheDocument()
  })

  it('uploads a chosen CSV file for a csv_upload source', async () => {
    mockedFetch.mockResolvedValue([source({ kind: 'csv_upload', has_uploaded_file: false })])
    mockedUpload.mockResolvedValue(source({ kind: 'csv_upload', has_uploaded_file: true }))
    mockedPreviewRouteImport.mockResolvedValue(routeFormat())
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    const file = new File(['name,account_type,city,latitude,longitude\n'], 'export.csv', { type: 'text/csv' })
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    await userEvent.upload(input, file)

    await waitFor(() =>
      expect(mockedUpload).toHaveBeenCalledWith(1, 'name,account_type,city,latitude,longitude\n'),
    )
  })

  it('uploads and imports a standard route CSV', async () => {
    mockedFetch.mockResolvedValue([source({ kind: 'csv_upload', has_uploaded_file: false })])
    mockedUpload.mockResolvedValue(source({ kind: 'csv_upload', has_uploaded_file: true, upload_type: 'route_sheet' }))
    mockedPreviewRouteImport.mockResolvedValue(routeFormat({
      is_route_sheet: true,
      change_summary: {
        new_accounts: 1,
        changed_accounts: 1,
        matched_accounts: 3,
        review_items: [],
        grade_differences: ['Existing Store: sheet says A, the app has D -- $20/month'],
        new_account_details: ['New Store: address: 1 Example St; rep: Avery; frequency: Weekly'],
        changed_account_details: ['Existing Store: route metrics: grade A, action Maintain'],
        summary_lines: [],
      },
    }))
    mockedRefresh.mockResolvedValue({
      source: source({ kind: 'csv_upload', has_uploaded_file: true, upload_type: 'route_sheet', last_refresh_message: 'Imported route sheet.' }),
      stats: { created: 1, skipped: 0, errors: [] },
    })
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    const file = new File(
      ['Account Name,Address,Suggested Service Frequency,Rep\nNew Store,1 Example St,Weekly,Avery\n'],
      'routes.csv',
      { type: 'text/csv' },
    )
    await userEvent.upload(screen.getByLabelText(/choose file/i), file)

    expect(await screen.findByText(/manager review required/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /1 existing account\(s\) would be updated/i }))
    expect(await screen.findByText(/Existing Store: route metrics/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /1 new account\(s\) would be added/i }))
    expect(await screen.findByText(/New Store: address/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /1 account\(s\) are graded differently in the sheet/i }))
    expect(await screen.findByText(/Existing Store: sheet says A, the app has D/i)).toBeInTheDocument()
    expect(mockedRefresh).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: /approve and import/i }))
    await waitFor(() => expect(mockedRefresh).toHaveBeenCalledWith(1, true))
  })

  it('asks for approval when the route CSV format changes', async () => {
    mockedFetch.mockResolvedValue([source({ kind: 'csv_upload', has_uploaded_file: false })])
    mockedUpload.mockResolvedValue(source({ kind: 'csv_upload', has_uploaded_file: true, upload_type: 'route_sheet' }))
    mockedPreviewRouteImport.mockResolvedValue(
      routeFormat({
        unknown_columns: ['New Column'],
        issues: ['Unrecognized column(s): New Column'],
        requires_approval: true,
        is_route_sheet: true,
      }),
    )
    mockedRefresh.mockResolvedValue({
      source: source({ kind: 'csv_upload', has_uploaded_file: true, upload_type: 'route_sheet', last_refresh_message: 'Imported route sheet.' }),
      stats: { created: 1, skipped: 0, errors: [] },
    })
    render(<DataSourcesView />)
    await screen.findByText('Florida ABT Feed')

    const file = new File(['Customer Name,New Column\nNew Store,ignored\n'], 'changed.csv', { type: 'text/csv' })
    await userEvent.upload(screen.getByLabelText(/choose file/i), file)

    expect(await screen.findByText(/manager review required/i)).toBeInTheDocument()
    expect(mockedRefresh).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: /approve and import/i }))
    expect(mockedRefresh).toHaveBeenCalledWith(1, true)
  })
})
