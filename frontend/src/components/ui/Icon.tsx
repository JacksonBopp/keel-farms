import type { ReactNode, SVGProps } from 'react'

export type IconName =
  | 'lock'
  | 'unlock'
  | 'chevron-up'
  | 'chevron-down'
  | 'x'
  | 'check'
  | 'search'
  | 'map-pin'
  | 'warning'
  | 'menu'
  | 'list'
  | 'route'
  | 'clipboard'
  | 'trending-up'
  | 'bar-chart'
  | 'zap'
  | 'upload'
  | 'users'
  | 'message-circle'

// Hand-drawn, dependency-free stroke icons (no icon library) -- every use
// in this app pairs an icon with a visible text label, so these are
// aria-hidden by default rather than needing their own accessible name.
const ICON_PATHS: Record<IconName, ReactNode> = {
  lock: (
    <>
      <rect x="5" y="11" width="14" height="9" rx="2" />
      <path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </>
  ),
  unlock: (
    <>
      <rect x="5" y="11" width="14" height="9" rx="2" />
      <path d="M8 11V7a4 4 0 0 1 7.75-1.5" />
    </>
  ),
  'chevron-up': <path d="M6 15l6-6 6 6" />,
  'chevron-down': <path d="M6 9l6 6 6-6" />,
  x: <path d="M18 6 6 18M6 6l12 12" />,
  check: <path d="M5 13l4 4L19 7" />,
  search: (
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="M21 21l-4.35-4.35" />
    </>
  ),
  'map-pin': (
    <>
      <path d="M12 22s7-7.4 7-12.5A7 7 0 1 0 5 9.5C5 14.6 12 22 12 22z" />
      <circle cx="12" cy="9.5" r="2.5" />
    </>
  ),
  warning: (
    <>
      <path d="M12 2 1 21h22L12 2z" />
      <path d="M12 9v5" />
      <path d="M12 17h.01" />
    </>
  ),
  menu: (
    <>
      <path d="M3 6h18" />
      <path d="M3 12h18" />
      <path d="M3 18h18" />
    </>
  ),
  list: (
    <>
      <path d="M8 6h13M8 12h13M8 18h13" />
      <path d="M3 6h.01M3 12h.01M3 18h.01" />
    </>
  ),
  route: (
    <>
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="5" r="2" />
      <path d="M8 19h5a4 4 0 0 0 4-4V9a4 4 0 0 0-4-4H8" />
    </>
  ),
  clipboard: (
    <>
      <rect x="6" y="4" width="12" height="16" rx="2" />
      <path d="M9 4V3a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1" />
      <path d="M9 12h6M9 16h6" />
    </>
  ),
  'trending-up': (
    <>
      <path d="M3 17l6-6 4 4 8-8" />
      <path d="M15 7h6v6" />
    </>
  ),
  'bar-chart': <path d="M4 20V10M12 20V4M20 20v-7" />,
  zap: <path d="M13 2 4 14h6l-1 8 9-12h-6l1-8z" />,
  upload: <path d="M12 16V4M7 9l5-5 5 5M4 20h16" />,
  users: (
    <>
      <circle cx="9" cy="8" r="3.5" />
      <path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6.5 6.5 0 0 1 3.5 6" />
    </>
  ),
  'message-circle': (
    <path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5 8.4 8.4 0 0 1-3.9-.94L3 21l1.94-5.6A8.4 8.4 0 0 1 3.5 11.5a8.5 8.5 0 1 1 17.5 0z" />
  ),
}

type IconProps = SVGProps<SVGSVGElement> & { name: IconName }

export function Icon({ name, width = 16, height = 16, ...props }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={width}
      height={height}
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    >
      {ICON_PATHS[name]}
    </svg>
  )
}
