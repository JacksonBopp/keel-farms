import { describe, expect, it } from 'vitest'
import { sortRepNames } from './repOrder'

describe('sortRepNames', () => {
  it('sorts alphabetically with former reps last', () => {
    expect(sortRepNames(['Peter', 'Former rep (0004)', 'Carlos', 'Mohamed'])).toEqual([
      'Carlos',
      'Mohamed',
      'Peter',
      'Former rep (0004)',
    ])
  })
})
