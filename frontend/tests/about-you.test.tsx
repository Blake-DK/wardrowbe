import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { AboutYou } from '@/components/about-you'
import { api } from '@/lib/api'

vi.unmock('next-intl')
vi.mock('@/lib/api', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  setAccessToken: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

function Wrapper({ children }: { children: ReactNode }) {
  const settings = JSON.parse(
    readFileSync(resolve(__dirname, '..', 'messages', 'en-GB', 'settings.json'), 'utf8'),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en-GB" messages={{ settings }} onError={() => {}}>
        {children}
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
}

const year = new Date().getFullYear()
const profile = { id: 'u1', gender: null, life_stage: null, birth_year: null }

describe('AboutYou', () => {
  it('saves gender, child and birth year and shows the worked-out age', async () => {
    vi.mocked(api.get).mockResolvedValue(profile)
    vi.mocked(api.patch).mockResolvedValue(profile)
    render(<AboutYou />, { wrapper: Wrapper })

    fireEvent.click(await screen.findByRole('button', { name: 'Woman' }))
    fireEvent.click(screen.getByRole('button', { name: 'Child' }))
    fireEvent.change(screen.getByLabelText('Year of birth'), {
      target: { value: String(year - 8) },
    })

    expect(screen.getByText('About 8 years old')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Child' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: /save/i }))

    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/users/me', {
        gender: 'woman',
        life_stage: 'child',
        birth_year: year - 8,
      }),
    )
  })

  it('shows saved details and clears a choice when pressed again', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...profile,
      gender: 'man',
      life_stage: 'adult',
      birth_year: year - 40,
    })
    vi.mocked(api.patch).mockResolvedValue(profile)
    render(<AboutYou />, { wrapper: Wrapper })

    expect(await screen.findByText('About 40 years old')).toBeInTheDocument()
    const man = screen.getByRole('button', { name: 'Man' })
    expect(man).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(man)
    fireEvent.click(screen.getByRole('button', { name: /save/i }))

    await waitFor(() =>
      expect(api.patch).toHaveBeenLastCalledWith('/users/me', {
        gender: null,
        life_stage: 'adult',
        birth_year: year - 40,
      }),
    )
  })

  it('will not save a year in the future', async () => {
    vi.mocked(api.get).mockResolvedValue(profile)
    render(<AboutYou />, { wrapper: Wrapper })

    fireEvent.change(await screen.findByLabelText('Year of birth'), {
      target: { value: String(year + 1) },
    })

    expect(screen.getByRole('button', { name: /save/i })).toBeDisabled()
  })
})
