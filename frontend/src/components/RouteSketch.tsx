import { useMemo } from 'react'
import { HOME_BASE, type LatLon } from '../routeMessage'

/** A printed route's sketch: the day's loop from Keel Farms (★) with each
 * stop's number, so the paper list and the drawing match, plus the towns,
 * a scale bar and north. Drawn from coordinates alone -- no map tiles -- so
 * it prints crisply, needs no internet, and puts nobody's map imagery on
 * paper. Follows the road path when there is one, else straight lines. */

export type SketchStop = { n: number; lat: number; lon: number; town: string }
export type SketchLoop = {
  stops: SketchStop[]
  // The day's road path as [lat, lon] pairs, when OSRM gave one.
  path?: LatLon[] | null
  dash?: string
  // A day name drawn by the loop's farthest stop (the week sketch).
  tag?: string
}

const INK = '#111111'
const PAPER = '#ffffff'
const TOWN = '#5f5f5f'
const MARKER_GAP = 20 // numbered markers closer than this are pushed apart

type Props = {
  loops: SketchLoop[]
  width: number
  height: number
  // Numbered markers (a day) or small dots (the week).
  numbered?: boolean
  legend?: boolean
  label: string
}

export function RouteSketch({ loops, width: w, height: h, numbered = false, legend = false, label }: Props) {
  const drawing = useMemo(() => layout(loops, w, h, numbered, legend), [loops, w, h, numbered, legend])
  const { project, towns, markers, scale } = drawing
  const [hx, hy] = project(HOME_BASE)
  const star = Array.from({ length: 10 }, (_, i) => {
    const r = i % 2 ? 4 : 9.5
    const a = (Math.PI / 5) * i - Math.PI / 2
    return `${(hx + r * Math.cos(a)).toFixed(1)},${(hy + r * Math.sin(a)).toFixed(1)}`
  }).join(' ')

  return (
    <svg className="sheet-sketch" viewBox={`0 0 ${w} ${h}`} width={w} height={h} role="img" aria-label={label}>
      <rect width={w} height={h} fill={PAPER} />
      {towns.map((t) => (
        <text key={t.name} x={t.x} y={t.y} textAnchor="middle" fontSize="10" letterSpacing="1.2" fill={TOWN} stroke={PAPER} strokeWidth="3" paintOrder="stroke">
          {t.name.toUpperCase()}
        </text>
      ))}
      {loops.map((loop, i) => {
        const points = loop.path?.length ? loop.path : [HOME_BASE, ...loop.stops.map((s): LatLon => [s.lat, s.lon]), HOME_BASE]
        return (
          <polyline
            key={i}
            points={points.map((p) => project(p).map((v) => v.toFixed(1)).join(',')).join(' ')}
            fill="none"
            stroke={INK}
            strokeWidth={numbered ? 1.8 : 1.6}
            strokeLinejoin="round"
            strokeDasharray={loop.dash || undefined}
          />
        )
      })}
      {numbered
        ? markers.map((m) => (
            <g key={`${m.loop}-${m.n}`}>
              {m.moved && (
                <>
                  <line x1={m.x0} y1={m.y0} x2={m.x} y2={m.y} stroke={INK} strokeWidth="0.8" />
                  <circle cx={m.x0} cy={m.y0} r="2" fill={INK} />
                </>
              )}
            </g>
          ))
        : null}
      {markers.map((m) =>
        numbered ? (
          <g key={`m-${m.loop}-${m.n}`}>
            <circle cx={m.x} cy={m.y} r="9" fill={PAPER} stroke={INK} strokeWidth="1.6" />
            <text x={m.x} y={m.y + 3.6} textAnchor="middle" fontSize="10.5" fontWeight="700" fill={INK}>
              {m.n}
            </text>
          </g>
        ) : (
          <circle key={`m-${m.loop}-${m.n}`} cx={m.x0} cy={m.y0} r="2.8" fill={INK} />
        ),
      )}
      {loops.map((loop, i) => {
        if (!loop.tag || loop.stops.length === 0) return null
        const far = loop.stops.reduce((a, b) => (distance(b) > distance(a) ? b : a))
        const [x, y] = project([far.lat, far.lon])
        return (
          <text key={`tag-${i}`} x={Math.min(w - 24, x + 8)} y={y + 14} fontSize="12" fontWeight="700" fill={INK} stroke={PAPER} strokeWidth="3.5" paintOrder="stroke">
            {loop.tag}
          </text>
        )
      })}
      <polygon points={star} fill={INK} stroke={PAPER} strokeWidth="1" />
      <text x={hx} y={hy + 21} textAnchor="middle" fontSize="9.5" fontWeight="700" letterSpacing="0.8" fill={INK} stroke={PAPER} strokeWidth="3" paintOrder="stroke">
        KEEL FARMS
      </text>
      <g fill={INK} fontSize="10">
        <rect x="10" y={h - 13} width={scale.px} height="3" />
        <text x={14 + scale.px} y={h - 9}>
          {scale.miles} mi
        </text>
      </g>
      <g transform={`translate(${w - 16} ${h - 24})`}>
        <path d="M0 -9 L5 4 L0 1 L-5 4 Z" fill={INK} />
        <text y="15" textAnchor="middle" fontSize="9.5" fontWeight="700" fill={INK}>
          N
        </text>
      </g>
      {legend &&
        loops.map((loop, i) => {
          const x = 14 + scale.px + 56 + i * 72
          return (
            <g key={`legend-${i}`}>
              <line x1={x} y1={h - 13} x2={x + 26} y2={h - 13} stroke={INK} strokeWidth="1.8" strokeDasharray={loop.dash || undefined} />
              <text x={x + 31} y={h - 9.5} fontSize="11" fill={INK}>
                {loop.tag}
              </text>
            </g>
          )
        })}
    </svg>
  )
}

