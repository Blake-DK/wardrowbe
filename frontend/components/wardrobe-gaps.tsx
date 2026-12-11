'use client';

import { useState, type ReactNode } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import {
  Camera,
  Check,
  ExternalLink,
  Loader2,
  Plus,
  RotateCcw,
  Search,
  ShoppingBag,
  Sparkles,
  X,
} from 'lucide-react';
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
import { SHOPPING_LIST_ROUTE } from '@/lib/nav';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import { useReadLabel, type LabelFields } from '@/lib/hooks/use-photo-matching';
import { useAiTextEnabled, usePhotoSearchEnabled } from '@/lib/hooks/use-features';
import { useAnalyticsInsightText } from '@/lib/hooks/use-insight-text';
import { useOccasionLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';
import {
  type GapItem,
  type GapRow,
  type ShopProduct,
  type StaplesSet,
  type StapleRow,
  type Want,
  type WantStatus,
  type WardrobeGaps,
  type WardrobeIdea,
  useAddWant,
  useChooseProduct,
  useClearProducts,
  useFindProducts,
  useRemoveWant,
  useSetStaplesSet,
  useSetWantStatus,
  useWardrobeGaps,
  useWardrobeIdeas,
} from '@/lib/hooks/use-wardrobe-gaps';

const SETS: StaplesSet[] = ['menswear', 'womenswear', 'mixed'];
const BOUGHT_SHOWN = 10;

// What the tag says, for the shop search: the article number first, so it finds that product.
function tagNotes(read: LabelFields): string | null {
  const lines = [
    read.article_number && `Article number: ${read.article_number}`,
    read.colour && `Colour on the tag: ${read.colour}`,
    read.size && `Size: ${read.size}`,
    read.material && `Material: ${read.material}`,
    read.shop && `Seen in: ${read.shop}`,
    read.barcode && `Barcode (EAN/UPC): ${read.barcode}`,
    // The shop search opens this page first (TAG_PAGE_PREFIX in the backend).
    read.product_url &&
      read.product_url.length <= 500 &&
      `Product page from the tag's QR code: ${read.product_url}`,
  ];
  return lines.filter(Boolean).join('\n') || null;
}

// In a shop: one photo of a tag puts the piece on the list and starts a search for it online.
function ScanTag() {
  const t = useTranslations('wardrobe.gaps');
  const onError = useOnError();
  const readLabel = useReadLabel();
  const addWant = useAddWant();
  const find = useFindProducts();
  const busy = readLabel.isPending || addWant.isPending;

  const scan = async (file: File) => {
    let read: LabelFields;
    try {
      read = await readLabel.mutateAsync(file);
    } catch {
      toast.error(t('scanFailed'));
      return;
    }
    const title = [read.brand, read.product_name].filter(Boolean).join(' ').slice(0, 120);
    if (!title && !read.article_number) {
      toast.error(t('scanFailed'));
      return;
    }
    addWant.mutate(
      {
        title: title || read.article_number || '',
        type: read.item_type,
        color: read.primary_color,
        notes: tagNotes(read),
      },
      {
        onSuccess: (want) => {
          toast.success(t('scanAdded', { title: want.title }));
          find.mutate(want.id);
        },
        onError,
      }
    );
  };

  return (
    <div className="space-y-1">
      <div className="relative">
        <Button type="button" className="h-12 w-full text-base" disabled={busy}>
          {busy ? (
            <Loader2 className="mr-2 h-5 w-5 animate-spin" />
          ) : (
            <Camera className="mr-2 h-5 w-5" />
          )}
          {busy ? t('scanReading') : t('scanTag')}
        </Button>
        {!busy && (
          <input
            type="file"
            accept={ACCEPTED_IMAGE_INPUT}
            aria-label={t('scanTag')}
            className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = '';
              if (file) scan(file);
            }}
          />
        )}
      </div>
      <p className="text-sm text-muted-foreground">{t('scanHint')}</p>
    </div>
  );
}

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

function ProductPhoto({ product, size }: { product: ShopProduct; size: number }) {
  if (!product.thumbnail_url) return null;
  return (
    <div className="relative shrink-0 overflow-hidden rounded bg-tile" style={{ height: size, width: size }}>
      <Image
        src={product.thumbnail_url}
        alt={product.name}
        fill
        className="object-contain"
        sizes={`${size}px`}
      />
    </div>
  );
}

