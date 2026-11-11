import { describe, expect, it } from 'vitest'
import { sortRepNames } from './repOrder'

describe('sortRepNames', () => {
  it('sorts alphabetically with former reps last', () => {
    expect(sortRepNames(['Casey', 'Former rep (0004)', 'Avery', 'Blake'])).toEqual([
      'Avery',
      'Blake',
      'Casey',
      'Former rep (0004)',
    ])
  })
})
