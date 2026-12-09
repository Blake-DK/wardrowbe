import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ItemPicker } from '@/components/shared/item-picker'

const useItems = vi.hoisted(() =>
  vi.fn(() => ({ data: { items: [], total: 0, has_more: false }, isLoading: false, isFetching: false })),
)
vi.mock('@/lib/hooks/use-items', () => ({
  useItems,
  useItemTypes: () => ({ data: [{ type: 'shirt', count: 3 }] }),
  useColorDistribution: () => ({ data: [{ color: 'navy', count: 2 }] }),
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
})