// Opens the product's page in the shop, where the owner buys it.
function BuyButton({ product, big = false }: { product: ShopProduct; big?: boolean }) {
  const t = useTranslations('wardrobe.gaps.shop');
  return (
    <Button
      asChild
      size={big ? 'lg' : 'sm'}
      variant={big ? 'default' : 'outline'}
      className={big ? 'w-full' : undefined}
    >
      <a href={product.url} target="_blank" rel="noopener noreferrer">
        <ShoppingBag className="h-4 w-4 mr-1" />
        <span className="truncate">{t('buy', { shop: product.shop })}</span>
        <ExternalLink className="h-3 w-3 ml-1 shrink-0" />
      </a>
    </Button>
  );
}

function ProductSummary({ product }: { product: ShopProduct }) {
  return (
    <div className="min-w-0 space-y-1">
      <p className="text-sm font-medium line-clamp-2 break-words">{product.name}</p>
      {product.price && <p className="text-sm text-muted-foreground">{product.price}</p>}
    </div>
  );
}

function FoundProducts({ want }: { want: Want }) {
  const t = useTranslations('wardrobe.gaps.shop');
  const onError = useOnError();
  const choose = useChooseProduct();
  const clear = useClearProducts();
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">{t('pick')}</p>
      <ul className="grid gap-2 sm:grid-cols-3">
        {want.search_results.map((product, index) => (
          <li key={product.url} className="flex flex-col gap-2 rounded-md border p-2">
            <div className="flex gap-2 sm:flex-col">
              <ProductPhoto product={product} size={96} />
              <ProductSummary product={product} />
            </div>
            {product.reason && <p className="text-xs text-muted-foreground">{product.reason}</p>}
            <div className="mt-auto grid gap-2">
              <BuyButton product={product} />
              <Button
                size="sm"
                disabled={choose.isPending}
                onClick={() => choose.mutate({ id: want.id, index }, { onError })}
              >
                <Check className="h-4 w-4 mr-1" />
                {t('choose')}
              </Button>
            </div>
          </li>
        ))}
      </ul>
      <Button
        variant="outline"
        className="w-full"
        disabled={clear.isPending}
        onClick={() => clear.mutate(want.id, { onError })}
      >
        {t('noneOfThese')}
      </Button>
    </div>
  );
}

