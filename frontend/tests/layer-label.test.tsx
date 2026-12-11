import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import constants from '../messages/en/constants.json'
import { useLayerLabel } from '@/lib/hooks/use-translated-constants'

// The real English catalogue, so the fallback from layers to roles to the raw value is exercised.
vi.mock('next-intl', () => ({
  useLocale: () => 'en',
  useTranslations: (namespace: string) => {
    const section = namespace.split('.').slice(1).reduce(
      (node: Record<string, unknown>, part) => node[part] as Record<string, unknown>,
      constants as unknown as Record<string, unknown>
    ) as Record<string, string>
    const t = (key: string) => section[key]
    t.has = (key: string) => key in section
    return t
  },
}))

describe('useLayerLabel', () => {
  it('names the plain layers, then body roles, then makes anything else readable', () => {
    const { result } = renderHook(() => useLayerLabel())
    expect(result.current('base')).toBe('Base layer')
    expect(result.current('Outer')).toBe('Outer layer')
    expect(result.current('outer_layer')).toBe('Outer layer')
    expect(result.current('full_body')).toBe('Full body')
    expect(result.current('statement_piece')).toBe('Statement piece')
  })
})
