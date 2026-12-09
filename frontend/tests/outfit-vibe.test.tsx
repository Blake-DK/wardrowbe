import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import React from 'react'
import { OutfitHistoryCard } from '@/components/outfit-history-card'
import type { Outfit } from '@/lib/types'

const OUTFIT: Outfit = {
  id: 'o1',
  occasion: 'casual',
  scheduled_for: '2026-12-09',
  status: 'accepted',
  name: null,
  replaces_outfit_id: null,
  cloned_from_outfit_id: null,
  source: 'on_demand',
  reasoning: null,
  style_notes: null,
  season: null,
  formality: null,
  palette: null,
  notes: null,
  highlights: null,
  weather: null,
  items: [],
  feedback: null,
  family_ratings: null,
  family_rating_average: null,
  family_rating_count: null,
  is_starter_suggestion: false,
  created_at: '2026-12-09T08:00:00Z',
}

function renderCard(outfit: Outfit) {
  const client = new QueryClient()
  return render(
    <QueryClientProvider client={client}>
      <OutfitHistoryCard outfit={outfit} onFeedback={() => {}} />
    </QueryClientProvider>
  )
}

describe('outfit vibe in history', () => {
  it('shows the vibe when one was given', () => {
    renderCard({ ...OUTFIT, vibe: 'relaxed but put together' })
    expect(screen.getByText('vibe')).toBeInTheDocument()
  })

  it('shows nothing extra without a vibe', () => {
    renderCard({ ...OUTFIT, vibe: null })
    expect(screen.queryByText('vibe')).not.toBeInTheDocument()
  })
})
