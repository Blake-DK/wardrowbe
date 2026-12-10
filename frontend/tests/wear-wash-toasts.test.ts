import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useLogWash, useLogWear } from '@/lib/hooks/use-items'
import { createQueryClient } from '@/lib/query-client'

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }))

// The item window shows its own message when a wear or wash is refused, so the global
// handler must not add a second toast (it rendered as a blank card behind the first).
describe('refused wear and wash', () => {
  beforeEach(() => {
    vi.mocked(toast.error).mockClear()
    vi.mocked(fetch).mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ detail: 'Refused', error_code: 'VALIDATION_ERROR' }),
    } as Response)
  })

  it.each([
    ['log wear', () => useLogWear()],
    ['mark washed', () => useLogWash()],
  ])('%s raises no global toast', async (_label, hook) => {
    const client = createQueryClient(() => 'global message')
    const wrapper = ({ children }: { children: React.ReactNode }) =>
      React.createElement(QueryClientProvider, { client }, children)
    const { result } = renderHook(hook, { wrapper })

    await act(async () => {
      await expect(result.current.mutateAsync({ id: 'item-1' })).rejects.toThrow()
    })

    expect(toast.error).not.toHaveBeenCalled()
  })
})
