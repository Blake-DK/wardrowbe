'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, ExternalLink, Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { useFamily, useFamilyItems } from '@/lib/hooks/use-family';
import { useColorLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';
import type { Item } from '@/lib/types';
import { PHOTO_BACKGROUND } from '@/lib/colors';

// A family member's wardrobe to look through. Nothing here can change their items.
export default function FamilyWardrobePage() {
  const { memberId } = useParams<{ memberId: string }>();
  const t = useTranslations('family.wardrobe');
  const typeLabel = useTypeLabel();
  const colorLabel = useColorLabel();
  const { data: family } = useFamily();
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<Item[]>([]);
  const [open, setOpen] = useState<Item | null>(null);
  const { data, isLoading, isError } = useFamilyItems(memberId, page);

  // Pages are added as they load, so "Show more" keeps what is already on screen.
  const shown = page === 1 ? (data?.items ?? []) : [...items, ...(data?.items ?? [])];
  const loadMore = () => {
    setItems(shown);
    setPage(page + 1);
  };

  const member = family?.members.find((m) => m.id === memberId);
  const title = member ? t('title', { name: member.display_name }) : t('titleUnknown');
  const label = (item: Item) => item.name || typeLabel(item.type);

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <Button asChild variant="ghost" className="h-11 -ml-3">
          <Link href="/dashboard/family">
            <ArrowLeft className="mr-2 h-4 w-4" />
            {t('back')}
          </Link>
        </Button>
        <h1 className="text-2xl font-bold break-words">{title}</h1>
        <p className="text-sm text-muted-foreground">{t('readOnly')}</p>
      </div>

      {isLoading && page === 1 ? (
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      ) : isError ? (
        <p className="text-sm text-muted-foreground">{t('error')}</p>
      ) : shown.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('empty')}</p>
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {shown.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setOpen(item)}
              className="overflow-hidden rounded-lg border text-left"
            >
              {item.thumbnail_url || item.image_url ? (
                <img
                  src={item.thumbnail_url || item.image_url}
                  alt={label(item)}
                  className="aspect-square w-full object-contain"
                  style={{ backgroundColor: PHOTO_BACKGROUND }}
                />
              ) : (
                <div className="aspect-square w-full bg-muted" />
              )}
              <div className="p-2">
                <p className="truncate text-sm font-medium">{label(item)}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {[typeLabel(item.type), item.brand].filter(Boolean).join(' · ')}
                </p>
              </div>
            </button>
          ))}
        </div>
      )}

      {data?.has_more && (
        <Button variant="outline" className="h-12 w-full" onClick={loadMore} disabled={isLoading}>
          {t('showMore')}
        </Button>
      )}

      <Dialog open={!!open} onOpenChange={(next) => !next && setOpen(null)}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
          {open && (
            <>
              <DialogHeader className="text-left">
                <DialogTitle className="break-words">{label(open)}</DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                {[
                  open.medium_url || open.image_url,
                  ...open.additional_images.map((i) => i.medium_url || i.image_url),
                ]
                  .filter(Boolean)
                  .map((src) => (
                    <img
                      key={src}
                      src={src}
                      alt={label(open)}
                      className="w-full rounded-lg bg-muted object-contain"
                    />
                  ))}
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  {(
                    [
                      [t('type'), typeLabel(open.type)],
                      [t('brand'), open.brand],
                      [t('colour'), open.primary_color && colorLabel(open.primary_color)],
                      [t('size'), open.tags?.size],
                      [t('articleNumber'), open.tags?.article_number],
                    ] as const
                  )
                    .filter(([, value]) => value)
                    .map(([name, value]) => (
                      <div key={name} className="contents">
                        <dt className="text-muted-foreground">{name}</dt>
                        <dd className="break-words">{value}</dd>
                      </div>
                    ))}
                </dl>
                {open.tags?.source_url && (
                  <Button asChild variant="outline" className="h-11 w-full">
                    <a href={open.tags.source_url} target="_blank" rel="noopener noreferrer">
                      <ExternalLink className="mr-2 h-4 w-4" />
                      {t('listing')}
                    </a>
                  </Button>
                )}
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
