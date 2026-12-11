'use client';

import { useLocale, useTranslations } from 'next-intl';
import { Droplets, Thermometer, Wind } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { usePreferences } from '@/lib/hooks/use-preferences';
import { useWeatherConditionLabel } from '@/lib/hooks/use-translated-constants';
import { displayValue, formatTemp } from '@/lib/temperature';
import { formatDateKey, formatShortDate } from '@/lib/utils';
import type { Outfit } from '@/lib/types';

// The weather saved with a suggestion: the forecast for its day when it was made for a later
// day, otherwise the reading at the time it was suggested.
export function OutfitWeatherStrip({ outfit }: { outfit: Outfit }) {
  const t = useTranslations('suggest');
  const locale = useLocale();
  const { data: prefs } = usePreferences();
  const conditionLabel = useWeatherConditionLabel();
  const weather = outfit.weather;
  if (!weather) return null;
  const unit = prefs?.temperature_unit === 'fahrenheit' ? 'fahrenheit' : 'celsius';
  const forecast =
    !!outfit.scheduled_for && outfit.scheduled_for > formatDateKey(new Date(outfit.created_at));

  return (
    <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground p-3 rounded-lg bg-muted/50">
      <span className="w-full text-xs">
        {forecast
          ? t('weather.forecastFor', { day: formatShortDate(outfit.scheduled_for!, locale) })
          : t('weather.whenSuggested', {
              time: new Date(outfit.created_at).toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' }),
            })}
      </span>
      <div className="flex items-center gap-1.5">
        <Thermometer className="h-4 w-4" />
        <span>{formatTemp(weather.temperature, unit)}</span>
        <span className="text-xs opacity-70">{t('weather.feelsLikeInline', { temp: displayValue(weather.feels_like, unit) })}</span>
      </div>
      <div className="flex items-center gap-1.5">
        <Droplets className="h-4 w-4" />
        <span>{t('weather.rainChance', { chance: weather.precipitation_chance })}</span>
      </div>
      {typeof weather.wind_speed === 'number' && (
        <div className="flex items-center gap-1.5">
          <Wind className="h-4 w-4" />
          <span>{t('weather.windSpeed', { speed: Math.round(weather.wind_speed) })}</span>
        </div>
      )}
      <Badge variant="outline">{conditionLabel(weather.condition)}</Badge>
    </div>
  );
}
