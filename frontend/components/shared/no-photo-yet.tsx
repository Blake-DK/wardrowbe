'use client';

import { ImageOff } from 'lucide-react';
import { useTranslations } from 'next-intl';

// Stands in for an item's photo while it only has a placeholder (order email, receipt line).
export function NoPhotoYet({ label }: { label: string }) {
  const t = useTranslations('common');
  return (
    <div className="w-full h-full flex flex-col items-center justify-center gap-1 bg-muted text-muted-foreground p-1 text-center">
      <ImageOff className="h-5 w-5" aria-hidden="true" />
      <span className="text-xs">{label}</span>
      <span className="text-[10px]">{t('noPhotoYet')}</span>
    </div>
  );
}
