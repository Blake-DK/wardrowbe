'use client';

import { useState } from 'react';
import Image from 'next/image';
import { Check, Plus, RotateCcw, ShoppingBag, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { useDescribeError } from '@/lib/errors';
import { useAnalyticsInsightText } from '@/lib/hooks/use-insight-text';
import { useOccasionLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';
import {
  type GapItem,
  type GapRow,
  type StaplesSet,
  type StapleRow,
  type Want,
  type WantStatus,
  type WardrobeGaps,
  useAddWant,
  useRemoveWant,
  useSetStaplesSet,
  useSetWantStatus,
  useWardrobeGaps,
} from '@/lib/hooks/use-wardrobe-gaps';

const SETS: StaplesSet[] = ['menswear', 'womenswear', 'mixed'];
const BOUGHT_SHOWN = 10;

function useStapleName() {
  const t = useTranslations('wardrobe.gaps.staple');
  return (key: string) => (t.has(key) ? t(key) : key);
}

function useOnError() {
  const describeError = useDescribeError();
  return (error: unknown) => toast.error(describeError(error));
}

function Thumb({ item }: { item: GapItem }) {
  const typeLabel = useTypeLabel();
  if (!item.thumbnail_url) return null;
  return (
    <div className="relative h-10 w-10 shrink-0 overflow-hidden rounded">
      <Image
        src={item.thumbnail_url}
        alt={item.name || typeLabel(item.type)}
        fill
        className="object-cover"
        sizes="40px"
      />
    </div>
  );
}

function ShoppingList({ wants }: { wants: Want[] }) {
  const t = useTranslations('wardrobe.gaps');
  const stapleName = useStapleName();
  const onError = useOnError();
  const addWant = useAddWant();
  const setStatus = useSetWantStatus();
  const removeWant = useRemoveWant();
  const [title, setTitle] = useState('');

  const wanted = wants.filter((w) => w.status === 'wanted');
  const bought = wants
    .filter((w) => w.status === 'bought')
    .sort((a, b) => (b.bought_at ?? '').localeCompare(a.bought_at ?? ''))
    .slice(0, BOUGHT_SHOWN);
  const label = (want: Want) => (want.staple_key ? stapleName(want.staple_key) : want.title);

  const add = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return;
    addWant.mutate({ title: trimmed }, { onSuccess: () => setTitle(''), onError });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ShoppingBag className="h-5 w-5" />
          {t('listTitle')}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <form onSubmit={add} className="flex gap-2">
          <Input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={t('addPlaceholder')}
            maxLength={120}
            aria-label={t('addPlaceholder')}
          />
          <Button type="submit" disabled={!title.trim() || addWant.isPending}>
            <Plus className="h-4 w-4 mr-1" />
            {t('add')}
          </Button>
        </form>
        {wanted.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('listEmpty')}</p>
        ) : (
          <ul className="divide-y">
            {wanted.map((want) => (
              <li key={want.id} className="flex items-center justify-between gap-2 py-2">
                <span className="min-w-0 break-words">{label(want)}</span>
                <div className="flex shrink-0 gap-1">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setStatus.mutate({ id: want.id, status: 'bought' }, { onError })}
                  >
                    <Check className="h-4 w-4 mr-1" />
                    {t('markBought')}
                  </Button>
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label={t('remove')}
                    title={t('remove')}
                    onClick={() => removeWant.mutate(want.id, { onError })}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {bought.length > 0 && (
          <div>
            <h3 className="text-sm font-medium text-muted-foreground mb-1">{t('boughtTitle')}</h3>
            <ul>
              {bought.map((want) => (
                <li key={want.id} className="flex items-center justify-between gap-2 py-1">
                  <span className="min-w-0 break-words text-sm text-muted-foreground line-through">
                    {label(want)}
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setStatus.mutate({ id: want.id, status: 'wanted' }, { onError })}
                  >
                    <RotateCcw className="h-4 w-4 mr-1" />
                    {t('undo')}
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function StapleState({ row }: { row: StapleRow }) {
  const t = useTranslations('wardrobe.gaps');
  const onError = useOnError();
  const addWant = useAddWant();
  const removeWant = useRemoveWant();
  const choose = (status: WantStatus) =>
    addWant.mutate({ staple_key: row.key, status }, { onError });
  const undo = () => row.want_id && removeWant.mutate(row.want_id, { onError });

  if (row.item) {
    return (
      <div className="flex items-center gap-2">
        <Thumb item={row.item} />
        <Badge variant="secondary">{t('have')}</Badge>
      </div>
    );
  }
  if (row.want_status === 'wanted' || row.want_status === 'bought') {
    return <Badge>{row.want_status === 'wanted' ? t('onList') : t('boughtBadge')}</Badge>;
  }
  if (row.want_status === 'owned') {
    return (
      <div className="flex items-center gap-1">
        <Badge variant="secondary">{t('haveMarked')}</Badge>
        <Button size="sm" variant="ghost" onClick={undo}>
          {t('undo')}
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap gap-1">
      <Button size="sm" onClick={() => choose('wanted')} disabled={addWant.isPending}>
        <Plus className="h-4 w-4 mr-1" />
        {t('addToList')}
      </Button>
      <Button size="sm" variant="outline" onClick={() => choose('owned')} disabled={addWant.isPending}>
        {t('alreadyHave')}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => choose('dismissed')} disabled={addWant.isPending}>
        {t('notForMe')}
      </Button>
    </div>
  );
}

function Staples({ data }: { data: WardrobeGaps }) {
  const t = useTranslations('wardrobe.gaps');
  const stapleName = useStapleName();
  const onError = useOnError();
  const setStaplesSet = useSetStaplesSet();
  const removeWant = useRemoveWant();

  const shown = data.staples.filter((row) => row.want_status !== 'dismissed' || row.item);
  const hidden = data.staples.filter((row) => row.want_status === 'dismissed' && !row.item);
  const have = shown.filter((row) => row.item || row.want_status === 'owned').length;
  // Missing staples first, so the ones to act on are at the top.
  const ordered = [...shown].sort(
    (a, b) => Number(Boolean(a.item || a.want_status)) - Number(Boolean(b.item || b.want_status))
  );

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
        <div>
          <CardTitle>{t('staplesTitle')}</CardTitle>
          <CardDescription>
            {t('staplesDescription')} {t('staplesCount', { have, total: shown.length })}
          </CardDescription>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Select
            value={data.staples_set}
            onValueChange={(value) => setStaplesSet.mutate(value as StaplesSet, { onError })}
          >
            <SelectTrigger className="w-40" aria-label={t('staplesSet')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SETS.map((set) => (
                <SelectItem key={set} value={set}>
                  {t(`sets.${set}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {data.staples_set_guessed && (
            <span className="text-xs text-muted-foreground">{t('guessed')}</span>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="divide-y">
          {ordered.map((row) => (
            <li
              key={row.key}
              className="flex flex-col gap-2 py-2 sm:flex-row sm:items-center sm:justify-between"
            >
              <span className="font-medium">{stapleName(row.key)}</span>
              <StapleState row={row} />
            </li>
          ))}
        </ul>
        {hidden.length > 0 && (
          <div>
            <h3 className="text-sm font-medium text-muted-foreground mb-1">{t('hiddenTitle')}</h3>
            <ul>
              {hidden.map((row) => (
                <li key={row.key} className="flex items-center justify-between gap-2 py-1">
                  <span className="text-sm text-muted-foreground">{stapleName(row.key)}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => row.want_id && removeWant.mutate(row.want_id, { onError })}
                  >
                    {t('showAgain')}
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function useGapText() {
  const t = useTranslations('wardrobe.gaps.gap');
  const tSeason = useTranslations('constants.seasons');
  const occasionLabel = useOccasionLabel();
  const insightText = useAnalyticsInsightText();
  return (gap: GapRow): string | null => {
    const { params } = gap;
    switch (gap.key) {
      case 'noSeasonPiece':
        return t(params.part === 'tops' ? 'noSeasonTops' : 'noSeasonBottoms', {
          season: tSeason(String(params.season)),
        });
      case 'fewForOccasion':
        return t('fewForOccasion', {
          count: Number(params.count),
          occasion: occasionLabel(String(params.occasion)),
        });
      case 'wearingOut':
        return t('wearingOut', { count: Number(params.count) });
      default:
        return insightText({ key: gap.key, params: gap.params });
    }
  };
}

function Gaps({ gaps }: { gaps: GapRow[] }) {
  const t = useTranslations('wardrobe.gaps');
  const gapText = useGapText();
  const rows = gaps
    .map((gap) => ({ gap, text: gapText(gap) }))
    .filter((row): row is { gap: GapRow; text: string } => row.text !== null);

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('gapsTitle')}</CardTitle>
      </CardHeader>
      <CardContent>
        {rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('gapsEmpty')}</p>
        ) : (
          <ul className="space-y-3">
            {rows.map(({ gap, text }) => (
              <li key={`${gap.key}-${Object.values(gap.params).join('-')}`}>
                <p>{text}</p>
                {gap.items.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-3">
                    {gap.items.map((item) => (
                      <div key={item.id} className="flex items-center gap-2 text-sm">
                        <Thumb item={item} />
                        <span className="text-muted-foreground">
                          {t('wornTimes', { count: item.wear_count })}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function WardrobeGapsView() {
  const t = useTranslations('wardrobe.gaps');
  const { data, isLoading, isError } = useWardrobeGaps();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('title')}</h1>
        <p className="text-muted-foreground">{t('description')}</p>
      </div>
      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : isError || !data ? (
        <p className="text-destructive">{t('failed')}</p>
      ) : (
        <>
          <ShoppingList wants={data.wants} />
          <Staples data={data} />
          <Gaps gaps={data.gaps} />
        </>
      )}
    </div>
  );
}
