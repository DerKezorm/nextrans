import { describe, expect, it } from 'vitest'

import { day, dayTime } from './format'

// E65 (ui 1.1.2): nextrans's settings write days and moments in the one form of all nex apps.
describe('days and moments in the settings', () => {
  const at = new Date(2027, 1, 4, 9, 5)

  it('writes a day with two digits each', () => {
    expect(day(at, 'de')).toBe('04.02.2027')
    expect(day(at, 'en')).toBe('04/02/2027')
  })

  it('writes a moment as today, yesterday or the day, with the time in 24 hours', () => {
    expect(dayTime(at, 'de')).toBe('04.02.2027, 09:05')
    expect(dayTime(new Date(at.getTime() + 8 * 3600 * 1000), 'en')).toBe('04/02/2027, 17:05')
    const now = new Date()
    const earlier = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 0, 1)
    expect(dayTime(earlier, 'de')).toBe('heute, 00:01')
    const before = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 23, 59)
    expect(dayTime(before, 'en')).toBe('yesterday, 23:59')
  })
})
