import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import { ItemDetailDialog } from '@/components/item-detail-dialog'
import { api } from '@/lib/api'
import type { Item } from '@/lib/types'

vi.unmock('next-intl')
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

function catalog(namespace: string) {
  return JSON.parse(readFileSync(resolve(__dirname, '..', 'messages', 'en', `${namespace}.json`), 'utf8'))
}

const item = {
  id: 'i1',
  name: 'Navy shirt',
  type: 'shirt',
  status: 'ready',
  processing_kind: null,
  tags: { colors: ['navy'], style: [], season: [] },
  images: [],
  image_url: 'https://example.test/i1.jpg?x=1',
  thumbnail_url: 'https://example.test/i1-thumb.jpg',
  wear_count: 0,
  wears_since_wash: 0,
  effective_wash_interval: 3,
} as unknown as Item

function renderDialog(onOpenChange = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const messages = Object.fromEntries(
    ['wardrobe', 'constants', 'common', 'errors'].map((ns) => [ns, catalog(ns)])
  )
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages} onError={() => {}}>
        <ItemDetailDialog item={item} open onOpenChange={onOpenChange} />
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return onOpenChange
}

describe('Move an item to a family member', () => {
  let members: Array<{ id: string; display_name: string }>

  beforeEach(() => {
    vi.mocked(api.post).mockReset()
    vi.mocked(api.get).mockReset()
    members = [
      { id: 'me', display_name: 'Bramble' },
      { id: 'other', display_name: 'owly' },
    ]
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/families/me') return { id: 'f', name: 'Home', members, pending_invites: [] }
      if (path === '/users/me') return { id: 'me' }
      return {}
    })
  })

  it("moves the item to the other person's wardrobe after asking", async () => {
    vi.mocked(api.post).mockResolvedValue({ ...item, user_id: 'other' })
    const onOpenChange = renderDialog()

    fireEvent.click(await screen.findByRole('button', { name: "Move to owly's wardrobe" }))
    expect(api.post).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Move' }))

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/items/i1/move', { user_id: 'other' })
    )
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(toast.success).toHaveBeenCalledWith("Moved to owly's wardrobe")
    // Never offered to move to yourself.
    expect(screen.queryByRole('button', { name: "Move to Bramble's wardrobe" })).toBeNull()
  })

  it('offers no move without a family', async () => {
    members = [{ id: 'me', display_name: 'Bramble' }]
    renderDialog()

    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/families/me'))
    expect(screen.queryByRole('button', { name: /^Move to/ })).toBeNull()
  })
})
