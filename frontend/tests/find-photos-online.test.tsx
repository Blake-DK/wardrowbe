import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import { FindPhotosOnline } from '@/components/rematch-from-link'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

function renderButton() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <FindPhotosOnline itemId="i1" />
    </QueryClientProvider>
  )
}

describe('Find photos online', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(global.fetch).mockReset()
  })

  it('starts the search again with an empty form', async () => {
    vi.mocked(global.fetch).mockResolvedValue(new Response(JSON.stringify({ state: 'searching' })))
    renderButton()
    fireEvent.click(screen.getByRole('button', { name: 'find' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('finding'))
    const [url, init] = vi.mocked(global.fetch).mock.calls[0]
    expect(String(url)).toContain('/photo-matching/items/i1/search')
    expect(init?.method).toBe('POST')
    expect(Array.from((init?.body as FormData).keys())).toEqual([])
  })

  it("shows the server's reason when it can't start", async () => {
    vi.mocked(global.fetch).mockResolvedValue(
      new Response(JSON.stringify({ detail: 'A search for this item is running' }), { status: 409 })
    )
    renderButton()
    fireEvent.click(screen.getByRole('button', { name: 'find' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
  })
})
