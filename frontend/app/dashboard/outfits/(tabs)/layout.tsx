'use client';

import { useTranslations } from 'next-intl';
import { RouteTabs, type RouteTab } from '@/components/outfits/route-tabs';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { OUTFIT_TABS } from '@/lib/outfit-routes';

export default function OutfitsTabsLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('nav');
  const aiUiEnabled = useAiUiEnabled();
  const startsWith = (prefix: string) => (pathname: string) =>
    pathname === prefix || pathname.startsWith(prefix + '/');

  const tabs: RouteTab[] = [
    ...(aiUiEnabled === false
      ? []
      : [{ label: t('outfitTabs.plan'), href: OUTFIT_TABS.plan, match: startsWith(OUTFIT_TABS.plan) }]),
    { label: t('outfitTabs.calendar'), href: OUTFIT_TABS.calendar },
    { label: t('outfitTabs.saved'), href: OUTFIT_TABS.saved },
    {
      label: t('outfitTabs.insights'),
      href: aiUiEnabled === false ? OUTFIT_TABS.statistics : OUTFIT_TABS.insights,
      match: startsWith(OUTFIT_TABS.insights),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <h1 className="text-2xl font-bold tracking-tight">{t('outfits')}</h1>
        <RouteTabs tabs={tabs} label={t('outfits')} />
      </div>
      {children}
    </div>
  );
}
