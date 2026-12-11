import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import React from 'react'
import { OutfitTryOnCard } from '@/components/outfit-try-on'
import type { OutfitItem } from '@/lib/types'

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

const ITEMS = [
  { id: 'top-1', type: 'shirt', name: 'Plain shirt' },
  { id: 'coat-1', type: 'coat', name: 'Grey coat' },
] as unknown as OutfitItem[]

function row(overrides: Record<string, unknown>) {
  return {
    id: 'run-1',
    outfit_id: 'outfit-1',
    status: 'processing',
    garments: 4,
    done: 2,
    current_item_id: null,
    failed_item_id: null,
    error_code: null,
    result_url: null,
    result_medium_url: null,
    duration_seconds: null,
    created_at: '2026-12-11T08:00:00Z',
    completed_at: null,
    ...overrides,
  }
}

function serve({ lifeStage = 'adult', latest = null as unknown }) {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input)
    if (url.startsWith('/api/v1/health/features')) {
      return json({ background_removal: false, max_upload_size_mb: 10, try_on_enabled: true })
    }
    if (url.startsWith('/api/v1/users/me')) return json({ id: 'u1', life_stage: lifeStage })
    if (url.startsWith('/api/v1/try-on/outfits/outfit-1')) {
      if (init?.method === 'POST') return json(row({ status: 'pending', done: 0 }), 202)
      if (init?.method === 'DELETE') return new Response(null, { status: 204 })
      return json(latest)
    }
    return json({})
  })
}

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function requested(fragment: string, method = 'GET') {
  return vi
    .mocked(global.fetch)
    .mock.calls.some(
      ([input, init]) => String(input).includes(fragment) && (init?.method ?? 'GET') === method
    )
}

describe('outfit try-on card', () => {
  beforeEach(() => {
    vi.mocked(global.fetch).mockReset()
  })

  it('is hidden for a child and asks nothing of the outfit try-on', async () => {
    serve({ lifeStage: 'child' })
    const { container } = wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)
    await waitFor(() => expect(requested('/users/me')).toBe(true))
    expect(container).toBeEmptyDOMElement()
    expect(requested('/try-on/outfits')).toBe(false)
  })

  it('says shoes and accessories are left out and starts a run', async () => {
    serve({})
    wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)
    expect(await screen.findByText('outfit.leftOut')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'outfit.start' }))
    await waitFor(() => expect(requested('/try-on/outfits/outfit-1', 'POST')).toBe(true))
    expect(await screen.findByRole('status')).toHaveTextContent('outfit.progress')
  })

  it('shows progress and no button while a run is going', async () => {
    serve({ latest: row({}) })
    wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)
    expect(await screen.findByRole('status')).toHaveTextContent('outfit.progress')
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('names the failed garment, keeps the last good picture and offers to try again', async () => {
    serve({
      latest: row({
        status: 'failed',
        failed_item_id: 'coat-1',
        error_code: 'TRY_ON_FAILED',
        result_url: '/api/v1/images/u/try-on/last.jpg',
      }),
    })
    wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)
    expect(await screen.findByText(/outfit\.failedOn/)).toHaveTextContent('outfit.lastGood')
    expect(screen.getByRole('img', { name: 'outfit.alt' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'outfit.again' })).toBeInTheDocument()
  })

  it('deletes the try-on picture and offers to try it on again', async () => {
    serve({ latest: row({ status: 'completed', result_url: '/api/v1/images/u/try-on/done.jpg' }) })
    wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)

    fireEvent.click(await screen.findByRole('button', { name: 'history.delete' }))

    await waitFor(() => expect(requested('/try-on/outfits/outfit-1', 'DELETE')).toBe(true))
    expect(await screen.findByRole('button', { name: 'outfit.start' })).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'outfit.alt' })).not.toBeInTheDocument()
  })

  it('zooms in on the picture where it is tapped, and out on a second tap', async () => {
    serve({ latest: row({ status: 'completed', result_url: '/api/v1/images/u/try-on/done.jpg' }) })
    wrap(<OutfitTryOnCard outfitId="outfit-1" items={ITEMS} />)
    const zoomIn = await screen.findByRole('button', { name: 'in' })
    zoomIn.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: 300, height: 400, right: 300, bottom: 400 }) as DOMRect

    fireEvent.click(zoomIn, { clientX: 150, clientY: 100 })

    const picture = screen.getByRole('img', { name: 'outfit.alt' })
    expect(picture.style.transform).toBe('scale(3)')
    expect(picture.style.transformOrigin).toBe('50% 25%')
    fireEvent.click(screen.getByRole('button', { name: 'out' }))
    expect(picture.style.transform).toBe('')
  })
})
