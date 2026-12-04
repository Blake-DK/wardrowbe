import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { PhotoMatchingView } from '@/components/photo-matching'
import { Sidebar } from '@/components/sidebar'
import { MobileSidebar } from '@/components/mobile-sidebar'

const openLightbox = vi.fn()
vi.mock('@/lib/lightbox-context', () => ({
  useLightbox: () => ({ open: openLightbox, close: vi.fn(), setIndex: vi.fn() }),
}))

function renderWithClient(node: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function json(data: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(data), { status })
}

const item = (id: string) => ({
  id,
  name: `Tee ${id}`,
  type: 'tshirt',
  primary_color: 'grey',
  image_url: `/api/v1/images/u/${id}.jpg?sig=a`,
  medium_url: null,
  thumbnail_url: null,
})

const photo = (id: string, view: string) => ({
  id,
  view,
  confidence: 0.9,
  image_url: `/api/v1/images/u/${id}.jpg?sig=a`,
  medium_url: null,
  thumbnail_url: null,
})

const ROUTES: Record<string, unknown> = {
  '/api/v1/health/features': { photo_search: true, background_removal: false, max_upload_size_mb: 20 },
  '/api/v1/photo-matching/summary': {
    enabled: true,
    swapped: 1,
    waiting: 1,
    not_found: 1,
    searching: 0,
  },
  '/api/v1/photo-matching/swapped': {
    total: 1,
    rows: [
      {
        suggestion_id: 'swap-1',
        item: item('i1'),
        original: { image_url: '/api/v1/images/u/mine.jpg?sig=a', medium_url: null, thumbnail_url: null },
        photos: [photo('p1', 'front'), photo('p2', 'back')],
        product_name: 'Acme Logo Tee',
        source_url: 'https://www.shop.example.com/p',
        decided_at: '2026-12-03T10:00:00Z',
      },
    ],
  },
  '/api/v1/photo-matching/waiting': {
    total: 1,
    rows: [
      {
        suggestion_id: 'wait-1',
        item: item('i2'),
        photos: [photo('p3', 'worn_front')],
        product_name: null,
        source_url: null,
        created_at: '2026-12-03T10:00:00Z',
      },
    ],
  },
  '/api/v1/photo-matching/not-found': {
    total: 1,
    rows: [{ item: item('i3'), state: 'failed', hint: null }],
  },
}

function mockApi(overrides: Record<string, unknown> = {}) {
  const routes = { ...ROUTES, ...overrides }
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input).split('?')[0]
    if (init?.method === 'POST') return json(url.endsWith('/undo') ? item('i1') : {}, url.endsWith('/keep') ? 204 : 200)
    if (url in routes) return json(routes[url])
    return json({}, 404)
  })
}

function posts() {
  return vi
    .mocked(global.fetch)
    .mock.calls.filter(([, init]) => init?.method === 'POST')
    .map(([url, init]) => ({ url: String(url), body: init?.body }))
}

