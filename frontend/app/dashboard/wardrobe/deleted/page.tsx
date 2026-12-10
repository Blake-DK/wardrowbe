'use client';

import { useState } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { ArrowLeft, Loader2, RotateCcw, Trash2 } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Skeleton } from '@/components/ui/skeleton';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
  type DeletedItem,
  useDeletedItems,
  useDeleteItemsForever,
  useRestoreDeletedItems,
} from '@/lib/hooks/use-items';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { PHOTO_BACKGROUND } from '@/lib/colors';
import { formatShortDate } from '@/lib/utils';
import { daysLeft } from '@/lib/recently-deleted';

const PAGE_SIZE = 60;

export default function RecentlyDeletedPage() {
  const t = useTranslations('wardrobe.recentlyDeleted');
  const tc = useTranslations('common');
  const locale = useLocale();
  const typeLabel = useTypeLabel();
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmForever, setConfirmForever] = useState<string[] | null>(null);
  const { data, isLoading, isError } = useDeletedItems(page, PAGE_SIZE);
  const restore = useRestoreDeletedItems();
  const deleteForever = useDeleteItemsForever();
  const items = data?.items ?? [];
  const days = data?.retention_days ?? 30;
  const busy = restore.isPending || deleteForever.isPending;

  const toggle = (id: string, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const handleRestore = (ids: string[]) =>
    restore.mutate(ids, {
      onSuccess: ({ restored }) => {
        toast.success(t('restored', { count: restored }));
        setSelected(new Set());
      },
      onError: () => toast.error(t('restoreError')),
    });

  const handleDeleteForever = (ids: string[]) =>
    deleteForever.mutate(ids, {
      onSuccess: ({ deleted }) => {
        toast.success(t('deletedForever', { count: deleted }));
        setSelected(new Set());
        setConfirmForever(null);
      },
      onError: () => toast.error(t('deleteForeverError')),
    });

  const name = (item: DeletedItem) => item.name || typeLabel(item.type);

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <Button variant="ghost" size="sm" asChild className="-ml-2">
          <Link href="/dashboard/wardrobe">
            <ArrowLeft className="mr-1 h-4 w-4" />
            {t('back')}
          </Link>
        </Button>
        <h1 className="text-2xl font-bold tracking-tight">{t('title')}</h1>
        <p className="text-sm text-muted-foreground">{t('description', { days })}</p>
      </div>

      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              setSelected(selected.size === items.length ? new Set() : new Set(items.map((i) => i.id)))
            }
          >
            {selected.size === items.length ? t('clearSelection') : t('selectAll')}
          </Button>
          {selected.size > 0 && (
            <>
              <Button size="sm" disabled={busy} onClick={() => handleRestore(Array.from(selected))}>
                <RotateCcw className="mr-1 h-4 w-4" />
                {t('restoreSelected', { count: selected.size })}
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={busy}
                onClick={() => setConfirmForever(Array.from(selected))}
              >
                <Trash2 className="mr-1 h-4 w-4" />
                {t('deleteForeverSelected', { count: selected.size })}
              </Button>
            </>
          )}
        </div>
      )}

      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-20 w-full" />
          ))}
        </div>
      ) : isError ? (
        <p className="text-sm text-destructive">{t('loadError')}</p>
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('empty', { days })}</p>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const left = daysLeft(item.purge_at);
            return (
              <Card key={item.id}>
                <CardContent className="flex items-center gap-3 p-3">
                  <Checkbox
                    checked={selected.has(item.id)}
                    onCheckedChange={(on) => toggle(item.id, on === true)}
                    aria-label={t('select', { name: name(item) })}
                  />
                  <div
                    className="relative h-16 w-16 shrink-0 overflow-hidden rounded"
                    style={{ backgroundColor: PHOTO_BACKGROUND }}
                  >
                    {item.thumbnail_url || item.image_url ? (
                      <Image
                        src={(item.thumbnail_url || item.image_url)!}
                        alt={name(item)}
                        fill
                        className="object-contain"
                        sizes="64px"
                      />
                    ) : null}
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium text-sm">{name(item)}</p>
                    <p className="text-xs text-muted-foreground">
                      {item.deleted_by_name
                        ? t('deletedByOn', {
                            name: item.deleted_by_name,
                            date: formatShortDate(item.deleted_at, locale),
                          })
                        : t('deletedOn', { date: formatShortDate(item.deleted_at, locale) })}
                    </p>
                    {left !== null && (
                      <p className="text-xs text-muted-foreground">{t('daysLeft', { count: left })}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 flex-col gap-1 sm:flex-row">
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => handleRestore([item.id])}>
                      {t('restore')}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive"
                      disabled={busy}
                      onClick={() => setConfirmForever([item.id])}
                    >
                      {t('deleteForever')}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {data && (page > 1 || data.has_more) && (
        <div className="flex items-center justify-between">
          <Button variant="outline" size="sm" disabled={page === 1} onClick={() => setPage(page - 1)}>
            {tc('previous')}
          </Button>
          <Button variant="outline" size="sm" disabled={!data.has_more} onClick={() => setPage(page + 1)}>
            {tc('next')}
          </Button>
        </div>
      )}

      <AlertDialog open={confirmForever !== null} onOpenChange={(open) => !open && setConfirmForever(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('confirmForeverTitle', { count: confirmForever?.length ?? 0 })}</AlertDialogTitle>
            <AlertDialogDescription>{t('confirmForeverDescription')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteForever.isPending}>{tc('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleteForever.isPending}
              onClick={(e) => {
                e.preventDefault();
                if (confirmForever) handleDeleteForever(confirmForever);
              }}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {deleteForever.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
              {t('deleteForever')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
