import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ItemPicker } from '@/components/shared/item-picker'

// One result object for every render: the picker stores the page's items in an effect, so a
// fresh array on each call would re-render forever.
const useItems = vi.hoisted(() => {
  const result = { data: { items: [], total: 0, has_more: false }, isLoading: false, isFetching: false }
  return vi.fn(() => result)
})
const types = vi.hoisted(() => ({ data: [{ type: 'shirt', count: 3 }] }))
const colors = vi.hoisted(() => ({ data: [{ color: 'navy', count: 2 }] }))
vi.mock('@/lib/hooks/use-items', () => ({
  useItems,
  useItemTypes: () => types,
  useColorDistribution: () => colors,
}))

describe('item picker filters', () => {
  it('offers a type and a colour filter', () => {
    render(<ItemPicker selectedIds={new Set()} onToggle={() => {}} />)
    expect(screen.getByRole('combobox', { name: 'type' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'colour' })).toBeInTheDocument()
    expect(useItems).toHaveBeenLastCalledWith(
      expect.objectContaining({ type: undefined, colors: undefined }),
      1,
      expect.any(Number),
    )
  })

  it('leaves out the type filter when the caller fixes the type', () => {
    render(<ItemPicker selectedIds={new Set()} onToggle={() => {}} filterType="shoes" />)
    expect(screen.queryByRole('combobox', { name: 'type' })).not.toBeInTheDocument()
    expect(useItems).toHaveBeenLastCalledWith(expect.objectContaining({ type: 'shoes' }), 1, expect.any(Number))
  })

  it('shows a stand-in photo as not there yet', () => {
    const standIn = {
      data: {
        items: [{ id: 'a', type: 'shirt', name: 'Linen shirt', photo_missing: true, thumbnail_url: '/t.jpg' }],
        total: 1,
        has_more: false,
      },
      isLoading: false,
      isFetching: false,
    }
    useItems.mockReturnValue(standIn as never)
    render(<ItemPicker selectedIds={new Set()} onToggle={() => {}} />)
    expect(screen.getByText('noPhotoYet')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'Linen shirt' })).not.toBeInTheDocument()
  })
})
