'use client';

import { MapPin } from 'lucide-react';
import { useTranslations } from 'next-intl';

import { Button } from '@/components/ui/button';
import type { Preferences } from '@/lib/types';

// Says where the cold and hot temperatures come from, and lets a person who set their own go back
// to their location's.
export function TemperatureSource({
  source,
  onUseLocation,
  disabled,
}: {
  source: Preferences['temperature_source'];
  onUseLocation: () => void;
  disabled?: boolean;
}) {
  const t = useTranslations('settings.temperature');
  if (!source) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="temperature-source">
      <MapPin className="h-3.5 w-3.5 flex-shrink-0" />
      <span>{t(`source.${source}`)}</span>
      {source === 'own' && (
        <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={onUseLocation} disabled={disabled}>
          {t('useLocation')}
        </Button>
      )}
    </div>
  );
}
