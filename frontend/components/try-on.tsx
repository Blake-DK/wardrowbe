'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { AlertCircle, Loader2, Shirt, Trash2, Upload, Wand2 } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { ItemPicker } from '@/components/shared/item-picker';
import { ZoomableImage } from '@/components/shared/zoomable-image';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useDescribeError } from '@/lib/errors';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import {
  TRY_ON_ARMS,
  TRY_ON_CATEGORIES,
  type OutfitTryOn,
  type TryOn,
  type TryOnArms,
  type TryOnCategory,
  isRunning,
  tryOnLayers,
  useDeletePickedTryOn,
  useDeleteTryOn,
  usePickedTryOns,
  useStartPickedTryOn,
  useStartTryOn,
  useTryOnAvailable,
  useTryOnDefaults,
  useTryOnPhoto,
  useTryOns,
} from '@/lib/hooks/use-try-on';
import type { Item } from '@/lib/types';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { formatShortDate } from '@/lib/utils';

export function TryOnView({ initialItemId }: { initialItemId?: string | null }) {
  const t = useTranslations('tryOn');
  const available = useTryOnAvailable();

  if (!available) {
    return (
      <div className="space-y-2">
        <h1 className="text-2xl font-bold">{t('title')}</h1>
        <p className="text-muted-foreground">{t('unavailable')}</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('title')}</h1>
        <p className="text-muted-foreground">{t('subtitle')}</p>
      </div>
      <Tabs defaultValue="create">
        <TabsList>
          <TabsTrigger value="create">{t('tabs.create')}</TabsTrigger>
          <TabsTrigger value="history">{t('tabs.history')}</TabsTrigger>
        </TabsList>
        <TabsContent value="create" className="mt-4">
          <CreateTryOn initialItemId={initialItemId ?? null} />
        </TabsContent>
        <TabsContent value="history" className="mt-4">
          <TryOnHistory />
        </TabsContent>
      </Tabs>
    </div>
  );
}

type Source = 'wardrobe' | 'upload';

// A picked wardrobe item. The type of an item opened from the item window is not known here
// until it is picked again; the API checks the layers either way.
interface Picked {
  id: string;
  type: string | null;
  name: string;
}

