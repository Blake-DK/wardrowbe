import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AnswerReasonHost } from '@/components/answer-reason'
import { VoteButtons } from '@/components/outfit-voting'
import { api } from '@/lib/api'
import type { Outfit } from '@/lib/hooks/use-outfits'

vi.mock('@/lib/api', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  setAccessToken: vi.fn(),
}))

const OUTFIT = {
  id: 'o1',
  status: 'pending',
  occasion: 'casual',
  items: [
    { id: 'i1', type: 'shirt', name: 'Striped shirt' },
    { id: 'i2', type: 'jeans', name: 'Blue jeans' },
  ],
  feedback: null,
} as unknown as Outfit

function renderVoting() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(
    <>
      <VoteButtons outfit={OUTFIT} />
      <AnswerReasonHost />
    </>,
    { wrapper }
  )
}

afterEach(() => {
  vi.mocked(api.post).mockReset()
})

describe('answer reason', () => {
  it('answers in one tap with no body, then asks why', async () => {
    vi.mocked(api.post).mockResolvedValue({})
    renderVoting()

    fireEvent.click(screen.getByRole('button', { name: 'accept' }))

    await waitFor(() => expect(screen.getByRole('dialog')).toBeInTheDocument())
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/outfits/o1/accept')
    expect(screen.getByText('acceptTitle')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'codes.go_well_together' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'codes.not_my_style' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'save' })).toBeDisabled()

    // Each test closes the prompt it opened: it lives outside the rendered tree.
    fireEvent.click(screen.getByRole('button', { name: 'skip' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('skipping sends nothing more', async () => {
    vi.mocked(api.post).mockResolvedValue({})
    renderVoting()
    fireEvent.click(screen.getByRole('button', { name: 'dismiss' }))
    await waitFor(() => expect(screen.getByText('dismissTitle')).toBeInTheDocument())

    fireEvent.click(screen.getByRole('button', { name: 'skip' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('sends the dismiss reason with the item and the note', async () => {
    vi.mocked(api.post).mockResolvedValue({})
    renderVoting()
    fireEvent.click(screen.getByRole('button', { name: 'dismiss' }))
    await waitFor(() => expect(screen.getByText('dismissTitle')).toBeInTheDocument())

    fireEvent.click(screen.getByRole('button', { name: 'codes.dont_like_item' }))
    fireEvent.click(screen.getByRole('button', { name: 'Striped shirt' }))
    fireEvent.change(screen.getByLabelText('noteLabel'), { target: { value: '  Too tight  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'save' }))

    await waitFor(() =>
      expect(api.post).toHaveBeenLastCalledWith('/outfits/o1/reject', {
        reason_code: 'dont_like_item',
        reason_note: 'Too tight',
        reason_item_id: 'i1',
      })
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('leaves the item out when the reason is not about one item', async () => {
    vi.mocked(api.post).mockResolvedValue({})
    renderVoting()
    fireEvent.click(screen.getByRole('button', { name: 'dismiss' }))
    await waitFor(() => expect(screen.getByText('dismissTitle')).toBeInTheDocument())

    fireEvent.click(screen.getByRole('button', { name: 'codes.dont_like_item' }))
    fireEvent.click(screen.getByRole('button', { name: 'Blue jeans' }))
    fireEvent.click(screen.getByRole('button', { name: 'codes.wrong_weather' }))
    expect(screen.queryByRole('button', { name: 'Blue jeans' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'save' }))

    await waitFor(() =>
      expect(api.post).toHaveBeenLastCalledWith('/outfits/o1/reject', {
        reason_code: 'wrong_weather',
      })
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
