import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fireEvent, render, screen } from '@testing-library/react'
import { NextIntlClientProvider } from 'next-intl'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { TemperatureSource } from '@/components/settings/temperature-source'
import { preferencesToSave } from '@/lib/temperature-source'
import type { Preferences } from '@/lib/types'

vi.unmock('next-intl')

function Wrapper({ children }: { children: ReactNode }) {
  const settings = JSON.parse(
    readFileSync(resolve(__dirname, '..', 'messages', 'en', 'settings.json'), 'utf8'),
  )
  return (
    <NextIntlClientProvider locale="en" messages={{ settings }} onError={() => {}}>
      {children}
    </NextIntlClientProvider>
  )
}

const saved = (overrides: Partial<Preferences>) =>
  ({ cold_threshold: 23, hot_threshold: 33, temperature_source: 'location', ...overrides }) as Preferences

describe('preferencesToSave', () => {
  it('leaves the location temperatures out when the person did not change them', () => {
    const payload = preferencesToSave(
      { cold_threshold: 23, hot_threshold: 33, temperature_source: 'location', variety_level: 'high' },
      saved({}),
    )
    expect(payload).toEqual({ variety_level: 'high' })
  })

  it('sends them once the person changes one', () => {
    const payload = preferencesToSave({ cold_threshold: 20, hot_threshold: 33 }, saved({}))
    expect(payload).toEqual({ cold_threshold: 20, hot_threshold: 33 })
  })

  it('always sends a person their own values', () => {
    const payload = preferencesToSave(
      { cold_threshold: 20, hot_threshold: 35 },
      saved({ cold_threshold: 20, hot_threshold: 35, temperature_source: 'own' }),
    )
    expect(payload).toEqual({ cold_threshold: 20, hot_threshold: 35 })
  })
})

describe('TemperatureSource', () => {
  it('says the temperatures come from the location', () => {
    render(<TemperatureSource source="location" onUseLocation={() => {}} />, { wrapper: Wrapper })
    expect(screen.getByText(/Worked out from your location's last year of weather/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('offers to go back to the location when the person set their own', () => {
    const onUseLocation = vi.fn()
    render(<TemperatureSource source="own" onUseLocation={onUseLocation} />, { wrapper: Wrapper })
    fireEvent.click(screen.getByRole('button', { name: "Use my location's temperatures" }))
    expect(onUseLocation).toHaveBeenCalledOnce()
  })
})
