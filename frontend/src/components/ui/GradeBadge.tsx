import type { AccountGrade } from '../../types'

// The sponsor's own grading vocabulary: A = Grow (weekly), B = Maintain
// (bi-weekly), C = Monitor (monthly), D = Call Only or Drop (no route stop).
// TBD = a new account in its first 60 days, not graded yet.
export function GradeBadge({ grade, action }: { grade: AccountGrade | null; action: string }) {
  if (!grade) return <span className="badge badge-grade-new">New</span>
  if (grade === 'TBD') return <span className="badge badge-grade-new">{`TBD · ${action}`}</span>
  return <span className={`badge badge-grade-${grade}`}>{`${grade} · ${action}`}</span>
}
