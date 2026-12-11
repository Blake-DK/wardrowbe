import React from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { WeekView, daySlots } from '@/components/outfits/week-view'
import type { WeekDay } from '@/lib/hooks/use-week'

vi.mock('@/components/outfits/outfit-card', () => ({
  OutfitCard: ({ outfit }: { outfit: { id: string } }) => <div>card {outfit.id}</div>,
}))
vi.mock('@/lib/hooks/use-features', () => ({ useAiUiEnabled: () => true }))

const outfit = (id: string, occasion: string, extra: Record<string, unknown> = {}) => ({
  id,
  occasion,
  items: [],
  scheduled_for: null,
  planned_for: null,
  ...extra,
})

const WEEK: WeekDay[] = [
  {
    day: '2026-12-10',
    scheduled_occasions: ['office'],
    outfits: [{ part: 'planned', outfit: outfit('a', 'casual') as never }],
  },
  {
    day: '2026-12-11',
    scheduled_occasions: [],
    outfits: [
      {
        part: 'planned',
        outfit: outfit('look', 'casual', { planned_for: '2026-12-11' }) as never,
      },
    ],
  },
  ...['2026-12-12', '2026-12-13', '2026-12-14', '2026-12-15', '2026-12-16'].map((day) => ({
    day,
    scheduled_occasions: [],
    outfits: [],
  })),
]

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

function calls(method: string) {
  return vi
    .mocked(global.fetch)
    .mock.calls.filter(([, init]) => (init?.method ?? 'GET') === method)
    .map(([url, init]) => ({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null }))
}

function renderWeek() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <WeekView />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(global.fetch).mockReset()
  vi.mocked(global.fetch).mockImplementation(async (input) => {
    const url = String(input).split('?')[0]
    if (url === '/api/v1/outfits/week') return json({ days: WEEK })
    return json(outfit('new', 'office'))
  })
})

describe('daySlots', () => {
  it('holds a slot for each scheduled occasion first, then the occasions of the outfits', () => {
    const slots = daySlots(WEEK[0])
    expect(slots.map((s) => [s.occasion, s.scheduled, s.outfits.length])).toEqual([
      ['office', true, 0],
      ['casual', false, 1],
    ])
  })
})

describe('WeekView', () => {
  it('shows seven days from today with their outfits', async () => {
    renderWeek()
    expect(await screen.findByText('today')).toBeInTheDocument()
    expect(screen.getByText('tomorrow')).toBeInTheDocument()
    expect(screen.getByText('card a')).toBeInTheDocument()
    expect(screen.getByText('card look')).toBeInTheDocument()
    expect(screen.getAllByText('putSavedLook')).toHaveLength(7)
  })

  it("asks Suggest for an empty scheduled slot with that day's date", async () => {
    renderWeek()
    const office = await screen.findByRole('region', { name: 'office' })
    fireEvent.click(within(office).getByRole('button', { name: /suggest/ }))

    await waitFor(() =>
      expect(calls('POST')).toContainEqual({
        url: '/api/v1/outfits/suggest-options',
        body: { occasion: 'office', target_date: '2026-12-10' },
      }),
    )
  })

  it('takes a saved look off its day', async () => {
    renderWeek()
    fireEvent.click(await screen.findByRole('button', { name: /removeFromDay/ }))

    await waitFor(() =>
      expect(calls('DELETE').map((c) => c.url)).toEqual(['/api/v1/outfits/look/plan']),
    )
  })
})
