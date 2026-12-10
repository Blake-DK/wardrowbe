import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { OutfitCard } from '@/components/outfits/outfit-card'
import type { Outfit } from '@/lib/hooks/use-outfits'

vi.mock('@/lib/api', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('@/lib/hooks/use-user', () => ({
  useUserToday: () => () => '2026-12-09',
}))

function items(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    id: `i${i}`,
    type: 'shirt',
    name: `Item ${i}`,
    thumbnail_url: `/thumb/${i}.jpg`,
  }))
}

function renderCard(count: number) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const outfit = {
    id: 'o1',
    occasion: 'casual',
    scheduled_for: '2026-12-09',
    source: 'manual',
    status: 'accepted',
    feedback: null,
    items: items(count),
  }
  render(<OutfitCard outfit={outfit as unknown as Outfit} />, { wrapper })
  return screen.getByTestId('outfit-card-photos')
}

describe('outfit card photos', () => {
  it.each([
    [1, 1],
    [3, 3],
    [4, 4],
  ])('%i photos take %i columns, so no empty strip is left', (count, columns) => {
    const grid = renderCard(count)

    expect(grid.style.gridTemplateColumns).toBe(`repeat(${columns}, minmax(0, 1fr))`)
    expect(grid.children).toHaveLength(columns)
  })

  it('keeps more than four items to one row of three photos and a count', () => {
    const grid = renderCard(6)

    expect(grid.style.gridTemplateColumns).toBe('repeat(4, minmax(0, 1fr))')
    expect(grid.querySelectorAll('img')).toHaveLength(3)
    expect(screen.getByText('+3')).toBeInTheDocument()
  })
})