function WantEntry({ want, label }: { want: Want; label: string }) {
  const t = useTranslations('wardrobe.gaps');
  const onError = useOnError();
  const canSearch = usePhotoSearchEnabled();
  const setStatus = useSetWantStatus();
  const removeWant = useRemoveWant();
  const find = useFindProducts();
  const searching = want.search_status === 'searching';

  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 break-words">
          <span>{label}</span>
          {want.product?.price && (
            <span className="ml-2 font-medium text-muted-foreground">{want.product.price}</span>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap gap-1">
          {canSearch && (
            <Button
              size="sm"
              variant="outline"
              disabled={searching || find.isPending}
              onClick={() => find.mutate(want.id, { onError })}
            >
              {searching ? (
                <Loader2 className="h-4 w-4 mr-1 animate-spin" />
              ) : (
                <Search className="h-4 w-4 mr-1" />
              )}
              {want.product ? t('shop.findAnother') : t('shop.find')}
            </Button>
          )}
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
      </div>
      {want.product && (
        <div className="space-y-2 rounded-md bg-muted/50 p-2">
          <p className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
            <Check className="h-3 w-3" />
            {t('shop.kept')}
          </p>
          <div className="flex items-center gap-3">
            <ProductPhoto product={want.product} size={48} />
            <ProductSummary product={want.product} />
          </div>
          <BuyButton product={want.product} big />
        </div>
      )}
      {searching && <p className="text-sm text-muted-foreground">{t('shop.searching')}</p>}
      {want.search_status === 'failed' && (
        <p className="text-sm text-muted-foreground">{t('shop.nothing')}</p>
      )}
      {want.search_status === 'found' && <FoundProducts want={want} />}
    </li>
  );
}

function Ideas() {
  const t = useTranslations('wardrobe.gaps.ideas');
  const onError = useOnError();
  const ideas = useWardrobeIdeas();
  const addWant = useAddWant();
  const [handled, setHandled] = useState<string[]>([]);
  const shown = (ideas.data?.ideas ?? []).filter((idea) => !handled.includes(idea.title));
  const settle = (idea: WardrobeIdea, status: WantStatus) =>
    addWant.mutate(
      { title: idea.title, type: idea.type, color: idea.color, notes: idea.reason, status },
      {
        onSuccess: () => {
          setHandled((prev) => [...prev, idea.title]);
          if (status === 'wanted') toast.success(t('added'));
        },
        onError,
      }
    );

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 space-y-0">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Sparkles className="h-5 w-5" />
            {t('title')}
          </CardTitle>
          <CardDescription>{t('description')}</CardDescription>
        </div>
        <Button
          size="sm"
          variant="outline"
          disabled={ideas.isPending}
          onClick={() => {
            setHandled([]);
            ideas.mutate(undefined, { onError });
          }}
        >
          {ideas.isPending ? (
            <Loader2 className="h-4 w-4 mr-1 animate-spin" />
          ) : (
            <Sparkles className="h-4 w-4 mr-1" />
          )}
          {ideas.data ? t('again') : t('get')}
        </Button>
      </CardHeader>
      {(ideas.isPending || ideas.data) && (
        <CardContent>
          {ideas.isPending ? (
            <p className="text-sm text-muted-foreground">{t('thinking')}</p>
          ) : shown.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('none')}</p>
          ) : (
            <ul className="divide-y">
              {shown.map((idea) => (
                <li
                  key={idea.title}
                  className="flex flex-col gap-2 py-2 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0">
                    <p className="font-medium break-words">{idea.title}</p>
                    {idea.reason && (
                      <p className="text-sm text-muted-foreground">{idea.reason}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <Button
                      size="sm"
                      disabled={addWant.isPending}
                      onClick={() => settle(idea, 'wanted')}
                    >
                      <Plus className="h-4 w-4 mr-1" />
                      {t('addToList')}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={addWant.isPending}
                      onClick={() => settle(idea, 'dismissed')}
                    >
                      {t('notForMe')}
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      )}
    </Card>
  );
}

function ShoppingList({ wants }: { wants: Want[] }) {
  const t = useTranslations('wardrobe.gaps');
  const stapleName = useStapleName();
  const onError = useOnError();
  const addWant = useAddWant();
  const setStatus = useSetWantStatus();
  const canScan = usePhotoSearchEnabled();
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
      <CardContent className="space-y-4 pt-6">
        {canScan && <ScanTag />}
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
              <WantEntry key={want.id} want={want} label={label(want)} />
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

// Wardrobe gaps and the Shopping list are two pages over the same data.
function GapsDataPage({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description: string;
  action?: ReactNode;
  children: (data: WardrobeGaps) => ReactNode;
}) {
  const t = useTranslations('wardrobe.gaps');
  const { data, isLoading, isError } = useWardrobeGaps();

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">{title}</h1>
          <p className="text-muted-foreground">{description}</p>
        </div>
        {action}
      </div>
      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : isError || !data ? (
        <p className="text-destructive">{t('failed')}</p>
      ) : (
        children(data)
      )}
    </div>
  );
}

export function ShoppingListView() {
  const t = useTranslations('wardrobe.gaps');
  return (
    <GapsDataPage title={t('listTitle')} description={t('listDescription')}>
      {(data) => <ShoppingList wants={data.wants} />}
    </GapsDataPage>
  );
}

export function WardrobeGapsView() {
  const t = useTranslations('wardrobe.gaps');
  const ideasEnabled = useAiTextEnabled();

  return (
    <GapsDataPage
      title={t('title')}
      description={t('description')}
      action={
        <Button asChild variant="outline">
          <Link href={SHOPPING_LIST_ROUTE}>
            <ShoppingBag className="h-4 w-4 mr-1" />
            {t('openList')}
          </Link>
        </Button>
      }
    >
      {(data) => (
        <>
          <Staples data={data} />
          <Gaps gaps={data.gaps} />
          {ideasEnabled && <Ideas />}
        </>
      )}
    </GapsDataPage>
  );
}
