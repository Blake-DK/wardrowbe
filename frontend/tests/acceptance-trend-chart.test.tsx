import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AcceptanceTrendChart } from '@/components/acceptance-trend-chart'

vi.mock('next-intl', () => ({
  useLocale: () => 'de',
  useTranslations: () => (key: string) => key,
}))

describe('AcceptanceTrendChart', () => {
  it('labels each week from its ISO start date on the app locale', () => {
    render(
      <AcceptanceTrendChart
        data={[
          { period: 'Oct 06', period_start: '2026-10-06', total: 2, accepted: 1, rejected: 1, rate: 50 },
        ]}
      />,
    )

    const expected = new Date(2026, 9, 6).toLocaleDateString('de', { month: 'short', day: 'numeric' })
    expect(screen.getByText(expected)).toBeInTheDocument()
    expect(screen.queryByText('Oct 06')).not.toBeInTheDocument()
  })

  it('leaves out weeks where nothing was accepted or dismissed', () => {
    render(
      <AcceptanceTrendChart
        data={[
          { period: 'Oct 06', period_start: '2026-10-06', total: 3, accepted: 0, rejected: 0, rate: null },
          { period: 'Oct 13', period_start: '2026-10-13', total: 2, accepted: 1, rejected: 1, rate: 50 },
        ]}
      />,
    )

    const skipped = new Date(2026, 9, 6).toLocaleDateString('de', { month: 'short', day: 'numeric' })
    expect(screen.queryByText(skipped)).not.toBeInTheDocument()
    expect(screen.getAllByText('percent')).toHaveLength(1)
  })
})
