'use client';

import Image from 'next/image';
import { ExternalLink, Loader2, Sparkles } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useDescribeError } from '@/lib/errors';
import {
  useAcceptPhotoSuggestion,
  useDeclinePhotoSuggestion,
  usePhotoSuggestion,
} from '@/lib/hooks/use-items';

interface PhotoSuggestionCardProps {
  itemId: string;
  currentImageUrl: string;
  enabled: boolean;
  onAccepted?: () => void;
}

function siteName(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return null;
  }
}

// A clearer photo of the item found online. Nothing changes until the owner picks one.
export function PhotoSuggestionCard({
  itemId,
  currentImageUrl,
  enabled,
  onAccepted,
}: PhotoSuggestionCardProps) {
  const t = useTranslations('wardrobe.itemDetail.photoSuggestion');
  const describeError = useDescribeError();
  const { data: suggestion } = usePhotoSuggestion(itemId, enabled);
  const accept = useAcceptPhotoSuggestion();
  const decline = useDeclinePhotoSuggestion();

  const foundUrl = suggestion?.medium_url || suggestion?.image_url;
  if (!enabled || !suggestion || !foundUrl) return null;

  const site = siteName(suggestion.source_url);
  const busy = accept.isPending || decline.isPending;

  return (
    <section
      className="rounded-lg border bg-muted/40 p-3 space-y-3"
      aria-label={t('title')}
      data-testid="photo-suggestion-card"
    >
      <div className="flex items-start gap-2">
        <Sparkles className="h-4 w-4 mt-0.5 text-primary flex-shrink-0" />
        <div className="space-y-0.5 min-w-0">
          <p className="text-sm font-medium">{t('title')}</p>
          <p className="text-xs text-muted-foreground">{t('description')}</p>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <figure className="space-y-1">
          <div className="relative aspect-square rounded-md overflow-hidden bg-muted">
            <Image src={currentImageUrl} alt={t('yours')} fill className="object-cover" sizes="160px" />
          </div>
          <figcaption className="text-xs text-muted-foreground text-center">{t('yours')}</figcaption>
        </figure>
        <figure className="space-y-1">
          <div className="relative aspect-square rounded-md overflow-hidden bg-muted">
            <Image src={foundUrl} alt={t('foundAlt')} fill className="object-contain bg-white" sizes="160px" />
          </div>
          <figcaption className="text-xs text-muted-foreground text-center truncate">
            {suggestion.product_name || t('found')}
          </figcaption>
        </figure>
      </div>
      {suggestion.source_url && (
        <a
          href={suggestion.source_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-xs text-primary hover:underline break-all"
        >
          <ExternalLink className="h-3 w-3 flex-shrink-0" />
          {site ? t('viewSourceAt', { site }) : t('viewSource')}
        </a>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy}
          onClick={() =>
            accept.mutate(itemId, {
              onSuccess: () => {
                toast.success(t('accepted'));
                onAccepted?.();
              },
              onError: (error) => toast.error(describeError(error, t('acceptError'))),
            })
          }
        >
          {accept.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
          {t('accept')}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() =>
            decline.mutate(itemId, {
              onSuccess: () => toast.success(t('declined')),
              onError: (error) => toast.error(describeError(error, t('declineError'))),
            })
          }
        >
          {decline.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
          {t('decline')}
        </Button>
      </div>
    </section>
  );
}
