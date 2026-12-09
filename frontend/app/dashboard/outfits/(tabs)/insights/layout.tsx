'use client';

import { useTranslations } from 'next-intl';
import { RouteTabs, type RouteTab } from '@/components/outfits/route-tabs';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { OUTFIT_TABS } from '@/lib/outfit-routes';

export default function InsightsLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('nav');
  const aiUiEnabled = useAiUiEnabled();
  const sections: RouteTab[] = [
    ...(aiUiEnabled === false ? [] : [{ label: t('insightSections.style'), href: OUTFIT_TABS.insights }]),
    { label: t('insightSections.statistics'), href: OUTFIT_TABS.statistics },
    { label: t('insightSections.achievements'), href: OUTFIT_TABS.achievements },
  ];
  return (
    <div className="space-y-6">
      <RouteTabs tabs={sections} label={t('outfitTabs.insights')} size="sm" />
      {children}
    </div>
  );
}
