'use client';

import { useState } from 'react';
import Image from 'next/image';
import { CheckCircle2, Loader2, Maximize2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { ItemDetailDialog } from '@/components/item-detail-dialog';
import { useDescribeError } from '@/lib/errors';
import {
  useDuplicates,
  useKeepOne,
  useNotDuplicates,
  type DuplicateGroup,
} from '@/lib/hooks/use-duplicates';
import { useItem } from '@/lib/hooks/use-items';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';

function GroupCard({ group }: { group: DuplicateGroup }) {
  const t = useTranslations('wardrobe.duplicates');
  const typeLabel = useTypeLabel();
  const describeError = useDescribeError();
  const keep = useKeepOne();
  const notDuplicates = useNotDuplicates();
  const [keepId, setKeepId] = useState(group.items[0].id);
  // The item open in the full item window, to compare photos and details.
  const [openId, setOpenId] = useState<string | null>(null);
  // The window loads the item itself, so a photo made main or deleted there shows at once.
  const { data: freshItem } = useItem(openId ?? '');
  const openItem = freshItem ?? group.items.find((i) => i.id === openId) ?? null;
  const busy = keep.isPending || notDuplicates.isPending;

  return (
    <Card data-testid="duplicate-group">
      <CardContent className="p-4 space-y-3">
        <p className="text-xs text-muted-foreground">
          {group.reasons.map((reason) => t(`reasons.${reason}`)).join(' · ')}
        </p>
        <ul className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" role="radiogroup">
          {group.items.map((item) => {
            const chosen = item.id === keepId;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  role="radio"
                  aria-checked={chosen}
                  onClick={() => setKeepId(item.id)}
                  className={`w-full text-left rounded-lg border p-2 space-y-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                    chosen ? 'border-primary ring-1 ring-primary' : 'hover:bg-muted/50'
                  }`}
                >
                  <div className="relative aspect-square rounded-md overflow-hidden bg-tile">
                    {(item.thumbnail_url || item.image_url) && (
                      <Image
                        src={item.thumbnail_url || item.image_url || ''}
                        alt={item.name || typeLabel(item.type)}
                        fill
                        className="object-contain"
                        sizes="(min-width: 1024px) 200px, 45vw"
                      />
                    )}
                    {chosen && (
                      <CheckCircle2 className="absolute top-1 right-1 h-5 w-5 text-primary bg-background rounded-full" />
                    )}
                  </div>
                  <div className="min-w-0 text-xs">
                    <p className="font-medium truncate">{item.name || typeLabel(item.type)}</p>
                    <p className="text-muted-foreground truncate">
                      {[item.brand, item.primary_color].filter(Boolean).join(' · ') ||
                        typeLabel(item.type)}
                    </p>
                    <p className="text-muted-foreground">
                      {t('worn', { count: item.wear_count ?? 0 })}
                    </p>
                  </div>
                </button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="mt-1 h-7 w-full text-xs"
                  onClick={() => setOpenId(item.id)}
                >
                  <Maximize2 className="h-3 w-3 mr-1" />
                  {t('open')}
                </Button>
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            disabled={busy}
            onClick={() =>
              keep.mutate(
                {
                  keepId,
                  archiveIds: group.items.map((i) => i.id).filter((id) => id !== keepId),
                },
                {
                  onSuccess: () => toast.success(t('kept')),
                  onError: (error) => toast.error(describeError(error, t('keepError'))),
                }
              )
            }
          >
            {keep.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {t('keepSelected')}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() =>
              notDuplicates.mutate(
                group.items.map((i) => i.id),
                {
                  onSuccess: () => toast.success(t('dismissed')),
                  onError: (error) => toast.error(describeError(error, t('dismissError'))),
                }
              )
            }
          >
            {notDuplicates.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {t('notDuplicates')}
          </Button>
        </div>
        {openItem && (
          <ItemDetailDialog
            item={openItem}
            open
            onOpenChange={(open) => {
              if (!open) setOpenId(null);
            }}
          />
        )}
      </CardContent>
    </Card>
  );
}

export function DuplicatesView() {
  const t = useTranslations('wardrobe.duplicates');
  const { data, isLoading, isError } = useDuplicates();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('title')}</h1>
        <p className="text-muted-foreground">{t('intro')}</p>
      </div>
      {isLoading ? (
        <Loader2 className="h-6 w-6 animate-spin" />
      ) : isError ? (
        <p className="text-destructive">{t('loadError')}</p>
      ) : data && data.groups.length > 0 ? (
        <div className="space-y-4">
          {data.groups.map((group) => (
            <GroupCard key={group.items.map((i) => i.id).join()} group={group} />
          ))}
        </div>
      ) : (
        <p className="text-muted-foreground">{t('empty')}</p>
      )}
    </div>
  );
}
