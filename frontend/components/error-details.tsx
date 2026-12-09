'use client';

import { useTranslations } from 'next-intl';

// What went wrong, in small print under an error screen, so a screenshot of it says why.
export function ErrorDetails({ error }: { error: Error & { digest?: string } }) {
  const t = useTranslations('errors.details');
  const where = typeof window === 'undefined' ? '' : window.location.pathname + window.location.search;
  const firstFrame = error.stack?.split('\n').find((line) => line.trim().startsWith('at '))?.trim();
  return (
    <details className="mt-6 w-full max-w-md text-left text-xs text-muted-foreground" open>
      <summary className="cursor-pointer">{t('title')}</summary>
      <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-muted p-3">
        {[
          `${error.name}: ${error.message}`,
          firstFrame,
          error.digest && `digest ${error.digest}`,
          where,
          new Date().toISOString(),
        ]
          .filter(Boolean)
          .join('\n')}
      </pre>
    </details>
  );
}
