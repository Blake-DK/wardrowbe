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
import { useOptionalLightbox } from '@/lib/lightbox-context';
import type { PhotoView } from '@/lib/types';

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

// Photos of the item found online. Nothing changes until the owner picks.
export function PhotoSuggestionCard({
  itemId,
  currentImageUrl,
  enabled,
  onAccepted,
}: PhotoSuggestionCardProps) {
  const t = useTranslations('wardrobe.itemDetail.photoSuggestion');
  const tMatching = useTranslations('wardrobe.photoMatching');
  const lightbox = useOptionalLightbox();
  const describeError = useDescribeError();
  const { data: suggestion } = usePhotoSuggestion(itemId, enabled);
  const accept = useAcceptPhotoSuggestion();
  const decline = useDeclinePhotoSuggestion();

  const photos = (suggestion?.images ?? []).filter((photo) => photo.medium_url || photo.image_url);
  if (!enabled || !suggestion || photos.length === 0) return null;

  const viewLabels: Record<PhotoView, string> = {
    front: t('views.front'),
    back: t('views.back'),
    side: t('views.side'),
    detail: t('views.detail'),
    worn_front: t('views.worn_front'),
    worn_back: t('views.worn_back'),
  };
  // The server only sends these five views; an unknown one shows as a detail.
  const viewLabel = (view: PhotoView) => viewLabels[view] ?? viewLabels['detail'];
  const count = photos.length;
  const site = siteName(suggestion.source_url);
  const busy = accept.isPending || decline.isPending;
  const slides = [
    { uri: currentImageUrl, itemName: t('yours') },
    ...photos.map((photo) => ({
      uri: (photo.image_url || photo.medium_url) as string,
      itemName: viewLabel(photo.view),
    })),
  ];
  const openAt = lightbox ? (index: number) => lightbox.open(slides, index) : undefined;
  const thumbClass =
    'relative block w-full aspect-square rounded-md overflow-hidden cursor-zoom-in disabled:cursor-default focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring';

  return (
    <section
      className="rounded-lg border bg-muted/40 p-3 space-y-3"
      aria-label={t('title', { count })}
      data-testid="photo-suggestion-card"
    >
      <div className="flex items-start gap-2">
        <Sparkles className="h-4 w-4 mt-0.5 text-primary flex-shrink-0" />
        <div className="space-y-0.5 min-w-0">
          <p className="text-sm font-medium">{t('title', { count })}</p>
          <p className="text-xs text-muted-foreground">{t('description', { count })}</p>
          {suggestion.product_name && (
            <p className="text-xs text-muted-foreground truncate">{suggestion.product_name}</p>
          )}
        </div>
      </div>
      <ul className="flex gap-2 overflow-x-auto pb-1" data-testid="photo-suggestion-strip">
        <li className="flex-shrink-0 w-20 space-y-1">
          <button
            type="button"
            onClick={() => openAt?.(0)}
            disabled={!openAt}
            aria-label={`${tMatching('viewLarger')}: ${t('yours')}`}
            className={`${thumbClass} bg-muted ring-1 ring-border`}
          >
            <Image src={currentImageUrl} alt={t('yours')} fill className="object-cover" sizes="80px" />
          </button>
          <p className="text-[11px] text-muted-foreground text-center truncate">{t('yours')}</p>
        </li>
        {photos.map((photo, index) => {
          const label = viewLabel(photo.view);
          return (
            <li key={photo.id} className="flex-shrink-0 w-20 space-y-1">
              <button
                type="button"
                onClick={() => openAt?.(index + 1)}
                disabled={!openAt}
                aria-label={`${tMatching('viewLarger')}: ${label}`}
                className={`${thumbClass} bg-white`}
              >
                <Image
                  src={(photo.medium_url || photo.image_url) as string}
                  alt={t('foundAlt', { view: label })}
                  fill
                  className="object-contain"
                  sizes="80px"
                />
              </button>
              <p className="text-[11px] text-muted-foreground text-center truncate">{label}</p>
            </li>
          );
        })}
      </ul>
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
                toast.success(t('accepted', { count }));
                onAccepted?.();
              },
              onError: (error) => toast.error(describeError(error, t('acceptError'))),
            })
          }
        >
          {accept.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
          {t('accept', { count })}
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