function distance(s: SketchStop): number {
  return Math.hypot(s.lat - HOME_BASE[0], (s.lon - HOME_BASE[1]) * Math.cos((HOME_BASE[0] * Math.PI) / 180))
}

const MILES_PER_DEGREE = 69.05
const NICE_MILES = [1, 2, 5, 10, 20, 50, 100]

function layout(loops: SketchLoop[], w: number, h: number, numbered: boolean, legend: boolean) {
  const all: LatLon[] = [HOME_BASE, ...loops.flatMap((l) => [...l.stops.map((s): LatLon => [s.lat, s.lon]), ...(l.path ?? [])])]
  const lat0 = all.reduce((a, p) => a + p[0], 0) / all.length
  const k = Math.cos((lat0 * Math.PI) / 180)
  const xs = all.map((p) => p[1] * k)
  const ys = all.map((p) => -p[0])
  const minX = Math.min(...xs)
  const maxX = Math.max(...xs)
  const minY = Math.min(...ys)
  const maxY = Math.max(...ys)
  const pad = 24
  const bottom = legend ? 34 : 26
  const s = Math.min((w - 2 * pad) / Math.max(maxX - minX, 0.01), (h - pad - bottom) / Math.max(maxY - minY, 0.01))
  const ox = (w - (maxX - minX) * s) / 2
  const oy = pad + (h - pad - bottom - (maxY - minY) * s) / 2
  const project = ([lat, lon]: LatLon): [number, number] => [ox + (lon * k - minX) * s, oy + (-lat - minY) * s]

  // Town names above their stops.
  const byTown = new Map<string, [number, number][]>()
  for (const loop of loops) for (const st of loop.stops) byTown.set(st.town, [...(byTown.get(st.town) ?? []), project([st.lat, st.lon])])
  // Busiest towns first; a name goes above its stops, else below them, and
  // is left out rather than drawn over another.
  const placed: { name: string; x: number; y: number; half: number }[] = []
  const clashes = (x: number, y: number, half: number) =>
    placed.some((t) => Math.abs(t.x - x) < t.half + half + 4 && Math.abs(t.y - y) < 13)
  for (const [name, pts] of [...byTown].sort((a, b) => b[1].length - a[1].length)) {
    const half = (name.length * 7.4 + 4) / 2
    const x = Math.max(half + 4, Math.min(w - half - 4, pts.reduce((a, p) => a + p[0], 0) / pts.length))
    const above = Math.max(14, Math.min(...pts.map((p) => p[1])) - 15)
    const below = Math.min(h - 30, Math.max(...pts.map((p) => p[1])) + 23)
    const y = [above, below].find((candidate) => !clashes(x, candidate, half))
    if (y !== undefined) placed.push({ name, x, y, half })
  }
  const towns = placed

  // Markers, pushed apart where they'd overlap.
  const markers = loops.flatMap((loop, li) =>
    loop.stops.map((st) => {
      const [x0, y0] = project([st.lat, st.lon])
      return { loop: li, n: st.n, x0, y0, x: x0, y: y0, moved: false }
    }),
  )
  if (numbered) {
    for (let round = 0; round < 60; round++) {
      for (let a = 0; a < markers.length; a++) {
        for (let b = a + 1; b < markers.length; b++) {
          let dx = markers[b].x - markers[a].x
          let dy = markers[b].y - markers[a].y
          let d = Math.hypot(dx, dy)
          if (d >= MARKER_GAP) continue
          if (d < 0.01) [dx, dy, d] = [1, 0.3, 1.04]
          const push = (MARKER_GAP - d) / 2
          markers[a].x -= (dx / d) * push
          markers[a].y -= (dy / d) * push
          markers[b].x += (dx / d) * push
          markers[b].y += (dy / d) * push
        }
      }
      for (const m of markers) {
        m.x = Math.max(11, Math.min(w - 11, m.x))
        m.y = Math.max(11, Math.min(h - 24, m.y))
      }
    }
    for (const m of markers) m.moved = Math.hypot(m.x - m.x0, m.y - m.y0) > 4
  }

  const pxPerMile = s / MILES_PER_DEGREE
  const miles = NICE_MILES.filter((m) => m * pxPerMile <= w * 0.3).pop() ?? 1
  return { project, towns, markers, scale: { miles, px: Math.max(4, miles * pxPerMile) } }
}
