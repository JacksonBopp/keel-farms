/** A rep's day as a text message: the stops in driving order, and Google
 * Maps links that open the whole day as one navigable route. The manager
 * pastes it into whatever they already use to reach reps (text, WhatsApp,
 * email), so reps never need access to the app. Links carry coordinates
 * only -- no account names, sales or grades leave the app through them.
 */

// Same home base as MapView/RouteMap (backend/app/core/constants.py).
export const HOME_BASE: LatLon = [28.0289229, -82.1561432]

// Google Maps URLs allow 9 waypoints between origin and destination
// (3 in a phone's web browser; the Maps app takes 9), so one link covers
// at most 10 legs of the drive.
export const MAX_LEGS_PER_LINK = 10

export type LatLon = [number, number]

export type MessageStop = {
  account_name: string
  // A sales visit unless labeled otherwise.
  activity_type?: 'sales_visit' | 'delivery' | 'brand_ambassador'
  city: string
  day_stop_order: number
  latitude: number | null
  longitude: number | null
}

export const ACTIVITY_LABELS = {
  sales_visit: 'Sales visit',
  delivery: 'Delivery',
  brand_ambassador: 'Brand ambassador',
} as const

export type RouteLink = {
  // Stop numbers (day_stop_order) this part drives to, e.g. 1-6.
  firstStop: number
  lastStop: number
  href: string
}

function point([lat, lon]: LatLon): string {
  return `${lat.toFixed(6)},${lon.toFixed(6)}`
}

// The same link, as short as Google still reads it: 5 decimals (about a
// metre) and commas left as they are. Printed as a QR code on the route
// sheets, where a shorter link makes a coarser, easier-to-scan code.
function compactDirectionsUrl(points: LatLon[]): string {
  const at = ([lat, lon]: LatLon) => `${lat.toFixed(5)},${lon.toFixed(5)}`
  const waypoints = points.slice(1, -1)
  return (
    `https://www.google.com/maps/dir/?api=1&origin=${at(points[0])}&destination=${at(points[points.length - 1])}` +
    `&travelmode=driving${waypoints.length > 0 ? `&waypoints=${waypoints.map(at).join('%7C')}` : ''}`
  )
}

function directionsUrl(points: LatLon[]): string {
  const params = new URLSearchParams({
    api: '1',
    origin: point(points[0]),
    destination: point(points[points.length - 1]),
    travelmode: 'driving',
  })
  const waypoints = points.slice(1, -1)
  if (waypoints.length > 0) params.set('waypoints', waypoints.map(point).join('|'))
  return `https://www.google.com/maps/dir/?${params.toString()}`
}

/** The day as one out-and-back trip from Keel Farms, split into as few
 * links as Google allows, with the legs shared evenly between them. Each
 * part starts where the previous one ended. Stops without a map location
 * can't be routed and are left out (the message still lists them). */
export function dayRouteLinks(stops: MessageStop[], { compact = false }: { compact?: boolean } = {}): RouteLink[] {
  const toUrl = compact ? compactDirectionsUrl : directionsUrl
  const routable = stops.filter(
    (s): s is MessageStop & { latitude: number; longitude: number } => s.latitude !== null && s.longitude !== null,
  )
  if (routable.length === 0) return []

  const points: LatLon[] = [HOME_BASE, ...routable.map((s): LatLon => [s.latitude, s.longitude]), HOME_BASE]
  const legs = points.length - 1
  const parts = Math.ceil(legs / MAX_LEGS_PER_LINK)
  const legsPerPart = Math.ceil(legs / parts)

  const links: RouteLink[] = []
  for (let start = 0; start < legs; start += legsPerPart) {
    const end = Math.min(start + legsPerPart, legs)
    // Point i (1..n) is routable[i - 1]; points 0 and n + 1 are Keel Farms.
    const partStops = routable.slice(start, Math.min(end, routable.length))
    links.push({
      firstStop: partStops[0]?.day_stop_order ?? routable[routable.length - 1].day_stop_order,
      lastStop: partStops[partStops.length - 1]?.day_stop_order ?? routable[routable.length - 1].day_stop_order,
      href: toUrl(points.slice(start, end + 1)),
    })
  }
  return links
}

// A prospect to drop in on during the day (see OnTheWayProspect).
export type DropIn = { name: string; city: string; after_stop: number; extra_miles: number }

/** Where a drop-in fits: `afterStop` counts the day's routable stops
 * (those with a map pin), 0 being the drive out from Keel Farms. */
export function dropInPlace(afterStop: number, stops: MessageStop[]): string {
  const routable = [...stops]
    .sort((a, b) => a.day_stop_order - b.day_stop_order)
    .filter((s) => s.latitude !== null && s.longitude !== null)
  if (afterStop <= 0) return 'on the way out'
  if (afterStop >= routable.length) return 'on the way back'
  return `after stop ${routable[afterStop - 1].day_stop_order}`
}

export function extraMilesLabel(miles: number): string {
  return miles < 0.1 ? 'under 0.1 extra mi' : `about ${miles.toFixed(1)} extra mi`
}

/** The message a manager sends a rep for one day, with any prospects on
 * the way the manager has looked up. */
export function repDayMessage(repName: string, dayLabel: string, stops: MessageStop[], dropIns: DropIn[] = []): string {
  const ordered = [...stops].sort((a, b) => a.day_stop_order - b.day_stop_order)
  const lines = [`Keel Farms route for ${repName}, ${dayLabel} (${ordered.length} ${ordered.length === 1 ? 'stop' : 'stops'})`]
  for (const s of ordered) {
    const noPin = s.latitude === null || s.longitude === null ? ' (no map pin, not in the route links)' : ''
    const activity = s.activity_type && s.activity_type !== 'sales_visit' ? ` [${ACTIVITY_LABELS[s.activity_type]}]` : ''
    lines.push(`${s.day_stop_order}. ${s.account_name}, ${s.city}${activity}${noPin}`)
  }

  const links = dayRouteLinks(ordered)
  if (links.length === 1) {
    lines.push('', 'Open in Google Maps (starts and ends at Keel Farms):', links[0].href)
  } else if (links.length > 1) {
    lines.push('', `Open in Google Maps, ${links.length} parts (starts and ends at Keel Farms):`)
    links.forEach((link, i) => {
      const range = link.firstStop === link.lastStop ? `stop ${link.firstStop}` : `stops ${link.firstStop}-${link.lastStop}`
      const back = i === links.length - 1 ? ', then back to Keel Farms' : ''
      lines.push(`Part ${i + 1} (${range}${back}): ${link.href}`)
    })
  }
  if (dropIns.length > 0) {
    lines.push('', 'If you have time, drop in with samples (not customers yet):')
    for (const d of dropIns) {
      lines.push(`- ${d.name}, ${d.city}: ${dropInPlace(d.after_stop, ordered)}, ${extraMilesLabel(d.extra_miles)}`)
    }
  }
  return lines.join('\n')
}
