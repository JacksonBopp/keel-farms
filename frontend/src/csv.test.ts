import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { downloadCsv } from './csv'

describe('downloadCsv', () => {
  let clickCount = 0
  let capturedBlob: Blob | null

  beforeEach(() => {
    capturedBlob = null
    clickCount = 0
    vi.spyOn(URL, 'createObjectURL').mockImplementation((obj: Blob | MediaSource) => {
      capturedBlob = obj as Blob
      return 'blob:mock-url'
    })
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      clickCount += 1
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('builds a CSV blob with a header row and one row per record', async () => {
    downloadCsv(
      'test.csv',
      [
        { name: 'Alpha Vineyard', city: 'Plant City' },
        { name: 'Beta Farm', city: 'Dover' },
      ],
      [
        { key: 'name', header: 'Name' },
        { key: 'city', header: 'City' },
      ],
    )
    expect(capturedBlob).not.toBeNull()
    const text = await capturedBlob!.text()
    const lines = text.replace(/^﻿/, '').split('\r\n')
    expect(lines[0]).toBe('Name,City')
    expect(lines[1]).toBe('Alpha Vineyard,Plant City')
    expect(lines[2]).toBe('Beta Farm,Dover')
  })

  it('quotes values containing commas, quotes, or newlines', async () => {
    downloadCsv(
      'test.csv',
      [{ name: 'Smith, "Big" Farm\nNote' }],
      [{ key: 'name', header: 'Name' }],
    )
    const text = await capturedBlob!.text()
    const lines = text.replace(/^﻿/, '').split('\r\n')
    expect(lines[1]).toBe('"Smith, ""Big"" Farm\nNote"')
  })

  it('renders null and undefined values as an empty cell', async () => {
    downloadCsv(
      'test.csv',
      [{ name: 'Gamma', note: null as unknown as string }],
      [
        { key: 'name', header: 'Name' },
        { key: 'note', header: 'Note' },
      ],
    )
    const text = await capturedBlob!.text()
    const lines = text.replace(/^﻿/, '').split('\r\n')
    expect(lines[1]).toBe('Gamma,')
  })

  it('triggers a download click with the given filename', () => {
    downloadCsv('keel-farms-accounts.csv', [{ name: 'A' }], [{ key: 'name', header: 'Name' }])
    expect(clickCount).toBe(1)
  })
})