describe('PhotoMatchingView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
    window.localStorage.clear()
  })

  it('shows the three sections with their counts and the swapped photos first', async () => {
    mockApi()
    renderWithClient(<PhotoMatchingView />)

    await waitFor(() =>
      expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
        'tabs.swapped1',
        'tabs.waiting1',
        'tabs.notFound1',
      ])
    )
    const row = await screen.findByTestId('swapped-row')
    expect(within(row).getByText('Acme Logo Tee')).toBeInTheDocument()
    const labels = within(row).getAllByRole('listitem').map((li) => li.textContent)
    expect(labels).toEqual(['yours', 'views.front', 'views.back'])
    const link = within(row).getByRole('link')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(link).toHaveAttribute('target', '_blank')
  })

  it('opens a tapped photo full size, with the whole strip to swipe through', async () => {
    mockApi()
    renderWithClient(<PhotoMatchingView />)

    const row = await screen.findByTestId('swapped-row')
    const buttons = within(row).getAllByRole('button', { name: /^viewLarger: / })
    expect(buttons).toHaveLength(3)
    fireEvent.click(buttons[2])

    expect(openLightbox).toHaveBeenCalledTimes(1)
    const [slides, index] = openLightbox.mock.calls[0]
    expect(index).toBe(2)
    expect(slides.map((s: { itemName: string }) => s.itemName)).toEqual(['yours', 'views.front', 'views.back'])
    expect(slides[0].uri).toBe('/api/v1/images/u/mine.jpg?sig=a')
  })

  it('keeps and undoes swaps', async () => {
    mockApi()
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByText('swapped.keep'))
    await waitFor(() =>
      expect(posts().map((p) => p.url)).toContain('/api/v1/photo-matching/swapped/swap-1/keep')
    )
    fireEvent.click(screen.getByText('swapped.undo'))
    await waitFor(() =>
      expect(posts().map((p) => p.url)).toContain('/api/v1/photo-matching/swapped/swap-1/undo')
    )
  })

  it('uses or declines a waiting suggestion', async () => {
    mockApi()
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.waiting/ }))
    const row = await screen.findByTestId('waiting-row')
    fireEvent.click(within(row).getByText('accept'))
    await waitFor(() =>
      expect(posts().map((p) => p.url)).toContain('/api/v1/items/i2/photo-suggestion/accept')
    )
    fireEvent.click(within(row).getByText('decline'))
    await waitFor(() =>
      expect(posts().map((p) => p.url)).toContain('/api/v1/items/i2/photo-suggestion/decline')
    )
  })

  it('offers possible products to choose one of, or none', async () => {
    mockApi({
      '/api/v1/photo-matching/waiting': {
        total: 1,
        rows: [
          {
            suggestion_id: 'opt-1',
            kind: 'options',
            item: item('i4'),
            photos: [
              { ...photo('o1', 'front'), product_name: 'Acme Tee', source_url: 'https://shop.example.com/a' },
              { ...photo('o2', 'front'), product_name: null, source_url: 'https://shop.example.com/b' },
            ],
            product_name: null,
            source_url: null,
            created_at: '2026-12-03T10:00:00Z',
          },
        ],
      },
    })
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.waiting/ }))
    const row = await screen.findByTestId('options-row')
    expect(screen.queryByTestId('waiting-row')).not.toBeInTheDocument()
    const options = within(row).getAllByTestId('option')
    expect(options).toHaveLength(2)
    expect(within(options[0]).getByText('Acme Tee')).toBeInTheDocument()
    expect(within(options[1]).getByText('waiting.options.option')).toBeInTheDocument()
    expect(within(options[0]).getByRole('link')).toHaveAttribute('href', 'https://shop.example.com/a')

    fireEvent.click(within(options[1]).getByRole('button', { name: /^waiting.options.choose/ }))
    await waitFor(() =>
      expect(posts()).toContainEqual({
        url: '/api/v1/photo-matching/waiting/opt-1/choose',
        body: JSON.stringify({ photo_id: 'o2' }),
      })
    )
    fireEvent.click(within(row).getByText('waiting.options.none'))
    await waitFor(() =>
      expect(posts().map((p) => p.url)).toContain('/api/v1/photo-matching/waiting/opt-1/none')
    )
  })

  it('sends the details and the label photo to search again', async () => {
    mockApi()
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    const row = await screen.findByTestId('not-found-row')
    expect(within(row).getByText('notFound.state.failed')).toBeInTheDocument()
    fireEvent.click(within(row).getByText('notFound.giveDetails'))
    fireEvent.change(within(row).getByLabelText('form.brand'), { target: { value: ' Acme ' } })
    expect(within(row).getByLabelText('form.productUrl')).toHaveAccessibleDescription(
      'form.linkTip'
    )
    fireEvent.change(within(row).getByLabelText('form.productUrl'), {
      target: { value: 'https://shop.example.com/p' },
    })
    const label = new File(['x'], 'label.jpg', { type: 'image/jpeg' })
    fireEvent.change(within(row).getByLabelText('form.label'), { target: { files: [label] } })
    fireEvent.click(within(row).getByText('form.searchAgain'))

    await waitFor(() => expect(posts()).toHaveLength(1))
    const [{ url, body }] = posts()
    expect(url).toBe('/api/v1/photo-matching/items/i3/search')
    const form = body as FormData
    expect(form.get('brand')).toBe('Acme')
    expect(form.get('product_url')).toBe('https://shop.example.com/p')
    expect(form.get('shop')).toBeNull()
    expect((form.get('label') as File).name).toBe('label.jpg')
  })

  it('fills in the shop from the brand but never over what the owner typed', async () => {
    mockApi({
      '/api/v1/photo-matching/summary': {
        enabled: true,
        swapped: 0,
        waiting: 0,
        not_found: 1,
        searching: 0,
        shop_sites: ['next.ae', 'next.co.uk', 'marksandspencer.ae'],
      },
    })
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    const row = await screen.findByTestId('not-found-row')
    fireEvent.click(within(row).getByText('notFound.giveDetails'))
    const brand = within(row).getByLabelText('form.brand')
    const shop = within(row).getByLabelText('form.shop') as HTMLInputElement

    fireEvent.change(brand, { target: { value: 'Marks & Spencer' } })
    await waitFor(() => expect(shop.value).toBe('marksandspencer.ae'))
    fireEvent.change(brand, { target: { value: 'Next' } })
    expect(shop.value).toBe('next.ae')
    fireEvent.change(brand, { target: { value: 'Acme' } })
    expect(shop.value).toBe('')

    fireEvent.change(shop, { target: { value: 'Dubai Mall' } })
    fireEvent.change(brand, { target: { value: 'Next' } })
    expect(shop.value).toBe('Dubai Mall')
  })

  it('remembers what was typed but not sent, until it is sent', async () => {
    mockApi()
    const first = renderWithClient(<PhotoMatchingView />)
    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    let row = await screen.findByTestId('not-found-row')
    fireEvent.click(within(row).getByText('notFound.giveDetails'))
    fireEvent.change(within(row).getByLabelText('form.brand'), { target: { value: 'Acme' } })
    fireEvent.change(within(row).getByLabelText('form.notes'), { target: { value: 'Bought 2024' } })
    first.unmount()

    renderWithClient(<PhotoMatchingView />)
    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    row = await screen.findByTestId('not-found-row')
    expect((within(row).getByLabelText('form.brand') as HTMLInputElement).value).toBe('Acme')
    expect((within(row).getByLabelText('form.notes') as HTMLTextAreaElement).value).toBe('Bought 2024')

    fireEvent.click(within(row).getByText('form.searchAgain'))
    await waitFor(() => expect(window.localStorage.getItem('photo-matching-draft:i3')).toBeNull())
  })

  it('shows items without a match one at a time', async () => {
    mockApi({
      '/api/v1/photo-matching/not-found': {
        total: 2,
        rows: [
          { item: item('i3'), state: 'failed', hint: null },
          { item: item('i4'), state: 'not_searched', hint: null },
        ],
      },
    })
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    expect(await screen.findAllByTestId('not-found-row')).toHaveLength(1)
    expect(screen.getByText('Tee i3')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'next' }))
    expect(await screen.findByText('Tee i4')).toBeInTheDocument()
    expect(screen.queryByText('Tee i3')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'next' }))
    expect(await screen.findByText('Tee i3')).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('region'), { key: 'ArrowLeft' })
    expect(await screen.findByText('Tee i4')).toBeInTheDocument()
  })

  it('shows a running search and checks on it until it ends', async () => {
    mockApi({
      '/api/v1/photo-matching/not-found': {
        total: 1,
        rows: [{ item: item('i3'), state: 'searching', hint: { brand: 'Acme', shop: null, product_name: null, product_url: null, notes: null, label: null } }],
      },
    })
    renderWithClient(<PhotoMatchingView />)

    fireEvent.click(await screen.findByRole('tab', { name: /tabs.notFound/ }))
    const row = await screen.findByTestId('not-found-row')
    expect(within(row).getByText('notFound.state.searching')).toBeInTheDocument()
    expect(within(row).getByText('notFound.giveDetails').closest('button')).toBeDisabled()
  })

  it('says the search is off instead of listing anything', async () => {
    mockApi({ '/api/v1/health/features': { photo_search: false } })
    renderWithClient(<PhotoMatchingView />)

    expect(await screen.findByText('off')).toBeInTheDocument()
    expect(screen.queryByRole('tab')).toBeNull()
    expect(
      vi.mocked(global.fetch).mock.calls.some(([url]) => String(url).includes('/photo-matching'))
    ).toBe(false)
  })
})

describe.each([
  ['desktop sidebar', () => <Sidebar />],
  ['mobile sidebar', () => <MobileSidebar open onClose={() => {}} />],
])('photo matching link in the %s', (_, nav) => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
    window.localStorage.clear()
  })

  const hrefs = () => screen.getAllByRole('link').map((link) => link.getAttribute('href'))

  it('is shown when the photo search is on', async () => {
    mockApi()
    renderWithClient(nav())
    await waitFor(() => expect(hrefs()).toContain('/dashboard/photo-matching'))
  })

  it('is hidden when it is off', async () => {
    mockApi({ '/api/v1/health/features': { photo_search: false } })
    renderWithClient(nav())
    await waitFor(() => expect(global.fetch).toHaveBeenCalled())
    await waitFor(() => expect(hrefs()).toContain('/dashboard/outfits'))
    expect(hrefs()).not.toContain('/dashboard/photo-matching')
  })
})
