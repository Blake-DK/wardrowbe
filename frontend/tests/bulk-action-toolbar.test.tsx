import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { BulkActionToolbar, type BulkSelection } from '@/components/bulk-action-toolbar'

function renderToolbar(selection: BulkSelection, totalItems: number, pageItems: number) {
  render(
    <BulkActionToolbar
      selection={selection}
      totalItems={totalItems}
      pageItems={pageItems}
      onSelectAll={vi.fn()}
      onSelectAllMatching={vi.fn()}
      onClear={vi.fn()}
      onDelete={vi.fn()}
      variant="outfits"
    />,
  )
}

const ids = (n: number) => new Set(Array.from({ length: n }, (_, i) => `o${i}`))
const none = new Set<string>()

describe('BulkActionToolbar select-all label', () => {
  it.each([
    ['every loaded row of a longer list', { mode: 'some', selectedIds: ids(20), excludedIds: none }, 50, 20, 'selectAll', true],
    ['every row when everything is loaded', { mode: 'some', selectedIds: ids(20), excludedIds: none }, 20, 20, 'bulkActions.all', false],
    ['all matching', { mode: 'all', selectedIds: none, excludedIds: none }, 50, 20, 'bulkActions.all', false],
    ['all matching but one', { mode: 'all', selectedIds: none, excludedIds: ids(1) }, 50, 20, 'selectAll', false],
  ] as const)('with %s selected', (_, selection, total, page, label, offersMatching) => {
    renderToolbar(selection as BulkSelection, total, page)

    expect(screen.getByText(label)).toBeInTheDocument()
    expect(screen.queryByText('bulkActions.selectAllMatching') !== null).toBe(offersMatching)
  })
})

describe('BulkActionToolbar position', () => {
  // The mobile nav bar shows below the lg breakpoint (iPad portrait included), so the
  // toolbar may only drop to the bottom edge where that bar is gone.
  it('sits above the mobile nav bar until the desktop breakpoint', () => {
    renderToolbar({ mode: 'some', selectedIds: ids(1), excludedIds: none } as BulkSelection, 5, 5)
    const bar = screen.getByText('selectAll').closest('div.fixed')
    expect(bar?.className).toContain('bottom-20')
    expect(bar?.className).toContain('lg:bottom-6')
    expect(bar?.className).not.toMatch(/\b(sm|md):bottom-/)
  })
})

describe('BulkActionToolbar move', () => {
  const selected = { mode: 'some', selectedIds: ids(2), excludedIds: none } as BulkSelection

  function renderWith(moveTargets: { id: string; display_name: string }[], onMove = vi.fn()) {
    render(
      <BulkActionToolbar
        selection={selected}
        totalItems={5}
        pageItems={5}
        onSelectAll={vi.fn()}
        onSelectAllMatching={vi.fn()}
        onClear={vi.fn()}
        onDelete={vi.fn()}
        moveTargets={moveTargets}
        onMove={onMove}
      />,
    )
    return onMove
  }

  it('offers no move without anyone in the family', () => {
    renderWith([])
    expect(screen.queryByLabelText('bulkActions.moveTo')).toBeNull()
  })

  it('moves the selection to the member picked in the confirm dialog', async () => {
    const owly = { id: 'u2', display_name: 'owly' }
    const onMove = renderWith([owly])

    fireEvent.click(screen.getByLabelText('bulkActions.moveTo'))
    fireEvent.click(await screen.findByText('bulkActions.moveToMember'))

    expect(onMove).toHaveBeenCalledWith(owly)
  })
})
