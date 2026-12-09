import React from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { Sidebar } from '@/components/sidebar'
import { MobileSidebar } from '@/components/mobile-sidebar'
import { MobileNav } from '@/components/mobile-nav'
import OutfitsTabsLayout from '@/app/dashboard/outfits/(tabs)/layout'
import InsightsLayout from '@/app/dashboard/outfits/(tabs)/insights/layout'
import OutfitsPage from '@/app/dashboard/outfits/page'
import outfitRedirects from '../outfit-redirects'

const nav = vi.hoisted(() => ({ pathname: '/dashboard', query: '', replace: vi.fn() }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.query),
}))

// The pages that became tabs of Outfits.
const OLD_HREFS = [
  '/dashboard/suggest',
  '/dashboard/pairings',
  '/dashboard/history',
  '/dashboard/learning',
  '/dashboard/analytics',
  '/dashboard/achievements',
]

const NAVS = {
  'desktop sidebar': () => <Sidebar />,
  'mobile sidebar': () => <MobileSidebar open onClose={() => {}} />,
  'mobile bottom nav': () => <MobileNav />,
}

function mockFeatures(body: Record<string, unknown> | 'pending') {
  global.fetch = vi.fn(() =>
    body === 'pending'
      ? new Promise<Response>(() => {})
      : Promise.resolve(
          new Response(JSON.stringify({ background_removal: false, max_upload_size_mb: 20, ...body }), {
            status: 200,
          }),
        ),
  ) as unknown as typeof fetch
}

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

function hrefs() {
  return screen.getAllByRole('link').map((link) => link.getAttribute('href'))
}

beforeEach(() => {
  vi.clearAllMocks()
  nav.pathname = '/dashboard'
  nav.query = ''
})

describe.each(Object.entries(NAVS))('the %s', (_, ui) => {
  it('has one Outfits entry and none of the pages it replaced', () => {
    mockFeatures({ ai_ui_enabled: true })
    renderWithClient(ui())
    expect(hrefs().filter((href) => href === '/dashboard/outfits')).toHaveLength(1)
    for (const href of OLD_HREFS) expect(hrefs()).not.toContain(href)
  })
})

describe('Outfits tabs', () => {
  it('shows Plan, Calendar, Saved and Insights with the AI on', async () => {
    mockFeatures({ ai_ui_enabled: true })
    nav.pathname = '/dashboard/outfits/saved'
    renderWithClient(<OutfitsTabsLayout>body</OutfitsTabsLayout>)
    await waitFor(() =>
      expect(hrefs()).toEqual([
        '/dashboard/outfits/plan',
        '/dashboard/outfits/calendar',
        '/dashboard/outfits/saved',
        '/dashboard/outfits/insights',
      ]),
    )
    expect(screen.getByRole('link', { current: 'page' })).toHaveAttribute('href', '/dashboard/outfits/saved')
  })

  it('drops Plan and opens Insights on statistics with the AI off', async () => {
    mockFeatures({ ai_ui_enabled: false })
    nav.pathname = '/dashboard/outfits/insights/statistics'
    renderWithClient(<OutfitsTabsLayout>body</OutfitsTabsLayout>)
    await waitFor(() => expect(hrefs()).not.toContain('/dashboard/outfits/plan'))
    expect(screen.getByRole('link', { current: 'page' })).toHaveAttribute(
      'href',
      '/dashboard/outfits/insights/statistics',
    )
  })

  it('hides the learned style section of Insights with the AI off', async () => {
    mockFeatures({ ai_ui_enabled: false })
    renderWithClient(<InsightsLayout>body</InsightsLayout>)
    await waitFor(() => expect(hrefs()).not.toContain('/dashboard/outfits/insights'))
    expect(hrefs()).toContain('/dashboard/outfits/insights/achievements')
  })
})

describe('/dashboard/outfits', () => {
  it.each([
    ['', true, '/dashboard/outfits/plan'],
    ['', false, '/dashboard/outfits/saved'],
    ['view=calendar', true, '/dashboard/outfits/calendar'],
    ['filter=my-looks', true, '/dashboard/outfits/saved?filter=my-looks'],
  ])('with "%s" and AI %s opens %s', async (query, aiUiEnabled, target) => {
    mockFeatures({ ai_ui_enabled: aiUiEnabled })
    nav.query = query
    renderWithClient(<OutfitsPage />)
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith(target))
  })
})

describe('old routes', () => {
  it('redirect to their tab', () => {
    const redirects = outfitRedirects as { source: string; destination: string; permanent: boolean }[]
    const bySource = Object.fromEntries(redirects.map((r) => [r.source, r]))
    expect(Object.keys(bySource).sort()).toEqual([...OLD_HREFS].sort())
    expect(bySource['/dashboard/suggest'].destination).toBe('/dashboard/outfits/plan')
    expect(bySource['/dashboard/history'].destination).toBe('/dashboard/outfits/calendar')
    expect(bySource['/dashboard/pairings'].destination).toBe('/dashboard/outfits/saved?filter=pairings')
    expect(bySource['/dashboard/learning'].destination).toBe('/dashboard/outfits/insights')
    expect(redirects.every((r) => r.permanent === false)).toBe(true)
  })
})
