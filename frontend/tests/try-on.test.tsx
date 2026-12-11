import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { TryOnView, errorKey } from '@/components/try-on'
import { TryOnPhotoCard } from '@/components/settings/try-on-photo-card'

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

const ITEMS = [
  { id: 'jeans', type: 'jeans', name: 'Blue jeans', status: 'ready', thumbnail_url: '/j.jpg' },
  { id: 'tee', type: 't-shirt', name: 'White tee', status: 'ready', thumbnail_url: '/t.jpg' },
  { id: 'striped', type: 'shirt', name: 'Striped shirt', status: 'ready', thumbnail_url: '/s.jpg' },
]

const PHOTO = { image_url: '/api/v1/images/u/try-on/a.jpg', medium_url: null, updated_at: null }

function serve({ enabled, photo }: { enabled: boolean; photo: unknown }) {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.startsWith('/api/v1/health/features')) {
      return json({ background_removal: false, max_upload_size_mb: 10, try_on_enabled: enabled })
    }
    if (url.startsWith('/api/v1/users/me/try-on-photo')) return json(photo)
    if (url.startsWith('/api/v1/items?') || url === '/api/v1/items') {
      return json({ items: ITEMS, total: 3, page: 1, page_size: 50, has_more: false })
    }
    if (url.startsWith('/api/v1/items/')) return json([])
    if (url.includes('/defaults')) return json({ category: 'upper', arms: 'repaint' })
    if (url.startsWith('/api/v1/try-on-picks') && init?.method === 'POST') {
      return json({ id: 'p1', outfit_id: null, item_names: [], status: 'pending', garments: 0, done: 0 })
    }
    if (url.startsWith('/api/v1/try-on')) return json([])
    return json({})
  })
}

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function requested(fragment: string) {
  return vi.mocked(global.fetch).mock.calls.some(([input]) => String(input).includes(fragment))
}

describe('try-on', () => {
  beforeEach(() => {
    vi.mocked(global.fetch).mockReset()
  })

  it('is hidden and asks nothing of the server while it is off', async () => {
    serve({ enabled: false, photo: null })
    const { container } = wrap(<TryOnPhotoCard />)
    await waitFor(() => expect(requested('/health/features')).toBe(true))
    expect(container).toBeEmptyDOMElement()
    wrap(<TryOnView />)
    expect(await screen.findByText('unavailable')).toBeInTheDocument()
    expect(requested('/try-on')).toBe(false)
  })

  it('sends the person to Settings when there is no photo yet', async () => {
    serve({ enabled: true, photo: null })
    wrap(<TryOnView />)
    expect(await screen.findByText('noPhoto.title')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'noPhoto.action' })).toHaveAttribute(
      'href',
      '/dashboard/settings'
    )
  })

  it('shows the photo tips and the saved photo in Settings', async () => {
    serve({ enabled: true, photo: PHOTO })
    wrap(<TryOnPhotoCard />)
    expect(await screen.findByText('tips.fullBody')).toBeInTheDocument()
    expect(screen.getByText('tips.upright')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'remove' })).toBeInTheDocument()
    expect(screen.getByAltText('alt')).toBeInTheDocument()
  })

  it('offers the garment sources once a photo is saved', async () => {
    serve({ enabled: true, photo: PHOTO })
    wrap(<TryOnView />)
    expect(await screen.findByText('garment.fromWardrobe')).toBeInTheDocument()
    expect(screen.getByText('garment.upload')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'generate' })).toBeDisabled()
  })

  it('tries several picked items on together, each where its type says', async () => {
    serve({ enabled: true, photo: PHOTO })
    wrap(<TryOnView />)
    expect(await screen.findByText('garment.pickHint')).toBeInTheDocument()

    fireEvent.click(await screen.findByAltText('Blue jeans'))
    fireEvent.click(screen.getByAltText('White tee'))

    expect(await screen.findByText('garment.several')).toBeInTheDocument()
    // Where it goes and the arms come from each item's type, so the settings are hidden.
    expect(screen.getByText('category.label').closest('.hidden')).not.toBeNull()
    const generate = screen.getByRole('button', { name: 'generate' })
    await waitFor(() => expect(generate).toBeEnabled())
    fireEvent.click(generate)

    await waitFor(() => {
      const call = vi
        .mocked(global.fetch)
        .mock.calls.find(([input, init]) => String(input).includes('/try-on-picks') && init?.method === 'POST')
      expect(call).toBeDefined()
      expect(JSON.parse(String(call![1]!.body))).toEqual({ item_ids: ['jeans', 'tee'] })
    })
  })

  it('keeps one item per layer: a second top swaps out the first', async () => {
    serve({ enabled: true, photo: PHOTO })
    wrap(<TryOnView />)

    fireEvent.click(await screen.findByAltText('White tee'))
    fireEvent.click(screen.getByAltText('Striped shirt'))
    fireEvent.click(screen.getByAltText('Blue jeans'))

    const generate = screen.getByRole('button', { name: 'generate' })
    await waitFor(() => expect(generate).toBeEnabled())
    fireEvent.click(generate)

    await waitFor(() => {
      const call = vi
        .mocked(global.fetch)
        .mock.calls.find(
          ([input, init]) => String(input).includes('/try-on-picks') && init?.method === 'POST'
        )
      expect(call).toBeDefined()
      expect(JSON.parse(String(call![1]!.body))).toEqual({ item_ids: ['striped', 'jeans'] })
    })
  })

  it.each([
    ['TRY_ON_TIMED_OUT', 'timedOut'],
    ['TRY_ON_MISSING_PHOTO', 'missingPhoto'],
    ['TRY_ON_BUSY', 'busy'],
    ['TRY_ON_DISABLED', 'disabled'],
    ['TRY_ON_FAILED', 'failed'],
    [null, 'failed'],
  ])('names job error %s', (code, key) => {
    expect(errorKey(code)).toBe(key)
  })
})
