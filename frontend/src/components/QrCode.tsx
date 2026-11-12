import qrcode from 'qrcode-generator'
import { useMemo } from 'react'

/** A QR code as crisp SVG squares, black on white, for the printed route
 * sheets. Low error correction keeps the code coarse (easier to scan from
 * paper); the sheet around it is the quiet zone. */
export function QrCode({ value, size }: { value: string; size: number }) {
  const { count, path } = useMemo(() => {
    const code = qrcode(0, 'L')
    code.addData(value)
    code.make()
    const n = code.getModuleCount()
    let d = ''
    for (let row = 0; row < n; row++) {
      for (let col = 0; col < n; col++) if (code.isDark(row, col)) d += `M${col} ${row}h1v1h-1z`
    }
    return { count: n, path: d }
  }, [value])
  return (
    <svg viewBox={`-2 -2 ${count + 4} ${count + 4}`} width={size} height={size} shapeRendering="crispEdges" aria-hidden="true" data-qr={value}>
      <rect x="-2" y="-2" width={count + 4} height={count + 4} fill="#ffffff" />
      <path d={path} fill="#000000" />
    </svg>
  )
}
