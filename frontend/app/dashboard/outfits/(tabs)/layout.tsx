'use client';

import { useTranslations } from 'next-intl';
import { RouteTabs, type RouteTab } from '@/components/outfits/route-tabs';
import { OUTFIT_TABS } from '@/lib/outfit-routes';

export default function OutfitsTabsLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('nav');

  const tabs: RouteTab[] = [
    // The fuller Suggest form (Plan) is opened from the Week view, so Week stays lit there.
    {
      label: t('outfitTabs.week'),
      href: OUTFIT_TABS.week,
      match: (pathname) =>
        [OUTFIT_TABS.week, OUTFIT_TABS.plan].some(
          (href) => pathname === href || pathname.startsWith(href + '/')
        ),
    },
    { label: t('outfitTabs.calendar'), href: OUTFIT_TABS.calendar },
    { label: t('outfitTabs.saved'), href: OUTFIT_TABS.saved },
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
