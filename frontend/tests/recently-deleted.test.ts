import { describe, it, expect } from 'vitest'
import { daysLeft } from '@/lib/recently-deleted'
import { mergeBulkBatches } from '@/lib/bulk-batches'

describe('daysLeft', () => {
  const now = new Date('2026-12-10T12:00:00Z')

  it('counts whole days until the purge, rounding up', () => {
    expect(daysLeft('2027-01-09T12:00:00Z', now)).toBe(30)
    expect(daysLeft('2026-12-11T00:00:00Z', now)).toBe(1)
  })

  it('is 0 once the purge time has passed, and null without one', () => {
    expect(daysLeft('2026-12-09T12:00:00Z', now)).toBe(0)
    expect(daysLeft(null, now)).toBeNull()
  })
})

describe('mergeBulkBatches', () => {
  it('joins the deleted ids of every batch so Undo restores them all', () => {
    const merged = mergeBulkBatches(
      { deleted: 2, failed: 0, errors: [], deleted_ids: ['a', 'b'], has_more: true },
      { deleted: 1, failed: 1, errors: ['x'], deleted_ids: ['c'], has_more: false },
      ['deleted', 'failed']
    )
    expect(merged.deleted).toBe(3)
    expect(merged.failed).toBe(1)
    expect(merged.deleted_ids).toEqual(['a', 'b', 'c'])
    expect(merged.errors).toEqual(['x'])
    expect(merged.has_more).toBe(false)
  })
})
