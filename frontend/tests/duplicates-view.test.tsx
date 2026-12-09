import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { DuplicatesView } from '@/components/duplicates-view'

vi.mock('@/components/item-detail-dialog', () => ({
  ItemDetailDialog: ({ item, onOpenChange }: { item: { name: string }; onOpenChange: (open: boolean) => void }) => (
    <div role="dialog">
      {item.name}
      <button onClick={() => onOpenChange(false)}>close</button>
    </div>
  ),
}))

function renderWithClient(node: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

const item = (id: string) => ({
  id,
  name: `Tee ${id}`,
  type: 'tshirt',
  brand: 'Acme',
  primary_color: 'navy',
  wear_count: 0,
  image_url: `/api/v1/images/u/${id}.jpg?sig=a`,
  thumbnail_url: null,
})

function mockApi() {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input).split('?')[0]
    if (init?.method === 'POST') return new Response(url.includes('not-duplicates') ? null : '{}', { status: url.includes('not-duplicates') ? 204 : 200 })
    if (url === '/api/v1/items/b') return new Response(JSON.stringify({ ...item('b'), name: 'Tee b, new main photo' }))
    if (url === '/api/v1/duplicates')
      return new Response(JSON.stringify({ groups: [{ reasons: ['photo', 'details'], items: [item('a'), item('b'), item('c')] }] }))
    return new Response('{}', { status: 404 })
  })
}

function posts() {
  return vi
    .mocked(global.fetch)
    .mock.calls.filter(([, init]) => init?.method === 'POST')
    .map(([url, init]) => ({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null }))
}

describe('DuplicatesView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
  })

  it('archives every item but the one chosen to keep', async () => {
    mockApi()
    renderWithClient(<DuplicatesView />)

    const group = await screen.findByTestId('duplicate-group')
    expect(within(group).getByText('reasons.photo · reasons.details')).toBeInTheDocument()
    fireEvent.click(within(group).getAllByRole('radio')[1])
    fireEvent.click(within(group).getByRole('button', { name: 'keepSelected' }))

    await waitFor(() => expect(posts()).toHaveLength(2))
    expect(posts()).toEqual([
      { url: '/api/v1/items/a/archive', body: { reason: 'duplicate' } },
      { url: '/api/v1/items/c/archive', body: { reason: 'duplicate' } },
    ])
  })

  it('marks the whole group as different items', async () => {
    mockApi()
    renderWithClient(<DuplicatesView />)

    const group = await screen.findByTestId('duplicate-group')
    fireEvent.click(within(group).getByRole('button', { name: 'notDuplicates' }))

    await waitFor(() => expect(posts()).toHaveLength(1))
    expect(posts()[0]).toEqual({ url: '/api/v1/duplicates/not-duplicates', body: { item_ids: ['a', 'b', 'c'] } })
  })

  it('opens each item in the item window to compare them', async () => {
    mockApi()
    renderWithClient(<DuplicatesView />)

    const group = await screen.findByTestId('duplicate-group')
    const open = within(group).getAllByRole('button', { name: 'open' })
    expect(open).toHaveLength(3)
    fireEvent.click(open[1])
    expect(screen.getByRole('dialog')).toHaveTextContent('Tee b')
    // The window shows the item as loaded now, not the copy the Duplicates list holds.
    expect(await screen.findByText('Tee b, new main photo')).toBeInTheDocument()
    expect(within(group).getAllByRole('radio')[0]).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(posts()).toEqual([])
  })
})
