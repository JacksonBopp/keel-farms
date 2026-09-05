/** Client-side CSV export -- exports exactly what's currently on screen
 * (after filters/sort), not a fresh server fetch, so "what you see is
 * what you get" for a manager sharing a report.
 */

function escapeCsvValue(value: unknown): string {
  const str = value === null || value === undefined ? '' : String(value)
  if (str.includes(',') || str.includes('"') || str.includes('\n')) {
    return `"${str.replace(/"/g, '""')}"`
  }
  return str
}

export function downloadCsv<T extends Record<string, unknown>>(
  filename: string,
  rows: T[],
  columns: { key: keyof T; header: string }[],
): void {
  const headerLine = columns.map((c) => escapeCsvValue(c.header)).join(',')
  const dataLines = rows.map((row) => columns.map((c) => escapeCsvValue(row[c.key])).join(','))
  const csv = [headerLine, ...dataLines].join('\r\n')

  // Leading BOM so Excel opens UTF-8 CSVs without mangling non-ASCII text.
  const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
