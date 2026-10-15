import type { GradeFlag } from '../../types'

const FLAG_LABELS: Record<GradeFlag, string> = {
  watching: 'Watching',
  dropped: 'Dropped a grade',
  falling_fast: 'Falling fast',
}

// A grade that just dropped, or may (see GradeFlag). Watching is a warning;
// the other two mean the grade came down.
export function GradeFlagBadge({ flag, title }: { flag: GradeFlag | null; title?: string }) {
  if (!flag) return null
  return (
    <span className={`badge ${flag === 'watching' ? 'badge-below_target' : 'badge-review'}`} title={title}>
      {FLAG_LABELS[flag]}
    </span>
  )
}
