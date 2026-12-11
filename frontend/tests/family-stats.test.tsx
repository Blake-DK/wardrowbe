import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FamilyStatsView } from '@/components/family-stats'
import InsightsPage from '@/app/dashboard/insights/page'
import type { FamilyStats } from '@/lib/hooks/use-analytics'

vi.mock('next/image', () => ({ default: () => null }))
vi.mock('@/lib/hooks/use-translated-constants', () => ({
  useOccasionLabel: () => (o: string) => o,
  useTypeLabel: () => (t: string) => t,
}))
const features = vi.hoisted(() => ({ ai: true as boolean | undefined }))
vi.mock('@/lib/hooks/use-features', () => ({ useAiUiEnabled: () => features.ai }))
vi.mock('@/components/insights-statistics', () => ({ InsightsStatistics: () => <div>statistics</div> }))
vi.mock('@/components/insights-learned', () => ({ InsightsLearned: () => <div>learned</div> }))

const item = (id: string, name: string, wear_count: number, last_worn_at: string | null = null) => ({
  id,
  name,
  type: 'shirt',
  primary_color: null,
  thumbnail_path: null,
  thumbnail_url: null,
  wear_count,
  last_worn_at,
})

const STATS: FamilyStats = {
  members: [
    {
      user_id: 'a',
      display_name: 'Rowan',
      avatar_url: null,
      looks_accepted: 3,
      looks_answered: 4,
      looks_worn: 5,
      average_rating: 4.5,
      acceptance_rate: 75,
      most_worn: [item('i1', 'Plain tee', 9)],
      not_worn_lately: [item('i2', 'Linen shirt', 1, '2026-01-10')],
    },
    {
      user_id: 'b',
      display_name: 'Kane',
      avatar_url: null,
      looks_accepted: 0,
      looks_answered: 0,
      looks_worn: 0,
      average_rating: null,
      acceptance_rate: null,
      most_worn: [],
      not_worn_lately: [],
    },
  ],
  top_rated_looks: [
    { outfit_id: 'o1', user_id: 'b', occasion: 'casual', average_rating: 4.5, ratings: 2, thumbnail_urls: [] },
  ],
  month_start: '2026-12-01',
  most_worn_this_month: [{ user_id: 'a', value: 2 }],
  best_rating_this_month: [
    { user_id: 'b', value: 5 },
    { user_id: 'a', value: 4 },
  ],
}

describe('the family feed stats', () => {
  it('shows everyone side by side, with a dash where there is nothing yet', () => {
    render(<FamilyStatsView stats={STATS} />)
    const table = screen.getByRole('table')
    const rowan = within(table).getByRole('row', { name: /Rowan/ })
    expect(within(rowan).getAllByRole('cell').map((c) => c.textContent)).toEqual(['3', '5', '4.5', 'percent'])
    const kane = within(table).getByRole('row', { name: /Kane/ })
    expect(within(kane).getAllByRole('cell').map((c) => c.textContent)).toEqual(['0', '0', '-', '-'])
  })

  it('ranks the leaderboards and links a top-rated look to its page', () => {
    render(<FamilyStatsView stats={STATS} />)
    expect(screen.getAllByText('leaderboard.place')).toHaveLength(3)
    expect(screen.getByRole('link', { name: /topRated.whose/ })).toHaveAttribute('href', '/dashboard/outfits/o1')
    expect(screen.getByText('Plain tee')).toBeInTheDocument()
    expect(screen.getByText('Linen shirt')).toBeInTheDocument()
  })
})

describe('the Insights page', () => {
  it('is one page with what the app has learned below the statistics', () => {
    features.ai = true
    render(<InsightsPage />)
    expect(screen.getByText('statistics')).toBeInTheDocument()
    expect(screen.getByText('learned')).toBeInTheDocument()
  })

  it('leaves what the app has learned out with the AI off', () => {
    features.ai = false
    render(<InsightsPage />)
    expect(screen.getByText('statistics')).toBeInTheDocument()
    expect(screen.queryByText('learned')).not.toBeInTheDocument()
  })
})
