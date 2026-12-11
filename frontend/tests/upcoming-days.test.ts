import { describe, expect, it } from 'vitest'
import { upcomingDays } from '@/components/outfits/week-view'

describe('upcomingDays', () => {
  it('gives today and the six days after it, across a month and year end', () => {
    expect(upcomingDays('2026-12-28')).toEqual([
      '2026-12-28',
      '2026-12-29',
      '2026-12-30',
      '2026-12-31',
      '2027-01-01',
      '2027-01-02',
      '2027-01-03',
    ])
  })
})
