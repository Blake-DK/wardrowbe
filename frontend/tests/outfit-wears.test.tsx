import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OutfitDetailPage from '@/app/dashboard/outfits/[id]/page'
import { withWornSavedLooks, type Outfit } from '@/lib/hooks/use-outfits'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ id: 'look1' }),
}))

const look = vi.hoisted(() => ({
  id: 'look1',
  replaces_outfit_id: null,
  cloned_from_outfit_id: null,
  scheduled_for: null,
  source: 'manual',
  occasion: 'casual',
  name: 'Saved look',
  notes: null,
  items: [],
  feedback: null,
  status: 'pending',
  vibe: null,
}))

const wears = vi.hoisted(() => ({
  current: [] as Array<Record<string, unknown>>,
}))
const removeWear = vi.hoisted(() => vi.fn())

vi.mock('@/lib/hooks/use-outfits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/hooks/use-outfits')>()),
  useOutfit: () => ({ data: look, isLoading: false, isError: false }),
  useDeleteOutfit: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useAcceptOutfit: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useRejectOutfit: () => ({ mutateAsync: vi.fn(), isPending: false }),
}))
vi.mock('@/lib/hooks/use-try-on', () => ({ useTryOnAvailable: () => false }))
vi.mock('@/lib/hooks/use-studio', () => ({
  useWearToday: () => ({ mutateAsync: vi.fn(), isPending: false }),
  usePatchOutfit: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useOutfitWears: () => ({ data: { wears: wears.current } }),
  useRemoveOutfitWear: () => ({ mutate: removeWear, isPending: false }),
}))
vi.mock('@/lib/hooks/use-user', () => ({ useUserToday: () => () => '2026-10-05' }))
vi.mock('@/lib/hooks/use-preferences', () => ({ usePreferences: () => ({ data: undefined }) }))
vi.mock('@/components/shared/lineage-card', () => ({ LineageCard: () => null }))
vi.mock('@/components/outfit-try-on', () => ({ OutfitTryOnCard: () => null }))
vi.mock('@/components/shared/clone-to-lookbook-dialog', () => ({
  CloneToLookbookDialog: () => null,
}))

beforeEach(() => {
  vi.clearAllMocks()
  wears.current = []
})

describe('the wears of a saved look', () => {
  it('lists logged wears with Remove and older worn copies as links', () => {
    wears.current = [
      { id: 'w1', worn_on: '2026-10-04', copy_outfit_id: null, rating: null },
      { id: 'copy1', worn_on: '2026-09-20', copy_outfit_id: 'copy1', rating: 4 },
    ]
    render(<OutfitDetailPage />)

    fireEvent.click(screen.getByRole('button', { name: 'detail.removeWear' }))
    expect(removeWear).toHaveBeenCalledWith('w1', expect.anything())

    const links = screen.getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(links).toContain('/dashboard/outfits/copy1')
    expect(screen.getAllByRole('button', { name: 'detail.removeWear' })).toHaveLength(1)
  })

  it('says the look has not been worn when there are no wears', () => {
    render(<OutfitDetailPage />)
    expect(screen.getByText('detail.notWornYet')).toBeInTheDocument()
  })
})

describe('the calendar', () => {
  it('shows a saved look on each day it was worn', () => {
    const saved = { id: 'look1', scheduled_for: null } as unknown as Outfit
    const planned = { id: 'o2', scheduled_for: '2026-10-03' } as unknown as Outfit
    const data = withWornSavedLooks({
      outfits: [planned],
      total: 1,
      page: 1,
      page_size: 100,
      has_more: false,
      worn_saved_looks: [
        { worn_on: '2026-10-04', outfit: saved },
        { worn_on: '2026-10-11', outfit: saved },
      ],
    })

    expect(data.outfits.map((o) => [o.id, o.scheduled_for])).toEqual([
      ['o2', '2026-10-03'],
      ['look1', '2026-10-04'],
      ['look1', '2026-10-11'],
    ])
  })
})
