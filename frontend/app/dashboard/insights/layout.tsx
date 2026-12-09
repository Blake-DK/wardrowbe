'use client';

import { useEffect } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { RouteTabs, type RouteTab } from '@/components/outfits/route-tabs';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { INSIGHTS } from '@/lib/outfit-routes';

export default function InsightsLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('nav');
  const aiUiEnabled = useAiUiEnabled();
  const pathname = usePathname();
  const router = useRouter();
  // Your style is learned by the AI; with the AI off, Insights opens on Statistics.
  const styleHidden = aiUiEnabled === false && pathname === INSIGHTS.style;

  useEffect(() => {
    if (styleHidden) router.replace(INSIGHTS.statistics);
  }, [styleHidden, router]);

  const sections: RouteTab[] = [
    ...(aiUiEnabled === false ? [] : [{ label: t('insightSections.style'), href: INSIGHTS.style }]),
    { label: t('insightSections.statistics'), href: INSIGHTS.statistics },
    { label: t('insightSections.achievements'), href: INSIGHTS.achievements },
  ];
  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <h1 className="text-2xl font-bold tracking-tight">{t('insights')}</h1>
        <RouteTabs tabs={sections} label={t('insights')} />
      </div>
      {styleHidden ? null : children}
    </div>
  );
}
