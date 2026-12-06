import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ReceiptScan } from '@/components/receipt-scan'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const family = {
  data: null as null | { members: Array<{ id: string; display_name: string }> },
}
vi.mock('@/lib/hooks/use-family', () => ({ useFamily: () => family }))
vi.mock('@/lib/hooks/use-user', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/hooks/use-user')>()),
  useUserProfile: () => ({ data: { id: 'me' } }),
}))

function item(id: string, name: string, user_id = 'me') {
  return {
    id,
    user_id,
    name,
    type: 'shirt',
    primary_color: 'white',
    image_url: null,
    medium_url: null,
    thumbnail_url: null,
  }
}

const LINE = {
  description: 'Basic poplin shirt',
  brand: null,
  article_number: '5914/350/250',
  colour: 'White',
  size: 'M',
  price: '79.00',
  item_type: 'shirt',
  primary_color: 'white',
}

const READ = {
  shop: 'Lefties',
  purchase_date: '2026-11-28',
  currency: 'AED',
  lines: [
    { ...LINE, matches: [item('a', 'White shirt'), item('b', 'Blue shirt')], suggested_item_id: 'a' },
    {
      ...LINE,
      description: 'Wide trousers',
      article_number: '1920/537/828',
      matches: [item('b', 'Blue shirt'), item('c', 'Grey trousers', 'other')],
      suggested_item_id: null,
    },
  ],
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

function renderScan(onDone = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ReceiptScan onDone={onDone} />
    </QueryClientProvider>
  )
  return onDone
}

function applied(): {
  data: { lines: Array<{ item_id: string | null; user_id: string | null; description: string }> }
  receipt: FormDataEntryValue | null
} {
  const call = vi
    .mocked(global.fetch)
    .mock.calls.find(([url]) => String(url).endsWith('/photo-matching/receipt/apply'))
  if (!call) throw new Error('no apply')
  const form = call[1]?.body as FormData
  return { data: JSON.parse(String(form.get('data'))), receipt: form.get('receipt') }
}

describe('Scan a receipt', () => {
  let finishRead: (response: Response) => void

  beforeEach(() => {
    family.data = null
    vi.mocked(global.fetch).mockReset()
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/photo-matching/receipt/read')) {
        return new Promise<Response>((resolve) => {
          finishRead = resolve
        })
      }
      if (url.endsWith('/photo-matching/receipt/apply')) {
        return json({ results: [{ item_id: 'b', state: 'searching' }] })
      }
      return json({}, 404)
    })
  })

  async function scan() {
    const input = screen.getByLabelText('takeButton') as HTMLInputElement
    expect(input.hasAttribute('capture')).toBe(false)
    fireEvent.change(input, {
      target: { files: [new File(['x'], 'receipt.jpg', { type: 'image/jpeg' })] },
    })
    await waitFor(() => expect(screen.getByText('reading')).toBeInTheDocument())
    await act(async () => finishRead(json(READ)))
  }

  it('starts each line on its suggested item or as a new item, one item per line', async () => {
    const onDone = renderScan()
    await scan()

    const [white, blueOnFirst] = screen.getAllByRole('button', { name: /shirt/ })
    expect(white).toHaveAttribute('aria-pressed', 'true')
    expect(blueOnFirst).toHaveAttribute('aria-pressed', 'false')
    const [, newOnSecond] = screen.getAllByRole('button', { name: 'newItem' })
    expect(newOnSecond).toHaveAttribute('aria-pressed', 'true')
    // Only this person's items are offered.
    expect(screen.queryByRole('button', { name: 'Grey trousers' })).not.toBeInTheDocument()

    // Choosing the blue shirt for the trousers line, then for the first line, moves it there.
    const blueOnSecond = screen.getAllByRole('button', { name: 'Blue shirt' })[1]
    fireEvent.click(blueOnSecond)
    expect(blueOnSecond).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(blueOnFirst)
    expect(blueOnFirst).toHaveAttribute('aria-pressed', 'true')
    expect(newOnSecond).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'apply' }))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    const { data, receipt } = applied()
    expect(data.lines).toEqual([
      expect.objectContaining({ item_id: 'b', article_number: '5914/350/250' }),
      expect.objectContaining({ item_id: null, description: 'Wide trousers' }),
    ])
    expect(receipt).toBeInstanceOf(File)
  })

  it('sends nothing when every line is left out', async () => {
    renderScan()
    await scan()

    for (const skip of screen.getAllByRole('button', { name: 'skip' })) fireEvent.click(skip)

    expect(screen.getByRole('button', { name: 'apply' })).toBeDisabled()
  })

  it("puts a line in another family member's wardrobe, on one of their items", async () => {
    family.data = {
      members: [
        { id: 'me', display_name: 'Bramble' },
        { id: 'other', display_name: 'owly' },
      ],
    }
    const onDone = renderScan()
    await scan()

    fireEvent.click(screen.getAllByRole('button', { name: 'owly' })[1])
    fireEvent.click(screen.getByRole('button', { name: 'Grey trousers' }))
    fireEvent.click(screen.getByRole('button', { name: 'apply' }))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(applied().data.lines[1]).toEqual(
      expect.objectContaining({ item_id: 'c', user_id: 'other' })
    )
  })

  it('says so when the receipt cannot be read', async () => {
    renderScan()
    const input = screen.getByLabelText('takeButton') as HTMLInputElement
    fireEvent.change(input, {
      target: { files: [new File(['x'], 'receipt.jpg', { type: 'image/jpeg' })] },
    })
    await waitFor(() => expect(screen.getByText('reading')).toBeInTheDocument())
    await act(async () =>
      finishRead(json({ error_code: 'RECEIPT_NOT_READ', detail: 'no' }, 422))
    )

    expect(await screen.findByLabelText('takeButton')).toBeInTheDocument()
  })
})
