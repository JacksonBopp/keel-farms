/** A rep's day as a text message: the stops in driving order, and Google
 * Maps links that open the whole day as one navigable route. The manager
 * pastes it into whatever they already use to reach reps (text, WhatsApp,
 * email), so reps never need access to the app. Links carry coordinates
 * only -- no account names, sales or grades leave the app through them.
 */

// Same home base as MapView/RouteMap (backend/app/core/constants.py).
const HOME_BASE: LatLon = [28.0289229, -82.1561432]

// Google Maps URLs allow 9 waypoints between origin and destination
// (3 in a phone's web browser; the Maps app takes 9), so one link covers
// at most 10 legs of the drive.
export const MAX_LEGS_PER_LINK = 10

type LatLon = [number, number]

export type MessageStop = {
  account_name: string
  city: string
  day_stop_order: number
  latitude: number | null
  longitude: number | null
}

export type RouteLink = {
  // Stop numbers (day_stop_order) this part drives to, e.g. 1-6.
  firstStop: number
  lastStop: number
  href: string
}

function point([lat, lon]: LatLon): string {
  return `${lat.toFixed(6)},${lon.toFixed(6)}`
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
export function dayRouteLinks(stops: MessageStop[]): RouteLink[] {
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
      href: directionsUrl(points.slice(start, end + 1)),
    })
  }
  return links
}

/** The message a manager sends a rep for one day. */
export function repDayMessage(repName: string, dayLabel: string, stops: MessageStop[]): string {
  const ordered = [...stops].sort((a, b) => a.day_stop_order - b.day_stop_order)
  const lines = [`Keel Farms route for ${repName}, ${dayLabel} (${ordered.length} ${ordered.length === 1 ? 'stop' : 'stops'})`]
  for (const s of ordered) {
    const noPin = s.latitude === null || s.longitude === null ? ' (no map pin, not in the route links)' : ''
    lines.push(`${s.day_stop_order}. ${s.account_name}, ${s.city}${noPin}`)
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
  return lines.join('\n')
}
