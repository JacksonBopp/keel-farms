import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { GradeBadge } from './GradeBadge'

describe('GradeBadge', () => {
  it('shows a letter grade with its action', () => {
    render(<GradeBadge grade="B" action="Maintain" />)
    expect(screen.getByText('B · Maintain')).toHaveClass('badge-grade-B')
  })

  it('shows a new account as TBD', () => {
    render(<GradeBadge grade="TBD" action="New account" />)
    expect(screen.getByText('TBD · New account')).toHaveClass('badge-grade-new')
  })
})
