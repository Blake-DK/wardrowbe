import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useDescribeRuleWarning } from '@/lib/studio/rule-warnings'

describe('outfit-rules warnings in Studio', () => {
  it('names a known code and shows nothing raw for an unknown one', () => {
    const { result } = renderHook(() => useDescribeRuleWarning())
    expect(
      result.current({
        code: 'OUTSIDE_OCCASION',
        params: { type: 'dress', formality: 'formal', occasion: 'casual' },
      })
    ).toBe('OUTSIDE_OCCASION')
    expect(result.current({ code: 'NO_FOOTWEAR', params: {} })).toBe('NO_FOOTWEAR')
    expect(result.current({ code: 'SOMETHING_NEW', params: {} })).toBeNull()
  })
})
