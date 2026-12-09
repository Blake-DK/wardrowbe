import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { TryOnView, errorKey } from '@/components/try-on'
import { TryOnPhotoCard } from '@/components/settings/try-on-photo-card'

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

const PHOTO = { image_url: '/api/v1/images/u/try-on/a.jpg', medium_url: null, updated_at: null }

function serve({ enabled, photo }: { enabled: boolean; photo: unknown }) {
  vi.mocked(global.fetch).mockImplementation(async (input) => {
    const url = String(input)
    if (url.startsWith('/api/v1/health/features')) {
      return json({ background_removal: false, max_upload_size_mb: 10, try_on_enabled: enabled })
    }
    if (url.startsWith('/api/v1/users/me/try-on-photo')) return json(photo)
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