function CreateTryOn({ initialItemId }: { initialItemId: string | null }) {
  const t = useTranslations('tryOn');
  const typeLabel = useTypeLabel();
  const describeError = useDescribeError();
  const { data: photo, isLoading: photoLoading } = useTryOnPhoto();
  const { data: history } = useTryOns();
  const { data: pickedHistory } = usePickedTryOns();
  const start = useStartTryOn();
  const startPicked = useStartPickedTryOn();
  const [source, setSource] = useState<Source>('wardrobe');
  const [picked, setPicked] = useState<Picked[]>(
    initialItemId ? [{ id: initialItemId, type: null, name: '' }] : []
  );
  const itemIds = useMemo(() => picked.map((p) => p.id), [picked]);
  // Several items go on together, each where its type says; one item keeps the settings below.
  const several = source === 'wardrobe' && itemIds.length > 1;
  const itemId = itemIds.length === 1 ? itemIds[0] : null;
  const [garment, setGarment] = useState<File | null>(null);
  const [category, setCategory] = useState<TryOnCategory>('upper');
  const [arms, setArms] = useState<TryOnArms>('repaint');
  const [latestId, setLatestId] = useState<string | null>(null);
  const [latestPickedId, setLatestPickedId] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const { data: defaults, isFetched: defaultsFetched } = useTryOnDefaults(
    source === 'wardrobe' ? itemId : null
  );

  // A wardrobe item brings its own category and arms setting; the person can still change them.
  useEffect(() => {
    if (defaults) {
      setCategory(defaults.category);
      setArms(defaults.arms);
    }
  }, [defaults]);

  const selectedIds = useMemo(() => new Set(itemIds), [itemIds]);
  const running =
    (history?.some(isRunning) ?? false) || (pickedHistory?.some(isRunning) ?? false);
  const latest = history?.find((row) => row.id === latestId) ?? null;
  const latestPicked = pickedHistory?.find((row) => row.id === latestPickedId) ?? null;
  const shown: TryOn | OutfitTryOn | null = latestPicked ?? latest;
  const notWearable = source === 'wardrobe' && !!itemId && defaultsFetched && defaults === null;
  const ready =
    !!photo &&
    !running &&
    (source === 'wardrobe' ? several || (!!itemId && !notWearable) : !!garment);

  // One item per layer: picking a second top, bottom, sweater or jacket swaps out the first.
  const toggleItem = (item: Item) => {
    if (itemIds.includes(item.id)) {
      setPicked(picked.filter((p) => p.id !== item.id));
      return;
    }
    const name = item.name || typeLabel(item.type);
    const layers = tryOnLayers(item.type);
    const wearable = picked.filter((p) => p.type === null || tryOnLayers(p.type).length > 0);
    if (!layers.length && wearable.length) {
      toast.error(t('garment.notLayer', { item: name }));
      return;
    }
    const swapped = wearable.filter(
      (p) => p.type !== null && tryOnLayers(p.type).some((layer) => layers.includes(layer))
    );
    if (swapped.length) {
      toast(t('garment.replaced', { old: swapped.map((p) => p.name).join(', '), new: name }));
    }
    setPicked([
      ...wearable.filter((p) => !swapped.includes(p)),
      { id: item.id, type: item.type, name },
    ]);
  };

  const generate = async () => {
    try {
      if (several) {
        const row = await startPicked.mutateAsync(itemIds);
        setLatestPickedId(row.id);
        setLatestId(null);
        return;
      }
      const row = await start.mutateAsync(
        source === 'wardrobe'
          ? { itemId: itemId!, category, arms }
          : { garment: garment!, category, arms }
      );
      setLatestId(row.id);
      setLatestPickedId(null);
    } catch (error) {
      toast.error(describeError(error, t('startError')));
    }
  };

  if (photoLoading) {
    return <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />;
  }

  if (!photo) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{t('noPhoto.title')}</CardTitle>
          <CardDescription>{t('noPhoto.description')}</CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild>
            <Link href="/dashboard/settings">{t('noPhoto.action')}</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_1fr]">
      <Card>
        <CardHeader>
          <CardTitle>{t('garment.title')}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Button
              variant={source === 'wardrobe' ? 'default' : 'outline'}
              onClick={() => setSource('wardrobe')}
            >
              <Shirt className="mr-2 h-4 w-4" />
              {t('garment.fromWardrobe')}
            </Button>
            <Button
              variant={source === 'upload' ? 'default' : 'outline'}
              onClick={() => {
                setSource('upload');
                setCategory('upper');
                setArms('repaint');
              }}
            >
              <Upload className="mr-2 h-4 w-4" />
              {t('garment.upload')}
            </Button>
          </div>

          {source === 'wardrobe' ? (
            <div className="space-y-2">
              <p className="text-sm text-muted-foreground">
                {several ? t('garment.several', { count: itemIds.length }) : t('garment.pickHint')}
              </p>
              <ItemPicker
                selectedIds={selectedIds}
                onToggle={toggleItem}
                hideNeedsWash={false}
                heightClass="h-[300px]"
              />
            </div>
          ) : (
            <div className="space-y-2">
              <input
                ref={fileInput}
                type="file"
                accept={ACCEPTED_IMAGE_INPUT}
                className="hidden"
                aria-label={t('garment.upload')}
                onChange={(e) => setGarment(e.target.files?.[0] ?? null)}
              />
              <Button variant="outline" onClick={() => fileInput.current?.click()}>
                {garment ? t('garment.changeFile') : t('garment.chooseFile')}
              </Button>
              {garment && <p className="text-sm text-muted-foreground">{garment.name}</p>}
              <p className="text-sm text-muted-foreground">{t('garment.uploadHint')}</p>
            </div>
          )}

          {notWearable && (
            <p className="flex items-center gap-2 text-sm text-destructive">
              <AlertCircle className="h-4 w-4" />
              {t('garment.notWearable')}
            </p>
          )}

          <div className={several ? 'hidden' : 'grid gap-4 sm:grid-cols-2'}>
            <div className="space-y-2">
              <Label>{t('category.label')}</Label>
              <Select value={category} onValueChange={(v) => setCategory(v as TryOnCategory)}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TRY_ON_CATEGORIES.map((value) => (
                    <SelectItem key={value} value={value}>
                      {t(`category.${value}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>{t('arms.label')}</Label>
              <Select value={arms} onValueChange={(v) => setArms(v as TryOnArms)}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TRY_ON_ARMS.map((value) => (
                    <SelectItem key={value} value={value}>
                      {t(`arms.${value}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <Button
            onClick={generate}
            disabled={!ready || start.isPending || startPicked.isPending}
            className="w-full"
          >
            {start.isPending || startPicked.isPending || running ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Wand2 className="mr-2 h-4 w-4" />
            )}
            {running ? t('generating') : t('generate')}
          </Button>
          {running && (
            <p className="text-sm text-muted-foreground">
              {several || latestPicked ? t('outfit.hint') : t('timeHint')}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('result.title')}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="relative mx-auto aspect-[3/4] w-full max-w-sm overflow-hidden rounded-md border bg-muted">
            {shown?.status === 'completed' && shown.result_url ? (
              <ZoomableImage
                key={shown.result_url}
                src={shown.result_url}
                alt={latestPicked ? t('outfit.alt') : t('result.alt')}
                sizes="(max-width: 1024px) 100vw, 400px"
              />
            ) : shown && isRunning(shown) ? (
              <Loader2 className="absolute inset-0 m-auto h-8 w-8 animate-spin text-muted-foreground" />
            ) : shown?.status === 'failed' ? (
              <p className="absolute inset-0 m-auto h-fit px-4 text-center text-sm text-destructive">
                {t(`errors.${errorKey(shown.error_code)}`)}
              </p>
            ) : (
              <Image
                src={photo.medium_url || photo.image_url}
                alt={t('photo.alt')}
                fill
                className="object-contain opacity-60"
                sizes="(max-width: 1024px) 100vw, 400px"
              />
            )}
          </div>
          {latestPicked && isRunning(latestPicked) && (
            <p className="text-center text-sm text-muted-foreground" role="status">
              {latestPicked.garments
                ? t('outfit.progress', { done: latestPicked.done, total: latestPicked.garments })
                : t('outfit.starting')}
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// The error codes the job records, each with its own message.
export const TRY_ON_ERRORS = ['timedOut', 'missingPhoto', 'busy', 'disabled', 'failed'] as const;

export function errorKey(code: string | null): (typeof TRY_ON_ERRORS)[number] {
  switch (code) {
    case 'TRY_ON_TIMED_OUT':
      return 'timedOut';
    case 'TRY_ON_MISSING_PHOTO':
      return 'missingPhoto';
    case 'TRY_ON_BUSY':
      return 'busy';
    case 'TRY_ON_DISABLED':
      return 'disabled';
    default:
      return 'failed';
  }
}

function TryOnHistory() {
  const t = useTranslations('tryOn');
  const [category, setCategory] = useState<TryOnCategory | 'all'>('all');
  const { data, isLoading } = useTryOns(category);
  const { data: picked } = usePickedTryOns();
  // Items tried on together have no single "where it goes", so they show under All only.
  const rows = useMemo(() => {
    const single = (data ?? []).map((row) => ({ kind: 'single' as const, row }));
    const together =
      category === 'all' ? (picked ?? []).map((row) => ({ kind: 'picked' as const, row })) : [];
    return [...single, ...together].sort((a, b) => b.row.created_at.localeCompare(a.row.created_at));
  }, [data, picked, category]);

  return (
    <div className="space-y-4">
      <div className="w-48">
        <Select value={category} onValueChange={(v) => setCategory(v as TryOnCategory | 'all')}>
          <SelectTrigger aria-label={t('history.filter')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">{t('history.all')}</SelectItem>
            {TRY_ON_CATEGORIES.map((value) => (
              <SelectItem key={value} value={value}>
                {t(`category.${value}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {isLoading ? (
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      ) : !rows.length ? (
        <p className="text-muted-foreground">{t('history.empty')}</p>
      ) : (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {rows.map((entry) =>
            entry.kind === 'single' ? (
              <SingleHistoryCard key={entry.row.id} row={entry.row} />
            ) : (
              <PickedHistoryCard key={entry.row.id} row={entry.row} />
            )
          )}
        </div>
      )}
    </div>
  );
}

function SingleHistoryCard({ row }: { row: TryOn }) {
  const t = useTranslations('tryOn');
  const remove = useDeleteTryOn();
  return (
    <HistoryCard
      row={row}
      label={`${row.item_name || t('history.uploaded')} · ${t(`category.${row.category}`)}`}
      remove={remove}
    />
  );
}

function PickedHistoryCard({ row }: { row: OutfitTryOn }) {
  const remove = useDeletePickedTryOn();
  return <HistoryCard row={row} label={row.item_names.join(', ')} remove={remove} />;
}

function HistoryCard({
  row,
  label,
  remove,
}: {
  row: TryOn | OutfitTryOn;
  label: string;
  remove: { mutateAsync: (id: string) => Promise<unknown>; isPending: boolean };
}) {
  const t = useTranslations('tryOn');
  const locale = useLocale();
  const describeError = useDescribeError();

  const onDelete = async () => {
    try {
      await remove.mutateAsync(row.id);
    } catch (error) {
      toast.error(describeError(error, t('history.deleteError')));
    }
  };

  return (
    <Card className="overflow-hidden">
      <div className="relative aspect-[3/4] bg-muted">
        {row.status === 'completed' && (row.result_medium_url || row.result_url) ? (
          <a href={row.result_url ?? undefined} target="_blank" rel="noreferrer">
            <Image
              src={(row.result_medium_url || row.result_url)!}
              alt={t('result.alt')}
              fill
              className="object-cover"
              sizes="(max-width: 640px) 50vw, 25vw"
            />
          </a>
        ) : isRunning(row) ? (
          <Loader2 className="absolute inset-0 m-auto h-6 w-6 animate-spin text-muted-foreground" />
        ) : (
          <AlertCircle className="absolute inset-0 m-auto h-6 w-6 text-destructive" />
        )}
      </div>
      <CardContent className="space-y-1 p-3 text-sm">
        <p className="font-medium">{t(`status.${row.status}`)}</p>
        <p className="truncate text-muted-foreground" title={label}>
          {label}
        </p>
        <p className="text-muted-foreground">
          {formatShortDate(row.created_at, locale)}
          {row.duration_seconds != null &&
            ` · ${t('history.seconds', { seconds: Math.round(row.duration_seconds) })}`}
        </p>
        {row.status === 'failed' && (
          <p className="text-destructive">{t(`errors.${errorKey(row.error_code)}`)}</p>
        )}
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2"
          onClick={onDelete}
          disabled={remove.isPending || row.status === 'processing'}
        >
          <Trash2 className="mr-2 h-4 w-4" />
          {t('history.delete')}
        </Button>
      </CardContent>
    </Card>
  );
}
