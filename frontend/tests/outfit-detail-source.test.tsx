import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OutfitDetailPage from '@/app/dashboard/outfits/[id]/page'

vi.unmock('next-intl')

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  useParams: () => ({ id: 'o1' }),
}))

const outfit = vi.hoisted(() => ({
  replaces_outfit_id: null as string | null,
  id: 'o1',
  scheduled_for: '2026-10-05',
  source: 'on_demand',
  occasion: 'casual',
  name: 'Look' as string | null,
  notes: 'Windsor knot' as string | null,
  items: [] as Array<Record<string, unknown>>,
  feedback: null,
  status: 'pending',
  vibe: 'relaxed brunch' as string | null,
}))

const outfitQuery = vi.hoisted(() => ({
  current: { data: undefined as unknown, isLoading: false, isError: false },
}))

vi.mock('@/lib/hooks/use-outfits', () => ({
  useOutfit: () => outfitQuery.current,
  useOutfits: () => ({ data: undefined }),
  useDeleteOutfit: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useAcceptOutfit: () => ({ mutateAsync: acceptOutfit, isPending: false }),
  useRejectOutfit: () => ({ mutateAsync: rejectOutfit, isPending: false }),
}))
const acceptOutfit = vi.hoisted(() => vi.fn())
const rejectOutfit = vi.hoisted(() => vi.fn())
const push = vi.hoisted(() => vi.fn())
vi.mock('@/lib/hooks/use-try-on', () => ({ useTryOnAvailable: () => true }))
const patchOutfit = vi.hoisted(() => vi.fn())
vi.mock('@/lib/hooks/use-studio', () => ({
  useWearToday: () => ({ mutateAsync: vi.fn(), isPending: false }),
  usePatchOutfit: () => ({ mutateAsync: patchOutfit, isPending: false }),
  useOutfitWears: () => ({ data: undefined }),
  useRemoveOutfitWear: () => ({ mutate: vi.fn(), isPending: false }),
}))
vi.mock('@/lib/hooks/use-user', () => ({ useUserToday: () => () => '2026-10-05' }))
vi.mock('@/lib/hooks/use-preferences', () => ({ usePreferences: () => ({ data: undefined }) }))
vi.mock('@/components/shared/lineage-card', () => ({ LineageCard: () => null }))
vi.mock('@/components/outfit-try-on', () => ({ OutfitTryOnCard: () => null }))
vi.mock('@/components/shared/clone-to-lookbook-dialog', () => ({
  CloneToLookbookDialog: () => null,
}))

function messages(locale: string, namespace: string) {
  return JSON.parse(
    readFileSync(resolve(__dirname, '..', 'messages', locale, `${namespace}.json`), 'utf8'),
  )
}

beforeEach(() => {
  outfitQuery.current = { data: outfit, isLoading: false, isError: false }
})

