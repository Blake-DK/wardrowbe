import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { ShoppingListView, WardrobeGapsView } from '@/components/wardrobe-gaps'

function renderWithClient(node: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

const product = (name: string, url: string) => ({
  name,
  shop: 'shop.example.com',
  url,
  price: '£30',
  reason: 'Goes with your shirts',
  thumbnail_url: null,
  image_url: null,
})

const want = {
  id: 'w1',
  staple_key: null,
  title: 'Navy chinos',
  type: null,
  color: null,
  notes: null,
  status: 'wanted',
  bought_at: null,
  created_at: '2026-12-04T10:00:00Z',
  search_status: 'found',
  search_results: [
    product('Slim chinos', 'https://shop.example.com/a'),
    product('Straight chinos', 'https://shop.example.com/b'),
  ],
  product: null,
}

const GAPS = {
  staples_set: 'menswear',
  staples_set_guessed: true,
  staples: [],
  gaps: [],
  wants: [want],
}

const IDEA = { title: 'Grey jumper', type: 'sweater', color: 'gray', reason: 'Layers over shirts' }

function mockApi(features: Record<string, unknown>) {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input).split('?')[0]
    if (url === '/api/v1/health/features') return json(features)
    if (url === '/api/v1/wardrobe-gaps' && (init?.method ?? 'GET') === 'GET') return json(GAPS)
    if (url === '/api/v1/wardrobe-gaps/ideas') return json({ ideas: [IDEA] })
    return json(want)
  })
}

function calls(method: string) {
  return vi
    .mocked(global.fetch)
    .mock.calls.filter(([, init]) => init?.method === method)
    .map(([url, init]) => ({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null }))
}

describe('WardrobeGapsView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
  })

  it('suggests ideas and adds one only when chosen', async () => {
    mockApi({ ai_text: true, photo_search: false })
    renderWithClient(<WardrobeGapsView />)

    fireEvent.click(await screen.findByRole('button', { name: /get/ }))
    expect(await screen.findByText('Grey jumper')).toBeInTheDocument()
    expect(calls('POST').map((c) => c.url)).toEqual(['/api/v1/wardrobe-gaps/ideas'])

    fireEvent.click(screen.getByRole('button', { name: /addToList/ }))
    await waitFor(() =>
      expect(calls('POST')).toContainEqual({
        url: '/api/v1/wardrobe-gaps/wants',
        body: {
          title: 'Grey jumper',
          type: 'sweater',
          color: 'gray',
          notes: 'Layers over shirts',
          status: 'wanted',
        },
      })
    )
  })

  it('hides ideas and shop search when they are off', async () => {
    mockApi({ ai_text: false, photo_search: false })
    renderWithClient(<WardrobeGapsView />)
    expect(await screen.findByText('staplesTitle')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /get/ })).not.toBeInTheDocument()
    cleanup()

    renderWithClient(<ShoppingListView />)
    expect(await screen.findByText('Navy chinos')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /shop.find/ })).not.toBeInTheDocument()
  })

  it('keeps the shopping list on its own page, linked from Wardrobe gaps', async () => {
    mockApi({ ai_text: false, photo_search: false })
    renderWithClient(<WardrobeGapsView />)
    expect(await screen.findByText('staplesTitle')).toBeInTheDocument()
    expect(screen.queryByText('Navy chinos')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('addPlaceholder')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /openList/ })).toHaveAttribute('href', '/dashboard/shopping-list')
    cleanup()

    renderWithClient(<ShoppingListView />)
    expect(await screen.findByText('Navy chinos')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'listTitle' })).toBeInTheDocument()
    expect(screen.getByPlaceholderText('addPlaceholder')).toBeInTheDocument()
    expect(screen.queryByText('staplesTitle')).not.toBeInTheDocument()
  })

  it('lets the owner choose one of the products found', async () => {
    mockApi({ ai_text: false, photo_search: true })
    renderWithClient(<ShoppingListView />)

    expect(await screen.findByText('Slim chinos')).toBeInTheDocument()
    const choices = screen.getAllByRole('button', { name: /choose/ })
    fireEvent.click(choices[1])
    await waitFor(() =>
      expect(calls('POST')).toContainEqual({
        url: '/api/v1/wardrobe-gaps/wants/w1/choose',
        body: { index: 1 },
      })
    )

    const entry = screen.getByText('Navy chinos').closest('li') as HTMLElement
    fireEvent.click(within(entry).getByRole('button', { name: /noneOfThese/ }))
    await waitFor(() =>
      expect(calls('DELETE').map((c) => c.url)).toContain('/api/v1/wardrobe-gaps/wants/w1/results')
    )
  })

  it('scans a tag onto the list and starts a search for it', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input).split('?')[0]
      if (url === '/api/v1/health/features') return json({ ai_text: false, photo_search: true })
      if (url === '/api/v1/wardrobe-gaps' && (init?.method ?? 'GET') === 'GET') return json(GAPS)
      if (url === '/api/v1/photo-matching/label/read')
        return json({
          brand: 'Acme',
          product_name: 'Relaxed Shirt',
          article_number: '0912345001',
          colour: 'Ecru',
          size: 'M',
          material: null,
          shop: null,
          item_type: 'shirt',
          primary_color: 'cream',
          product_url: 'https://shop.example.com/p/0912345001',
          barcode: '0194378492830',
        })
      return json({ ...want, id: 'w2', title: 'Acme Relaxed Shirt' })
    })
    renderWithClient(<ShoppingListView />)

    const input = await screen.findByLabelText('scanTag')
    fireEvent.change(input, { target: { files: [new File(['x'], 'tag.jpg', { type: 'image/jpeg' })] } })

    // The tag photo goes up as a form, so only the JSON posts are read here.
    const posts = () =>
      vi
        .mocked(global.fetch)
        .mock.calls.filter(([, init]) => init?.method === 'POST')
        .map(([url, init]) => ({
          url: String(url),
          body: typeof init?.body === 'string' ? JSON.parse(init.body) : null,
        }))
    await waitFor(() =>
      expect(posts().map((c) => c.url)).toContain('/api/v1/wardrobe-gaps/wants/w2/find')
    )
    const added = posts().find((c) => c.url === '/api/v1/wardrobe-gaps/wants')
    expect(added?.body).toMatchObject({ title: 'Acme Relaxed Shirt', type: 'shirt', color: 'cream' })
    expect(added?.body.notes.split('\n')[0]).toBe('Article number: 0912345001')
    expect(added?.body.notes).toContain('Barcode (EAN/UPC): 0194378492830')
    expect(added?.body.notes).toContain(
      "Product page from the tag's QR code: https://shop.example.com/p/0912345001"
    )
  })

  it('shows Buy buttons and the chosen price', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input).split('?')[0]
      if (url === '/api/v1/health/features') return json({ ai_text: false, photo_search: true })
      if (url === '/api/v1/wardrobe-gaps' && (init?.method ?? 'GET') === 'GET')
        return json({
          ...GAPS,
          wants: [{ ...want, product: product('Slim chinos', 'https://shop.example.com/a') }],
        })
      return json(want)
    })
    renderWithClient(<ShoppingListView />)

    const entry = (await screen.findByText('Navy chinos')).closest('li') as HTMLElement
    expect(within(entry).getAllByText('£30').length).toBeGreaterThan(0)
    const buy = within(entry).getAllByRole('link', { name: /buy/ })
    // The chosen product's button, then one for each product found.
    expect(buy).toHaveLength(3)
    expect(buy[0]).toHaveAttribute('href', 'https://shop.example.com/a')
    expect(buy[2]).toHaveAttribute('href', 'https://shop.example.com/b')
  })
})
