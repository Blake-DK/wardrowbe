import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OutfitsPage from '@/app/dashboard/outfits/(tabs)/saved/page'
import { AddItemDialog } from '@/components/add-item-dialog'
import { ItemDetailDialog } from '@/components/item-detail-dialog'
import { DetailsPanel } from '@/components/studio/details-panel'
import { api } from '@/lib/api'
import { queryKeys } from '@/lib/hooks/query-keys'
import type { StudioItem } from '@/lib/studio/editor-state'
import type { Item } from '@/lib/types'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('@/components/outfits/outfit-card', () => ({ OutfitCard: () => null }))

const item = {
  id: 'i1',
  type: 'shirt',
  status: 'ready',
  tags: { colors: ['navy'] },
  images: [],
  image_url: 'https://example.test/i1.jpg',
  thumbnail_url: 'https://example.test/i1-thumb.jpg',
  wear_count: 0,
  wears_since_wash: 0,
  effective_wash_interval: 3,
} as unknown as Item

const studioItem = { id: 'i1', type: 'shirt' } as unknown as StudioItem

function renderWithAiUi(ui: ReactElement, aiUiEnabled: boolean) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.features, {
    background_removal: false,
    max_upload_size_mb: 20,
    ai_ui_enabled: aiUiEnabled,
  })
  client.setQueryData(['user-profile'], { timezone: 'UTC' })
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.mocked(api.get).mockImplementation(async (path: string) =>
    path.startsWith('/outfits')
      ? { outfits: [], total: 0, page: 1, page_size: 20, has_more: false }
      : []
  )
})

describe.each([true, false])('AI controls with ai_ui_enabled=%s', (aiUiEnabled) => {
  const expectShown = (element: HTMLElement | null) =>
    aiUiEnabled ? expect(element).toBeInTheDocument() : expect(element).not.toBeInTheDocument()

  it('item detail dialog suggest, pairings and re-analyze buttons follow the switch', () => {
    renderWithAiUi(<ItemDetailDialog item={item} open onOpenChange={() => {}} />, aiUiEnabled)

    expectShown(screen.queryByTitle('titles.suggestOutfit'))
    expectShown(screen.queryByTitle('titles.findMatchingOutfits'))
    expectShown(screen.queryByTitle('titles.reanalyzeWithAI'))
    expectShown(screen.queryByTitle('titles.reanalyzeAndReplace'))
    expect(screen.getByRole('button', { name: 'actions.logWear' })).toBeInTheDocument()
  })

  it('add item type field mentions AI detection only when the switch is on', () => {
    renderWithAiUi(<AddItemDialog open onOpenChange={() => {}} />, aiUiEnabled)

    expectShown(screen.queryByText('letAiDetect'))
    expectShown(screen.queryByText('typeLabel'))
    expect(screen.getAllByText('selectPlaceholder')).toHaveLength(aiUiEnabled ? 1 : 2)
  })

  it('outfit builder AI button follows the switch', () => {
    renderWithAiUi(
      <DetailsPanel
        items={[studioItem]}
        name=""
        occasion="casual"
        onNameChange={() => {}}
        onOccasionChange={() => {}}
        onAiMerge={() => {}}
      />,
      aiUiEnabled
    )

    expectShown(screen.queryByRole('button', { name: 'letAiFinish' }))
  })

  it('saved tab suggestion filters follow the switch', async () => {
    renderWithAiUi(<OutfitsPage />, aiUiEnabled)

    expect(await screen.findByRole('button', { name: 'filters.worn' })).toBeInTheDocument()
    expectShown(screen.queryByRole('button', { name: 'filters.pairings' }))
    expectShown(screen.queryByRole('button', { name: 'filters.unanswered' }))
    expectShown(screen.queryByRole('button', { name: 'filters.dismissed' }))
  })
})

describe('item detail dialog title', () => {
  it('shows a long name in full on its own line', () => {
    const named = { ...item, name: 'NKD Wide Leggings Tall' } as Item
    renderWithAiUi(<ItemDetailDialog item={named} open onOpenChange={() => {}} />, true)

    const title = screen.getByRole('heading', { name: 'NKD Wide Leggings Tall' })
    expect(title).not.toHaveClass('truncate')
    expect(title).toHaveClass('break-words')
  })
})

describe('item detail dialog tags', () => {
  it('shows a word once when a style and the formality share it', () => {
    const tagged = {
      ...item,
      ai_processed: true,
      tags: { colors: ['black'], style: ['athletic', 'casual'], formality: 'casual' },
    } as unknown as Item
    renderWithAiUi(<ItemDetailDialog item={tagged} open onOpenChange={() => {}} />, true)

    expect(screen.getAllByText('casual')).toHaveLength(1)
    expect(screen.getByText('athletic')).toBeInTheDocument()
  })
})

describe('item detail dialog size and article number', () => {
  it('shows the size and article number from the tags', () => {
    const scanned = {
      ...item,
      tags: { colors: ['black'], size: 'M', article_number: 'NKDWLT-BLK-M' },
    } as unknown as Item
    renderWithAiUi(<ItemDetailDialog item={scanned} open onOpenChange={() => {}} />, true)

    expect(screen.getByText('view.size · view.articleNumber')).toBeInTheDocument()
  })
})