describe('outfit detail source label', () => {
  it('shows the translated source on the German locale', () => {
    const de = {
      outfits: messages('de', 'outfits'),
      common: messages('de', 'common'),
      history: messages('de', 'history'),
      constants: messages('de', 'constants'),
      wardrobe: messages('de', 'wardrobe'),
    }
    render(
      <NextIntlClientProvider locale="de" messages={de} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    expect(screen.getByText(de.constants.outfitSources.onDemand)).toBeInTheDocument()
    expect(screen.queryByText('on demand')).not.toBeInTheDocument()
  })

  it('shows the translated wore-instead title for an unnamed replacement', () => {
    outfit.name = null
    outfit.replaces_outfit_id = 'o0'
    const de = {
      outfits: messages('de', 'outfits'),
      common: messages('de', 'common'),
      history: messages('de', 'history'),
      constants: messages('de', 'constants'),
      wardrobe: messages('de', 'wardrobe'),
    }
    render(
      <NextIntlClientProvider locale="de" messages={de} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    expect(screen.getByRole('heading', { name: `${de.constants.occasions.casual} (stattdessen getragen)` })).toBeInTheDocument()
    outfit.name = 'Look'
    outfit.replaces_outfit_id = null
  })

  it('links an outfit item to the wardrobe item dialog', () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
    }
    outfit.items = [
      {
        id: 'i1',
        type: 'shirt',
        subtype: null,
        name: 'Shirt',
        primary_color: null,
        colors: [],
        image_path: null,
        thumbnail_path: null,
        image_url: null,
        thumbnail_url: null,
        layer_type: null,
        position: 1,
      },
    ]
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    const link = screen
      .getAllByRole('link')
      .find((element) => element.getAttribute('href')?.startsWith('/dashboard/wardrobe'))
    expect(link).toHaveAttribute('href', '/dashboard/wardrobe?item=i1')
    outfit.items = []
  })

  it('shows the outfit notes and saves an edit (#318)', async () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
    }
    patchOutfit.mockResolvedValueOnce({ ...outfit, notes: 'Half-Windsor' })
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    const notes = screen.getByLabelText(en.outfits.detail.notes)
    expect(notes).toHaveValue('Windsor knot')
    expect(screen.queryByRole('button', { name: en.common.save })).not.toBeInTheDocument()

    fireEvent.change(notes, { target: { value: 'Half-Windsor' } })
    fireEvent.click(screen.getByRole('button', { name: en.common.save }))

    await waitFor(() =>
      expect(patchOutfit).toHaveBeenCalledWith({ id: 'o1', payload: { notes: 'Half-Windsor' } }),
    )
  })

  it('shows the status and vibe, and answers a suggestion with the shared buttons', async () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
    }
    acceptOutfit.mockResolvedValueOnce({})
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    expect(screen.getAllByText(en.history.status.pending).length).toBeGreaterThan(0)
    expect(screen.getByText('Vibe: “relaxed brunch”')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: en.history.card.dismiss })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: en.history.card.accept }))
    await waitFor(() => expect(acceptOutfit).toHaveBeenCalledWith('o1'))
  })

  it('offers try-on for each garment', () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
    }
    const item = (id: string) => ({
      id, type: 'shirt', subtype: null, name: id, primary_color: null, colors: [],
      image_path: null, thumbnail_path: null, image_url: null, thumbnail_url: null,
      layer_type: null, position: 1,
    })
    outfit.items = [item('i1'), item('i2')]
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    const buttons = screen.getAllByRole('button', { name: en.wardrobe.itemDetail.actions.tryOn })
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[1])
    expect(push).toHaveBeenCalledWith('/dashboard/try-on?item=i2')
    outfit.items = []
  })

  it('shows the whole photo of each outfit item instead of cropping it', () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
    }
    outfit.items = [
      {
        id: 'i1', type: 'dress', subtype: null, name: 'Maxi dress', primary_color: null,
        colors: [], image_path: null, thumbnail_path: null, image_url: '/dress.jpg',
        thumbnail_url: '/dress-thumb.jpg', layer_type: null, position: 1,
      },
    ]
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    const photo = screen.getByAltText('Maxi dress')
    expect(photo).toHaveClass('object-contain')
    expect(photo).not.toHaveClass('object-cover')
    expect(photo).not.toHaveClass('group-hover:scale-105')
    outfit.items = []
  })

  it('says the outfit cannot be found instead of loading forever', () => {
    outfitQuery.current = { data: undefined, isLoading: false, isError: true }
    render(
      <NextIntlClientProvider locale="en" messages={{ outfits: messages('en', 'outfits') }} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    expect(screen.getByText(messages('en', 'outfits').detail.notFound)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: messages('en', 'outfits').detail.backToOutfits })).toHaveAttribute(
      'href',
      '/dashboard/outfits/saved',
    )
  })

  it('shows the forecast a look for a later day was made with', () => {
    const en = {
      outfits: messages('en', 'outfits'),
      common: messages('en', 'common'),
      history: messages('en', 'history'),
      constants: messages('en', 'constants'),
      wardrobe: messages('en', 'wardrobe'),
      suggest: messages('en', 'suggest'),
    }
    const saved = { ...outfit }
    Object.assign(outfit, {
      created_at: '2026-10-03T09:00:00Z',
      weather: {
        temperature: 18,
        feels_like: 17,
        humidity: 60,
        precipitation_chance: 10,
        condition: 'sunny',
        wind_speed: 14,
      },
    })
    render(
      <NextIntlClientProvider locale="en" messages={en} onError={() => {}}>
        <OutfitDetailPage />
      </NextIntlClientProvider>,
    )
    expect(screen.getByText(/^Forecast for/)).toBeInTheDocument()
    expect(screen.getByText('14 km/h')).toBeInTheDocument()
    Object.assign(outfit, saved)
  })
})
