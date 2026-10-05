import type { ReactNode } from 'react'
import { Icon, type IconName } from './Icon'

export type EmptyStateProps = {
  icon?: IconName
  title: ReactNode
  hint?: ReactNode
  tone?: 'default' | 'error'
}

// Unifies the loading/error/empty-filtered-results pattern every view
// used to hand-roll separately (a bare "dashboard-empty" div with plain
// text) into one visually consistent block with an icon.
export function EmptyState({ icon = 'search', title, hint, tone = 'default' }: EmptyStateProps) {
  return (
    <div className={`empty-state${tone === 'error' ? ' empty-state-error' : ''}`}>
      <Icon name={tone === 'error' ? 'warning' : icon} width={28} height={28} className="empty-state-icon" />
      <p className="empty-state-title">{title}</p>
      {hint && <div className="empty-state-hint">{hint}</div>}
    </div>
  )
}
