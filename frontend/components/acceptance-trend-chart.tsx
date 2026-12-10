'use client';

import { useLocale, useTranslations } from 'next-intl';
import type { AcceptanceRateTrend } from '@/lib/hooks/use-analytics';
import { formatDate } from '@/lib/utils';

const PERIOD_OPTIONS: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' };

type RatedWeek = AcceptanceRateTrend & { rate: number };

// Weeks where nothing was accepted or dismissed have no rate, so they are left out of the chart.
export function ratedWeeks(data: AcceptanceRateTrend[]): RatedWeek[] {
  return data.filter((week): week is RatedWeek => week.rate !== null);
}

export function AcceptanceTrendChart({ data }: { data: AcceptanceRateTrend[] }) {
  const t = useTranslations('analytics');
  const locale = useLocale();
  const weeks = ratedWeeks(data);
  const maxTotal = Math.max(...weeks.map((d) => d.total), 1);

  return (
    <div className="space-y-2">
      {weeks.map((week) => (
        <div key={week.period_start} className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground w-16 flex-shrink-0">{formatDate(week.period_start, locale, PERIOD_OPTIONS)}</span>
          <div className="flex-1 flex items-center gap-2">
            <div
              className="h-4 bg-primary/20 rounded relative overflow-hidden"
              style={{ width: `${(week.total / maxTotal) * 100}%`, minWidth: '20px' }}
            >
              <div
                className="absolute inset-y-0 left-0 bg-primary rounded"
                style={{ width: `${week.rate}%` }}
              />
            </div>
            <span className="text-xs text-muted-foreground">{t('percent', { value: week.rate.toFixed(0) })}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
