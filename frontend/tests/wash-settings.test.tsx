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

const types = [
  { type: 'jeans', default: 6, own: null, items: 2 },
  { type: 't-shirt', default: 1, own: 2, items: 5 },
]

describe('WashSettings', () => {
  it('shows each type with its default and saves only the numbers filled in', async () => {
    vi.mocked(api.get).mockResolvedValue({ types })
    vi.mocked(api.patch).mockResolvedValue({ types })
    render(<WashSettings />, { wrapper: Wrapper })

    const jeans = await screen.findByLabelText(/jeans/i)
    expect(jeans).toHaveAttribute('placeholder', '6')
    expect(jeans).toHaveValue(null)
    expect(screen.getByLabelText(/t-shirt/i)).toHaveValue(2)

    fireEvent.change(jeans, { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText(/t-shirt/i), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: /save/i }))

    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/users/me/preferences/wash', {
        wash_intervals: { jeans: 3 },
      }),
    )
  })

  it('will not save a number outside 1 to 99', async () => {
    vi.mocked(api.get).mockResolvedValue({ types })
    render(<WashSettings />, { wrapper: Wrapper })

    fireEvent.change(await screen.findByLabelText(/jeans/i), { target: { value: '0' } })

    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled()
  })
})
