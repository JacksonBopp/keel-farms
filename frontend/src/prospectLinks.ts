import type { Prospect } from './types'

// Same home base as MapView/RouteMap (backend/app/core/constants.py).
const HOME_BASE = '28.0289229,-82.1561432'

type LinkTarget = Pick<Prospect, 'name' | 'street_address' | 'city' | 'latitude' | 'longitude'>

export type ProspectLink = { label: string; href: string }

/** Ways to act on a prospect: see the place, get there, find a phone number. */
export function prospectLinks(p: LinkTarget): ProspectLink[] {
  const place = [p.name, p.street_address, p.city, 'FL'].filter(Boolean).join(', ')
  return [
    { label: 'Map', href: `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(place)}` },
    {
      label: 'Directions',
      href: `https://www.google.com/maps/dir/?api=1&origin=${HOME_BASE}&destination=${p.latitude},${p.longitude}`,
    },
    {
      label: 'Phone & website',
      href: `https://www.google.com/search?q=${encodeURIComponent(`${p.name} ${p.city} FL`)}`,
    },
  ]
}
