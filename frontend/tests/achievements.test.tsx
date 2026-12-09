import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { AchievementsView } from '@/components/achievements'

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

const badge = (id: string, category: string, counter: string, target: number, progress: number, unlocked: string | null, seen = true) => ({
  id, category, counter, target, progress, unlocked_at: unlocked, seen,
})

const DATA = {
  points: 130,
  level: 2,
  level_start: 100,
  next_level_at: 250,
  current_streak: 4,
  longest_streak: 9,
  freezes_left: 1,
  counts: {},
  badges: [
    badge('items_added_1', 'wardrobe', 'items_added', 1, 1, '2026-12-01T00:00:00+04:00', false),
    badge('items_added_50', 'wardrobe', 'items_added', 50, 20, null),
    badge('streak_3', 'streak', 'streak', 3, 3, '2026-12-05T00:00:00+04:00'),
  ],
}

describe('AchievementsView', () => {
  beforeEach(() => {
    vi.mocked(global.fetch).mockReset()
    vi.mocked(global.fetch).mockImplementation(async (input) =>
      String(input).startsWith('/api/v1/achievements/seen') ? new Response(null, { status: 204 }) : json(DATA)
    )
  })

  it('shows level, streak and badges grouped with progress, and marks new badges seen', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <AchievementsView />
      </QueryClientProvider>
    )

    expect(await screen.findByText('badges.items_added_50')).toBeInTheDocument()
    expect(screen.getByText('level')).toBeInTheDocument()
    expect(screen.getByText('streak.days')).toBeInTheDocument()
    expect(screen.getByText('categories.wardrobe')).toBeInTheDocument()
    expect(screen.getByText('categories.streak')).toBeInTheDocument()
    expect(screen.queryByText('categories.loyalty')).toBeInTheDocument()
    expect(screen.getByText('new')).toBeInTheDocument()
    await waitFor(() =>
      expect(
        vi.mocked(global.fetch).mock.calls.some(
          ([url, init]) => String(url) === '/api/v1/achievements/seen' && init?.method === 'POST'
        )
      ).toBe(true)
    )
  })
})
