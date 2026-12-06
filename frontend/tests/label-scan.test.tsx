import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { LabelScan } from '@/components/label-scan'
import { AddItemDialog } from '@/components/add-item-dialog'
import { queryKeys } from '@/lib/hooks/query-keys'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const READ = {
  brand: 'Acme',
  product_name: 'Relaxed Oxford Shirt',
  article_number: '0912345001',
  colour: 'Ecru',
  size: 'M',
  material: '100% cotton',
  shop: null,
  item_type: 'shirt',
  primary_color: 'cream',
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status })
}

function renderScan(onDone = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <LabelScan onDone={onDone} />
    </QueryClientProvider>
  )
  return onDone
}

function take(label: string, name: string) {
  const input = screen.getByLabelText(label) as HTMLInputElement
  // No capture attribute, so the phone offers the camera and the photo library.
  expect(input.hasAttribute('capture')).toBe(false)
  fireEvent.change(input, { target: { files: [new File(['x'], name, { type: 'image/jpeg' })] } })
}

function postedForm(path: string): FormData {
  const call = vi
    .mocked(global.fetch)
    .mock.calls.find(([url, init]) => String(url).endsWith(path) && init?.method === 'POST')
  if (!call) throw new Error(`no POST to ${path}`)
  return call[1]?.body as FormData
}

describe('Scan the label', () => {
  let finishRead: (response: Response) => void

  beforeEach(() => {
    vi.mocked(global.fetch).mockReset()
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/photo-matching/label/read')) {
        return new Promise<Response>((resolve) => {
          finishRead = resolve
        })
      }
      if (url.endsWith('/photo-matching/label/items')) return json({ id: 'new-item' }, 201)
      return json({}, 404)
    })
  })

  it('can skip the item photo and send only the tag', async () => {
    const onDone = renderScan()

    take('labelScan.tagButton', 'tag.jpg')
    await waitFor(() =>
      expect(postedForm('/photo-matching/label/read').get('label')).toBeInstanceOf(File)
    )
    await act(async () => finishRead(json(READ)))
    fireEvent.click(screen.getByRole('button', { name: 'labelScan.skipItem' }))
    // The item photo can still be added from the review form.
    expect(screen.getByLabelText('labelScan.addItemPhoto')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'labelScan.save' }))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    const form = postedForm('/photo-matching/label/items')
    expect((form.get('label') as File).name).toBe('tag.jpg')
    expect(form.get('image')).toBeNull()
  })

  it('takes the tag then the item, fills the fields from the read and keeps edits', async () => {
    const onDone = renderScan()

    take('labelScan.tagButton', 'tag.jpg')
    // The tag is read while the owner photographs the item.
    await waitFor(() =>
      expect(postedForm('/photo-matching/label/read').get('label')).toBeInstanceOf(File)
    )
    expect(screen.getByText('labelScan.reading')).toBeInTheDocument()

    take('labelScan.itemButton', 'item.jpg')
    const brand = await screen.findByLabelText('labelScan.brand')
    fireEvent.change(brand, { target: { value: 'My brand' } })

    await act(async () => finishRead(json(READ)))

    await waitFor(() =>
      expect(screen.getByLabelText('labelScan.name')).toHaveValue('Relaxed Oxford Shirt')
    )
    expect(screen.getByLabelText('labelScan.articleNumber')).toHaveValue('0912345001')
    expect(screen.getByLabelText('labelScan.size')).toHaveValue('M')
    // Typed before the read came back: kept.
    expect(screen.getByLabelText('labelScan.brand')).toHaveValue('My brand')
    expect(screen.getByText('labelScan.readDone')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('labelScan.size'), { target: { value: 'L' } })
    fireEvent.click(screen.getByRole('button', { name: 'labelScan.save' }))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    const form = postedForm('/photo-matching/label/items')
    expect((form.get('label') as File).name).toBe('tag.jpg')
    expect((form.get('image') as File).name).toBe('item.jpg')
    expect(form.get('brand')).toBe('My brand')
    expect(form.get('name')).toBe('Relaxed Oxford Shirt')
    expect(form.get('product_name')).toBe('Relaxed Oxford Shirt')
    expect(form.get('article_number')).toBe('0912345001')
    expect(form.get('type')).toBe('shirt')
    expect(form.get('primary_color')).toBe('cream')
    expect(form.get('colour')).toBe('Ecru')
    expect(form.get('size')).toBe('L')
    expect(form.get('shop')).toBeNull()
  })

  it('shows what the tag gave before the item photo is taken', async () => {
    renderScan()

    take('labelScan.tagButton', 'tag.jpg')
    await waitFor(() => expect(postedForm('/photo-matching/label/read')).toBeTruthy())
    await act(async () => finishRead(json(READ)))

    expect(await screen.findByText('labelScan.readFound')).toBeInTheDocument()
    expect(screen.queryByText('labelScan.readDone')).toBeNull()
  })

  it('a tag with nothing on it counts as not read', async () => {
    renderScan()

    take('labelScan.tagButton', 'tag.jpg')
    await waitFor(() => expect(postedForm('/photo-matching/label/read')).toBeTruthy())
    await act(async () => finishRead(json({})))

    expect(await screen.findByText('labelScan.readFailed')).toBeInTheDocument()
  })

  it('an unreadable tag still lets the owner fill in the fields and save', async () => {
    const onDone = renderScan()

    take('labelScan.tagButton', 'tag.jpg')
    await waitFor(() => expect(postedForm('/photo-matching/label/read')).toBeTruthy())
    await act(async () => finishRead(json({ error_code: 'LABEL_NOT_READ' }, 422)))
    take('labelScan.itemButton', 'item.jpg')

    expect(await screen.findByText('labelScan.readFailed')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('labelScan.brand'), { target: { value: 'Acme' } })
    fireEvent.click(screen.getByRole('button', { name: 'labelScan.save' }))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(postedForm('/photo-matching/label/items').get('brand')).toBe('Acme')
  })
})

describe('Add item dialog', () => {
  function renderDialog(photoSearch: boolean) {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    })
    client.setQueryData(queryKeys.features, {
      background_removal: false,
      max_upload_size_mb: 20,
      ai_ui_enabled: true,
      photo_search: photoSearch,
    })
    render(
      <QueryClientProvider client={client}>
        <AddItemDialog open onOpenChange={() => {}} />
      </QueryClientProvider>
    )
  }

  it('offers Scan the label only when photo search is on', () => {
    renderDialog(true)
    expect(screen.getByRole('tab', { name: 'scanLabel' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'scanReceipt' })).toBeInTheDocument()
  })

  it('hides Scan the label when photo search is off', () => {
    renderDialog(false)
    expect(screen.queryByRole('tab', { name: 'scanLabel' })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'scanReceipt' })).toBeNull()
  })
})
