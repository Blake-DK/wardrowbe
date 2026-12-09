import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { WashSettings } from '@/components/wash-settings'
import { api } from '@/lib/api'

vi.unmock('next-intl')
vi.mock('@/lib/api', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

function messages(namespace: string) {
  return JSON.parse(
    readFileSync(resolve(__dirname, '..', 'messages', 'en-GB', `${namespace}.json`), 'utf8'),
  )
}

function Wrapper({ children }: { children: ReactNode }) {
  const all = Object.fromEntries(
    ['settings', 'constants', 'common'].map((ns) => [ns, messages(ns)]),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en-GB" messages={all} onError={() => {}}>
        {children}
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
}

const categories = [
  {
    category: 'bottoms',
    own: null,
    items: 3,
    types: [
      { type: 'jeans', default: 6, own: 3, items: 2 },
      { type: 'pants', default: 4, own: null, items: 1 },
    ],
  },
  {
    category: 'tops',
    own: 2,
    items: 5,
    types: [{ type: 't-shirt', default: 1, own: null, items: 5 }],
  },
]

describe('WashSettings', () => {
  it('shows categories with their defaults and saves category and type numbers', async () => {
    vi.mocked(api.get).mockResolvedValue({ categories })
    vi.mocked(api.patch).mockResolvedValue({ categories })
    render(<WashSettings />, { wrapper: Wrapper })

    const bottoms = await screen.findByLabelText(/bottoms/i)
    expect(bottoms).toHaveAttribute('placeholder', '4-6')
    expect(bottoms).toHaveValue('')
    expect(screen.getByLabelText(/tops/i)).toHaveValue('2')
    // Bottoms has a type with its own number, so its types start open.
    expect(screen.getByLabelText(/jeans/i)).toHaveValue('3')
    expect(screen.queryByLabelText(/t-shirt/i)).not.toBeInTheDocument()

    fireEvent.change(bottoms, { target: { value: '2' } })
    expect(screen.getByLabelText(/^pants|trousers/i)).toHaveAttribute('placeholder', '2')
    fireEvent.click(screen.getByRole('button', { name: /save/i }))

    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/users/me/preferences/wash', {
        categories: { bottoms: 2, tops: 2 },
        types: { jeans: 3 },
      }),
    )
  })

  it('opens a category to set single types', async () => {
    vi.mocked(api.get).mockResolvedValue({ categories })
    render(<WashSettings />, { wrapper: Wrapper })

    await screen.findByLabelText(/tops/i)
    fireEvent.click(screen.getAllByRole('button', { name: /by type/i })[1])

    expect(screen.getByLabelText(/t-shirt/i)).toHaveAttribute('placeholder', '2')
  })

  it('will not save a number outside 1 to 99', async () => {
    vi.mocked(api.get).mockResolvedValue({ categories })
    render(<WashSettings />, { wrapper: Wrapper })

    fireEvent.change(await screen.findByLabelText(/bottoms/i), { target: { value: '0' } })

    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled()
  })
})
