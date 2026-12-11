'use client';

import { useTranslations } from 'next-intl';

export default function InsightsLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('nav');
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">{t('insights')}</h1>
      {children}
    </div>
  );
}
