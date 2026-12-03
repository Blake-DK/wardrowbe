import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { PhotoSuggestionCard } from '@/components/photo-suggestion-card'

const openLightbox = vi.fn()
vi.mock('@/lib/lightbox-context', () => ({
  useOptionalLightbox: () => ({ open: openLightbox, visible: false }),
}))

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

function response(data: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as Response
}

function photo(id: string, view: string) {
  return {
    id,
    view,
    confidence: 0.9,
    source_url: 'https://www.shop.example.com/acme-logo-tee',
    image_url: `/api/v1/images/u/${id}.jpg?expires=1&sig=a`,
    medium_url: `/api/v1/images/u/${id}_medium.jpg?expires=1&sig=b`,
    thumbnail_url: `/api/v1/images/u/${id}_thumb.jpg?expires=1&sig=c`,
  }
}

const suggestion = {
  id: '22222222-2222-4222-8222-222222222222',
  item_id: 'item-1',
  source_url: 'https://www.shop.example.com/acme-logo-tee',
  product_name: 'Acme Logo Tee',
  quality_issues: ['blurry'],
  created_at: '2026-12-03T10:00:00Z',
  images: [photo('front-1', 'front')],
}

function renderCard(enabled = true) {
  return render(
    <PhotoSuggestionCard itemId="item-1" currentImageUrl="/api/v1/images/u/mine.jpg" enabled={enabled} />,
    { wrapper: wrapper() }
  )
}

describe('PhotoSuggestionCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
  })

  it('shows both photos and a safe link to the source page', async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(response(suggestion))

    renderCard()

    expect(await screen.findByTestId('photo-suggestion-card')).toBeInTheDocument()
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/items/item-1/photo-suggestion',
      expect.anything()
    )
    expect(screen.getByText('title')).toBeInTheDocument()
    expect(screen.getByText('Acme Logo Tee')).toBeInTheDocument()
    expect(screen.getByAltText('yours')).toBeInTheDocument()
    expect(screen.getByAltText('foundAlt')).toHaveAttribute(
      'src',
      expect.stringContaining('front-1_medium.jpg')
    )
    const link = screen.getByRole('link')
    expect(link).toHaveAttribute('href', suggestion.source_url)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('shows every found photo after the owner\'s, in the server\'s order, with its view', async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(
      response({
        ...suggestion,
        images: [photo('f', 'front'), photo('b', 'back'), photo('w', 'worn_back'), photo('d', 'detail')],
      })
    )

    renderCard()

    const strip = await screen.findByTestId('photo-suggestion-strip')
    const labels = Array.from(strip.querySelectorAll('li p')).map((p) => p.textContent)
    expect(labels).toEqual(['yours', 'views.front', 'views.back', 'views.worn_back', 'views.detail'])
    const sources = Array.from(strip.querySelectorAll('img')).map((img) => decodeURIComponent(img.getAttribute('src') ?? ''))
    expect(sources[0]).toContain('mine.jpg')
    expect(sources.slice(1).map((src) => src?.match(/u\/(\w)_medium/)?.[1])).toEqual([
      'f', 'b', 'w', 'd',
    ])
  })

  it('opens any photo full size, the owner\'s first', async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(
      response({ ...suggestion, images: [photo('f', 'front'), photo('b', 'back')] })
    )

    renderCard()

    const strip = await screen.findByTestId('photo-suggestion-strip')
    fireEvent.click(strip.querySelectorAll('button')[2])

    expect(openLightbox).toHaveBeenCalledTimes(1)
    const [slides, index] = openLightbox.mock.calls[0]
    expect(index).toBe(2)
    expect(slides.map((s: { itemName: string }) => s.itemName)).toEqual(['yours', 'views.front', 'views.back'])
    expect(slides[0].uri).toBe('/api/v1/images/u/mine.jpg')
    expect(slides[2].uri).toContain('/u/b.jpg')
  })

  it('renders nothing when the suggestion has no photo it may show', async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(
      response({ ...suggestion, images: [{ ...photo('x', 'front'), image_url: null, medium_url: null }] })
    )

    const { container } = renderCard()

    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1))
    expect(container).toBeEmptyDOMElement()
  })

  it('renders nothing and asks nothing when the search is off', () => {
    const { container } = renderCard(false)

    expect(container).toBeEmptyDOMElement()
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it('renders nothing when no suggestion is pending', async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(response(null))

    const { container } = renderCard()

    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1))
    expect(container).toBeEmptyDOMElement()
  })

  it.each([
    ['accept', '/api/v1/items/item-1/photo-suggestion/accept', { id: 'item-1' }, 200],
    ['decline', '/api/v1/items/item-1/photo-suggestion/decline', undefined, 204],
  ])('%s posts the choice and hides the card', async (button, url, body, status) => {
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(response(suggestion))
      .mockResolvedValueOnce(response(body, status))
      .mockResolvedValue(response(null))

    renderCard()

    fireEvent.click(await screen.findByText(button))

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(url, expect.objectContaining({ method: 'POST' }))
    })
    await waitFor(() => expect(screen.queryByTestId('photo-suggestion-card')).toBeNull())
  })
})
