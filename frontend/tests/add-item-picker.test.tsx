import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AddItemDialog } from '@/components/add-item-dialog'
import { queryKeys } from '@/lib/hooks/query-keys'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: { get: vi.fn(async () => []), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  setAccessToken: vi.fn(),
}))

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.features, {
    background_removal: false,
    max_upload_size_mb: 20,
    ai_ui_enabled: true,
  })
  render(
    <QueryClientProvider client={client}>
      <AddItemDialog open onOpenChange={() => {}} />
    </QueryClientProvider>
  )
}

function fileInput(): HTMLInputElement {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')
  if (!input) throw new Error('no file input')
  return input
}

// Safari on iPad and iPhone can ignore a programmatic click on a hidden file input, so the
// input itself must cover the drop zone and take the tap.
describe('add item photo picker', () => {
  it('single upload: the file input covers its drop zone', () => {
    renderDialog()
    const input = fileInput()
    expect(input.style.position).toBe('absolute')
    expect(input.style.opacity).toBe('0')
    expect(input.style.width).toBe('100%')
    expect(input.style.height).toBe('100%')
    expect(input.parentElement?.className).toContain('relative')
  })

  it('bulk upload: the file input covers its drop zone and takes several photos', () => {
    renderDialog()
    // Radix tabs switch on mouse down.
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'bulkUpload' }), { button: 0 })
    const input = fileInput()
    expect(input.multiple).toBe(true)
    expect(input.style.position).toBe('absolute')
    expect(input.style.opacity).toBe('0')
    expect(input.parentElement?.className).toContain('relative')
  })

  it('tapping the drop zone outside the input does not trigger a scripted click', () => {
    renderDialog()
    const input = fileInput()
    const scripted = vi.spyOn(input, 'click')
    fireEvent.click(input.parentElement as HTMLElement)
    expect(scripted).not.toHaveBeenCalled()
  })
})
