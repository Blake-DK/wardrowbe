'use client';

import { Loader2, Trash2, Wand2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { ZoomableImage } from '@/components/shared/zoomable-image';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { errorKey } from '@/components/try-on';
import { useDescribeError } from '@/lib/errors';
import {
  isRunning,
  useDeleteOutfitTryOn,
  useOutfitTryOn,
  useStartOutfitTryOn,
  useTryOnAvailable,
} from '@/lib/hooks/use-try-on';
import { useUserProfile } from '@/lib/hooks/use-user';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import type { OutfitItem } from '@/lib/types';

// "Try on this outfit": every clothing garment rendered in turn onto the person's photo.
// Hidden where single try-on is: server off, Switch person, and children.
export function OutfitTryOnCard({ outfitId, items }: { outfitId: string; items: OutfitItem[] }) {
  const available = useTryOnAvailable();
  const { data: profile } = useUserProfile();
  const isChild = profile?.life_stage === 'child';
  if (!available || isChild || !profile) return null;
  return <OutfitTryOnBody outfitId={outfitId} items={items} />;
}

function OutfitTryOnBody({ outfitId, items }: { outfitId: string; items: OutfitItem[] }) {
  const t = useTranslations('tryOn');
  const typeLabel = useTypeLabel();
  const describeError = useDescribeError();
  const { data: row } = useOutfitTryOn(outfitId);
  const start = useStartOutfitTryOn(outfitId);
  const remove = useDeleteOutfitTryOn(outfitId);
  const running = !!row && isRunning(row);
  const failedItem = row?.failed_item_id
    ? items.find((item) => item.id === row.failed_item_id)
    : undefined;

  const onStart = () =>
    start.mutate(undefined, {
      onError: (error) => toast.error(describeError(error, t('startError'))),
    });
  const onDelete = () =>
    remove.mutate(undefined, {
      onError: (error) => toast.error(describeError(error, t('history.deleteError'))),
    });

  return (
    <Card>
      <CardContent className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-muted-foreground uppercase tracking-wide">
          {t('outfit.title')}
        </h2>
        <p className="text-sm text-muted-foreground">{t('outfit.leftOut')}</p>

        {running && (
          <p className="flex items-center gap-2 text-sm" role="status">
            <Loader2 className="h-4 w-4 animate-spin" />
            {row.garments
              ? t('outfit.progress', { done: row.done, total: row.garments })
              : t('outfit.starting')}
          </p>
        )}
        {running && <p className="text-xs text-muted-foreground">{t('outfit.hint')}</p>}

        {row?.status === 'failed' && (
          <p className="text-sm text-destructive">
            {failedItem
              ? t('outfit.failedOn', { item: failedItem.name || typeLabel(failedItem.type) })
              : t(`errors.${errorKey(row.error_code)}`)}
            {row.result_url && ` ${t('outfit.lastGood')}`}
          </p>
        )}

        {row?.result_url && (
          <div className="relative mx-auto aspect-[3/4] w-full max-w-xs overflow-hidden rounded-lg border bg-tile">
            <ZoomableImage
              key={row.result_url}
              src={row.result_url}
              alt={t('outfit.alt')}
              sizes="(max-width: 640px) 100vw, 320px"
            />
          </div>
        )}

        {!running && (
          <div className="flex flex-wrap gap-2">
            <Button onClick={onStart} disabled={start.isPending || remove.isPending}>
              {start.isPending ? (
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
              ) : (
                <Wand2 className="h-4 w-4 mr-2" />
              )}
              {row ? t('outfit.again') : t('outfit.start')}
            </Button>
            {row && (
              <Button
                variant="outline"
                onClick={onDelete}
                disabled={start.isPending || remove.isPending}
              >
                {remove.isPending ? (
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                ) : (
                  <Trash2 className="h-4 w-4 mr-2" />
                )}
                {t('history.delete')}
              </Button>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
