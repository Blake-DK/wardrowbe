import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { OutfitCard } from '@/components/outfits/outfit-card'
import { api } from '@/lib/api'
import type { Outfit } from '@/lib/hooks/use-outfits'

vi.mock('@/lib/api', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('@/lib/hooks/use-user', () => ({
  useUserToday: () => () => '2026-12-09',
}))

const BASE = {
  id: 'o1',
  occasion: 'casual',
  scheduled_for: '2026-12-09',
  name: 'Saturday',
  source: 'manual',
  items: [],
  feedback: null,
} as const

function renderCard(outfit: Partial<Outfit>, props: { selectMode?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(<OutfitCard outfit={{ ...BASE, ...outfit } as unknown as Outfit} {...props} />, {
    wrapper,
  })
}

afterEach(() => {
  vi.mocked(api.post).mockReset()
})

describe('outfit card voting', () => {
  it('accepts a waiting outfit without opening it', async () => {
    vi.mocked(api.post).mockResolvedValue({})
    renderCard({ status: 'pending' })

    expect(screen.getByRole('button', { name: 'dismiss' })).toBeInTheDocument()
    const opened = fireEvent.click(screen.getByRole('button', { name: 'accept' }))

    expect(opened).toBe(false)
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/outfits/o1/accept'))
  })

  it('shows the stars and lets an accepted outfit be rated again', () => {
    renderCard({
      status: 'accepted',
      feedback: { rating: 4, comment: null } as Outfit['feedback'],
    })

    expect(screen.getByLabelText('ratedStars')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'update' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('hides voting while selecting outfits', () => {
    renderCard({ status: 'pending' }, { selectMode: true })
    expect(screen.queryByRole('button', { name: 'accept' })).not.toBeInTheDocument()
  })
})
