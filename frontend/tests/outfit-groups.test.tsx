import React from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MatchDialog } from '@/components/outfits/match-dialog'
import { OutfitGroupView } from '@/components/outfits/outfit-group-view'

const push = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/components/outfits/outfit-card', () => ({
  OutfitCard: ({ outfit }: { outfit: { id: string } }) => <div>card {outfit.id}</div>,
}))
vi.mock('@/lib/hooks/use-family', () => ({
  useFamily: () => ({
    data: {
      members: [
        { id: 'me', display_name: 'Bramble' },
        { id: 'kid', display_name: 'Rowan' },
      ],
    },
  }),
}))

const look = (id: string, items: string[]) => ({
  id,
  occasion: 'casual',
  items: items.map((item) => ({ id: item, type: 'shirt', name: null, thumbnail_url: null, image_url: null })),
})

const GROUP = {
  id: 'g1',
  occasion: 'casual',
  day: '2026-12-12',
  brief: { formality: 'casual', palette: ['navy', 'white'], style_word: 'easy' },
  created_by: 'me',
  looks: [
    { member_id: 'me', display_name: 'Bramble', is_you: true, outfit: look('o-me', ['i1']), error_code: null },
    { member_id: 'kid', display_name: 'Rowan', is_you: false, outfit: look('o-kid', ['i2']), error_code: null },
    { member_id: 'owl', display_name: 'Owly', is_you: false, outfit: null, error_code: 'INSUFFICIENT_WARDROBE' },
  ],
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

function calls(method: string) {
  return vi
    .mocked(global.fetch)
    .mock.calls.filter(([, init]) => (init?.method ?? 'GET') === method)
    .map(([url, init]) => ({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null }))
}

function renderWithClient(node: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(global.fetch).mockReset()
  vi.mocked(global.fetch).mockImplementation(async () => json(GROUP))
})

describe('the Who picker', () => {
  it('starts a set for the people ticked, with the AI proposing the brief', async () => {
    renderWithClient(
      <MatchDialog
        day="2026-12-12"
        dayTitle="Saturday"
        dayWhen="other"
        occasion="casual"
        onClose={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByLabelText('Rowan'))
    fireEvent.click(screen.getByRole('button', { name: /start/ }))

    await waitFor(() =>
      expect(calls('POST')).toEqual([
        {
          url: '/api/v1/outfit-groups',
          body: { member_ids: ['me'], occasion: 'casual', day: '2026-12-12' },
        },
      ]),
    )
    await waitFor(() => expect(push).toHaveBeenCalledWith('/dashboard/outfits/groups/g1'))
  })
})

describe('the matching set', () => {
  it('shows the looks side by side and lets only the wearer answer theirs', async () => {
    renderWithClient(<OutfitGroupView groupId="g1" />)

    const mine = await screen.findByRole('region', { name: 'Bramble' })
    expect(within(mine).getByText('card o-me')).toBeInTheDocument()
    const theirs = screen.getByRole('region', { name: 'Rowan' })
    expect(within(theirs).queryByText(/card/)).not.toBeInTheDocument()
    expect(within(theirs).getByText('theirAnswer')).toBeInTheDocument()
    // Why a person got no look, from the error's own message.
    const failed = screen.getByRole('region', { name: 'Owly' })
    expect(within(failed).getByText('INSUFFICIENT_WARDROBE')).toBeInTheDocument()
  })

  it('asks again for one half, keeping the brief', async () => {
    renderWithClient(<OutfitGroupView groupId="g1" />)

    const theirs = await screen.findByRole('region', { name: 'Rowan' })
    fireEvent.click(within(theirs).getByRole('button', { name: /againFor/ }))

    await waitFor(() =>
      expect(calls('POST')).toEqual([
        { url: '/api/v1/outfit-groups/g1/again', body: { member_ids: ['kid'] } },
      ]),
    )
  })

  it('edits the brief', async () => {
    renderWithClient(<OutfitGroupView groupId="g1" />)

    fireEvent.click(await screen.findByRole('button', { name: /editBrief/ }))
    fireEvent.change(screen.getByLabelText('styleWord'), { target: { value: 'bright' } })
    fireEvent.click(screen.getByRole('button', { name: /saveBrief/ }))

    await waitFor(() =>
      expect(calls('PATCH')).toEqual([
        {
          url: '/api/v1/outfit-groups/g1',
          body: { brief: { formality: 'casual', palette: ['navy', 'white'], style_word: 'bright' } },
        },
      ]),
    )
  })
})
