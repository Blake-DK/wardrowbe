'use client';

import { useEffect, useState } from 'react';
import Image from 'next/image';
import { ChevronLeft, ChevronRight, ExternalLink, Loader2, Receipt, Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { ReceiptScan } from '@/components/receipt-scan';
import { Skeleton } from '@/components/ui/skeleton';
import { Textarea } from '@/components/ui/textarea';
import { useDescribeError } from '@/lib/errors';
import { useLightbox } from '@/lib/lightbox-context';
import { usePhotoSearchEnabled } from '@/lib/hooks/use-features';
import { useAcceptPhotoSuggestion, useDeclinePhotoSuggestion } from '@/lib/hooks/use-items';
import {
  useChooseOption,
  useKeepSwap,
  useNoneOfThese,
  usePhotoMatchingSection,
  usePhotoMatchingSummary,
  useSearchAgain,
  useUndoSwap,
} from '@/lib/hooks/use-photo-matching';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import { shopForBrand } from '@/lib/shop-match';
import type {
  MatchedPhoto,
  MatchingItem,
  MatchingSection,
  NotFoundRow,
  PhotoView,
  SwappedRow,
  WaitingRow,
} from '@/lib/types';

const SECTIONS: MatchingSection[] = ['swapped', 'waiting', 'not-found'];

function siteName(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return null;
  }
}

function useViewLabel() {
  const t = useTranslations('wardrobe.itemDetail.photoSuggestion');
  const labels: Record<PhotoView, string> = {
    front: t('views.front'),
    back: t('views.back'),
    side: t('views.side'),
    detail: t('views.detail'),
    worn_front: t('views.worn_front'),
    worn_back: t('views.worn_back'),
  };
  return (view: PhotoView) => labels[view] ?? labels['detail'];
}

function Thumb({
  src,
  alt,
  caption,
  onOpen,
}: {
  src: string | null;
  alt: string;
  caption: string;
  onOpen: () => void;
}) {
  const t = useTranslations('wardrobe.photoMatching');
  return (
    <li className="flex-shrink-0 w-20 space-y-1">
      <button
        type="button"
        onClick={onOpen}
        disabled={!src}
        aria-label={`${t('viewLarger')}: ${caption}`}
        className="relative block w-full aspect-square rounded-md overflow-hidden bg-muted cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {src && <Image src={src} alt={alt} fill className="object-cover" sizes="80px" />}
      </button>
      <p className="text-[11px] text-muted-foreground text-center truncate">{caption}</p>
    </li>
  );
}

function ItemHeading({ item }: { item: MatchingItem }) {
  const typeLabel = useTypeLabel();
  return (
    <div className="min-w-0">
      <p className="font-medium truncate">{item.name || typeLabel(item.type)}</p>
      <p className="text-xs text-muted-foreground truncate">{typeLabel(item.type)}</p>
    </div>
  );
}

function SourceLink({ url }: { url: string | null }) {
  const t = useTranslations('wardrobe.photoMatching');
  const site = siteName(url);
  if (!url || !site) return null;
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 text-xs text-primary hover:underline break-all"
    >
      <ExternalLink className="h-3 w-3 flex-shrink-0" />
      {t('viewSource', { site })}
    </a>
  );
}

function FoundStrip({
  first,
  firstFull,
  firstCaption,
  photos,
}: {
  first: string | null;
  firstFull: string | null;
  firstCaption: string;
  photos: MatchedPhoto[];
}) {
  const t = useTranslations('wardrobe.itemDetail.photoSuggestion');
  const viewLabel = useViewLabel();
  const lightbox = useLightbox();
  // Full-size images for the viewer, in strip order, so it can swipe through them all.
  const slides = [
    { uri: firstFull || first || '', itemName: firstCaption },
    ...photos.map((photo) => ({
      uri: photo.image_url || photo.medium_url || photo.thumbnail_url || '',
      itemName: viewLabel(photo.view),
    })),
  ];
  const openAt = (index: number) => {
    const usable = slides.filter((slide) => slide.uri);
    const target = usable.indexOf(slides[index]);
    if (target >= 0) lightbox.open(usable, target);
  };
  return (
    <ul className="flex gap-2 overflow-x-auto pb-1" data-testid="matching-strip">
      <Thumb src={first} alt={firstCaption} caption={firstCaption} onOpen={() => openAt(0)} />
      {photos.map((photo, i) => (
        <Thumb
          key={photo.id}
          src={photo.thumbnail_url || photo.medium_url || photo.image_url}
          alt={t('foundAlt', { view: viewLabel(photo.view) })}
          caption={viewLabel(photo.view)}
          onOpen={() => openAt(i + 1)}
        />
      ))}
    </ul>
  );
}

function SwappedCard({ row }: { row: SwappedRow }) {
  const t = useTranslations('wardrobe.photoMatching');
  const describeError = useDescribeError();
  const keep = useKeepSwap();
  const undo = useUndoSwap();
  const busy = keep.isPending || undo.isPending;
  return (
    <Card data-testid="swapped-row">
      <CardContent className="p-4 space-y-3">
        <ItemHeading item={row.item} />
        {row.product_name && (
          <p className="text-xs text-muted-foreground truncate">{row.product_name}</p>
        )}
        <FoundStrip
          first={row.original?.thumbnail_url ?? row.original?.image_url ?? null}
          firstFull={row.original?.image_url ?? row.original?.medium_url ?? null}
          firstCaption={t('yours')}
          photos={row.photos}
        />
        <SourceLink url={row.source_url} />
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            disabled={busy}
            onClick={() =>
              keep.mutate(row.suggestion_id, {
                onSuccess: () => toast.success(t('swapped.kept')),
                onError: (error) => toast.error(describeError(error, t('swapped.keepError'))),
              })
            }
          >
            {keep.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {t('swapped.keep')}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() =>
              undo.mutate(row.suggestion_id, {
                onSuccess: () => toast.success(t('swapped.undone')),
                onError: (error) => toast.error(describeError(error, t('swapped.undoError'))),
              })
            }
          >
            {undo.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {t('swapped.undo')}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function OptionsCard({ row }: { row: WaitingRow }) {
  const t = useTranslations('wardrobe.photoMatching');
  const describeError = useDescribeError();
  const lightbox = useLightbox();
  const choose = useChooseOption();
  const none = useNoneOfThese();
  const busy = choose.isPending || none.isPending;
  const yours = row.item.image_url ?? row.item.medium_url ?? row.item.thumbnail_url;
  const nameOf = (photo: MatchedPhoto, index: number) =>
    photo.product_name || t('waiting.options.option', { number: index + 1 });
  // Your photo first, then every option, so the viewer can swipe between them to compare.
  const slides = [
    { uri: yours || '', itemName: t('yours') },
    ...row.photos.map((photo, i) => ({
      uri: photo.image_url || photo.medium_url || photo.thumbnail_url || '',
      itemName: nameOf(photo, i),
    })),
  ];
  const openAt = (index: number) => {
    const usable = slides.filter((slide) => slide.uri);
    const target = usable.indexOf(slides[index]);
    if (target >= 0) lightbox.open(usable, target);
  };
  return (
    <Card data-testid="options-row">
      <CardContent className="p-4 space-y-3">
        <ItemHeading item={row.item} />
        <p className="text-sm">{t('waiting.options.prompt')}</p>
        <ul className="flex gap-2 overflow-x-auto pb-1">
          <Thumb
            src={row.item.thumbnail_url ?? row.item.image_url}
            alt={t('yours')}
            caption={t('yours')}
            onOpen={() => openAt(0)}
          />
        </ul>
        <ul className="grid grid-cols-2 sm:grid-cols-3 gap-3">
          {row.photos.map((photo, i) => {
            const name = nameOf(photo, i);
            const src = photo.medium_url || photo.thumbnail_url || photo.image_url;
            return (
              <li key={photo.id} className="space-y-1.5" data-testid="option">
                <button
                  type="button"
                  onClick={() => openAt(i + 1)}
                  disabled={!src}
                  aria-label={`${t('viewLarger')}: ${name}`}
                  className="relative block w-full aspect-square rounded-md overflow-hidden bg-muted cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {src && (
                    <Image
                      src={src}
                      alt={name}
                      fill
                      className="object-cover"
                      sizes="(min-width: 640px) 160px, 45vw"
                    />
                  )}
                </button>
                <p className="text-xs line-clamp-2">{name}</p>
                <SourceLink url={photo.source_url ?? null} />
                <Button
                  size="sm"
                  className="w-full"
                  disabled={busy}
                  aria-label={`${t('waiting.options.choose')}: ${name}`}
                  onClick={() =>
                    choose.mutate(
                      { suggestionId: row.suggestion_id, photoId: photo.id },
                      {
                        onSuccess: () => toast.success(t('waiting.options.chosen')),
                        onError: (error) =>
                          toast.error(describeError(error, t('waiting.options.chooseError'))),
                      }
                    )
                  }
                >
                  {choose.isPending && choose.variables?.photoId === photo.id && (
                    <Loader2 className="h-4 w-4 mr-1 animate-spin" />
                  )}
                  {t('waiting.options.choose')}
                </Button>
              </li>
            );
          })}
        </ul>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() =>
            none.mutate(row.suggestion_id, {
              onSuccess: () => toast.success(t('waiting.options.noneDone')),
              onError: (error) => toast.error(describeError(error, t('waiting.options.noneError'))),
            })
          }
        >
          {none.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
          {t('waiting.options.none')}
        </Button>
      </CardContent>
    </Card>
  );
}

function WaitingCard({ row }: { row: WaitingRow }) {
  const t = useTranslations('wardrobe.photoMatching');
  const ts = useTranslations('wardrobe.itemDetail.photoSuggestion');
  const describeError = useDescribeError();
  const accept = useAcceptPhotoSuggestion();
  const decline = useDeclinePhotoSuggestion();
  const busy = accept.isPending || decline.isPending;
  const count = row.photos.length;
  return (
    <Card data-testid="waiting-row">
      <CardContent className="p-4 space-y-3">
        <ItemHeading item={row.item} />
        {row.product_name && (
          <p className="text-xs text-muted-foreground truncate">{row.product_name}</p>
        )}
        <FoundStrip
          first={row.item.thumbnail_url ?? row.item.image_url}
          firstFull={row.item.image_url ?? row.item.medium_url ?? null}
          firstCaption={t('yours')}
          photos={row.photos}
        />
        <SourceLink url={row.source_url} />
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            disabled={busy}
            onClick={() =>
              accept.mutate(row.item.id, {
                onSuccess: () => toast.success(ts('accepted', { count })),
                onError: (error) => toast.error(describeError(error, ts('acceptError'))),
              })
            }
          >
            {accept.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {ts('accept', { count })}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() =>
              decline.mutate(row.item.id, {
                onSuccess: () => toast.success(ts('declined')),
                onError: (error) => toast.error(describeError(error, ts('declineError'))),
              })
            }
          >
            {decline.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {ts('decline')}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

interface SearchDraft {
  brand: string;
  shop: string;
  productName: string;
  productUrl: string;
  notes: string;
}

// What the owner typed but has not sent yet, kept per item in this browser so moving to another
// item, a reload or a restart does not lose it. Sent details are kept by the server.
const DRAFT_KEY = 'photo-matching-draft:';

function readDraft(itemId: string): SearchDraft | null {
  try {
    const raw = window.localStorage.getItem(DRAFT_KEY + itemId);
    return raw ? (JSON.parse(raw) as SearchDraft) : null;
  } catch {
    return null;
  }
}

function writeDraft(itemId: string, draft: SearchDraft | null) {
  try {
    if (draft) window.localStorage.setItem(DRAFT_KEY + itemId, JSON.stringify(draft));
    else window.localStorage.removeItem(DRAFT_KEY + itemId);
  } catch {
    // Storage blocked or full: the form still works, it just is not remembered.
  }
}

function NotFoundCard({ row }: { row: NotFoundRow }) {
  const lightbox = useLightbox();
  const t = useTranslations('wardrobe.photoMatching');
  const describeError = useDescribeError();
  const search = useSearchAgain();
  const [draft] = useState(() => readDraft(row.item.id));
  const [open, setOpen] = useState(draft !== null);
  const [brand, setBrand] = useState(draft?.brand ?? row.hint?.brand ?? '');
  const [shop, setShop] = useState(draft?.shop ?? row.hint?.shop ?? '');
  const [productName, setProductName] = useState(
    draft?.productName ?? row.hint?.product_name ?? ''
  );
  const [productUrl, setProductUrl] = useState(draft?.productUrl ?? row.hint?.product_url ?? '');
  const [notes, setNotes] = useState(draft?.notes ?? row.hint?.notes ?? '');
  const [edited, setEdited] = useState(draft !== null);
  useEffect(() => {
    if (edited) writeDraft(row.item.id, { brand, shop, productName, productUrl, notes });
  }, [edited, row.item.id, brand, shop, productName, productUrl, notes]);
  const [label, setLabel] = useState<File | null>(null);
  // The shop filled in from the brand; anything the owner typed there is never replaced.
  const [filledShop, setFilledShop] = useState<string | null>(null);
  const { data: summary } = usePhotoMatchingSummary(true);
  const shopSites = summary?.shop_sites ?? [];
  const changeBrand = (value: string) => {
    setEdited(true);
    setBrand(value);
    if (shop && shop !== filledShop) return;
    const match = shopForBrand(value, shopSites);
    setShop(match ?? '');
    setFilledShop(match);
  };
  const searching = row.state === 'searching';
  const stateLabel = {
    failed: t('notFound.state.failed'),
    declined: t('notFound.state.declined'),
    not_searched: t('notFound.state.notSearched'),
    searching: t('notFound.state.searching'),
  }[row.state];
  const fieldId = (name: string) => `${row.item.id}-${name}`;

  return (
    <Card data-testid="not-found-row">
      <CardContent className="p-4 space-y-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            disabled={!(row.item.image_url || row.item.thumbnail_url)}
            onClick={() =>
              lightbox.open(
                [{ uri: (row.item.image_url || row.item.medium_url || row.item.thumbnail_url) as string, itemName: row.item.name || t('yours') }],
                0,
              )
            }
            aria-label={`${t('viewLarger')}: ${row.item.name || t('yours')}`}
            className="relative h-28 w-28 sm:h-36 sm:w-36 flex-shrink-0 rounded-md overflow-hidden bg-muted cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {(row.item.thumbnail_url || row.item.image_url) && (
              <Image
                src={(row.item.thumbnail_url || row.item.image_url) as string}
                alt={row.item.name || t('yours')}
                fill
                className="object-cover"
                sizes="144px"
              />
            )}
          </button>
          <ItemHeading item={row.item} />
          <Badge variant={searching ? 'default' : 'secondary'} className="ml-auto flex-shrink-0">
            {searching && <Loader2 className="h-3 w-3 mr-1 animate-spin" />}
            {stateLabel}
          </Badge>
        </div>
        {!open ? (
          <Button
            size="sm"
            variant="outline"
            disabled={searching}
            onClick={() => setOpen(true)}
          >
            <Search className="h-4 w-4 mr-1" />
            {t('notFound.giveDetails')}
          </Button>
        ) : (
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(event) => {
              event.preventDefault();
              search.mutate(
                { itemId: row.item.id, brand, shop, productName, productUrl, notes, label },
                {
                  onSuccess: () => {
                    toast.success(t('form.started'));
                    setEdited(false);
                    writeDraft(row.item.id, null);
                    setOpen(false);
                  },
                  onError: (error) => toast.error(describeError(error, t('form.error'))),
                }
              );
            }}
          >
            <div className="space-y-1">
              <Label htmlFor={fieldId('brand')}>{t('form.brand')}</Label>
              <Input
                id={fieldId('brand')}
                value={brand}
                maxLength={100}
                onChange={(e) => changeBrand(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor={fieldId('shop')}>{t('form.shop')}</Label>
              <Input
                id={fieldId('shop')}
                value={shop}
                maxLength={100}
                list={shopSites.length > 0 ? fieldId('shops') : undefined}
                onChange={(e) => {
                  setEdited(true);
                  setShop(e.target.value);
                }}
              />
              {shopSites.length > 0 && (
                <datalist id={fieldId('shops')}>
                  {shopSites.map((site) => (
                    <option key={site} value={site} />
                  ))}
                </datalist>
              )}
            </div>
            <div className="space-y-1">
              <Label htmlFor={fieldId('product')}>{t('form.productName')}</Label>
              <Input
                id={fieldId('product')}
                value={productName}
                maxLength={300}
                onChange={(e) => {
                  setEdited(true);
                  setProductName(e.target.value);
                }}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor={fieldId('url')}>{t('form.productUrl')}</Label>
              <Input
                id={fieldId('url')}
                type="url"
                inputMode="url"
                value={productUrl}
                maxLength={2048}
                aria-describedby={fieldId('url-tip')}
                onChange={(e) => {
                  setEdited(true);
                  setProductUrl(e.target.value);
                }}
              />
              <p id={fieldId('url-tip')} className="text-xs text-muted-foreground">
                {t('form.linkTip')}
              </p>
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor={fieldId('notes')}>{t('form.notes')}</Label>
              <Textarea
                id={fieldId('notes')}
                value={notes}
                maxLength={1000}
                rows={2}
                placeholder={t('form.notesPlaceholder')}
                onChange={(e) => {
                  setEdited(true);
                  setNotes(e.target.value);
                }}
              />
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor={fieldId('label')}>{t('form.label')}</Label>
              <Input
                id={fieldId('label')}
                type="file"
                accept={ACCEPTED_IMAGE_INPUT}
                onChange={(e) => setLabel(e.target.files?.[0] ?? null)}
              />
              {row.hint?.label && !label && (
                <p className="text-xs text-muted-foreground">{t('form.labelKept')}</p>
              )}
            </div>
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <Button type="submit" size="sm" disabled={search.isPending}>
                {search.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
                {t('form.searchAgain')}
              </Button>
              <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
                {t('form.cancel')}
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

const SWIPE_PX = 50;

function isTyping(target: EventTarget): boolean {
  return target instanceof HTMLElement && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
}

// One item at a time, so a long list of items without a match is not a wall of forms.
function NotFoundCarousel({ rows }: { rows: NotFoundRow[] }) {
  const t = useTranslations('wardrobe.photoMatching.notFound');
  const [index, setIndex] = useState(0);
  const [touchX, setTouchX] = useState<number | null>(null);
  // A row leaves the list once its photos are found, so the position is kept in range.
  const current = Math.min(index, rows.length - 1);
  const row = rows[current];
  const go = (step: number) => setIndex((current + step + rows.length) % rows.length);

  return (
    <section
      aria-roledescription="carousel"
      aria-label={t('carousel')}
      className="mx-auto max-w-2xl space-y-3"
      onKeyDown={(event) => {
        if (isTyping(event.target)) return;
        if (event.key === 'ArrowLeft') go(-1);
        if (event.key === 'ArrowRight') go(1);
      }}
      onTouchStart={(event) => setTouchX(event.touches[0]?.clientX ?? null)}
      onTouchEnd={(event) => {
        const end = event.changedTouches[0]?.clientX;
        if (touchX === null || end === undefined || isTyping(event.target)) return;
        setTouchX(null);
        const moved = end - touchX;
        if (Math.abs(moved) > SWIPE_PX) go(moved < 0 ? 1 : -1);
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <Button
          variant="outline"
          size="icon"
          disabled={rows.length < 2}
          onClick={() => go(-1)}
          aria-label={t('previous')}
          title={t('previous')}
        >
          <ChevronLeft className="h-4 w-4" />
        </Button>
        <p className="text-sm text-muted-foreground" aria-live="polite">
          {t('position', { current: current + 1, total: rows.length })}
        </p>
        <Button
          variant="outline"
          size="icon"
          disabled={rows.length < 2}
          onClick={() => go(1)}
          aria-label={t('next')}
          title={t('next')}
        >
          <ChevronRight className="h-4 w-4" />
        </Button>
      </div>
      <NotFoundCard key={row.item.id} row={row} />
    </section>
  );
}

function SectionList({ section, enabled }: { section: MatchingSection; enabled: boolean }) {
  const t = useTranslations('wardrobe.photoMatching');
  const { data, isLoading } = usePhotoMatchingSection(section, enabled);
  if (isLoading) {
    return (
      <div className="grid gap-4 md:grid-cols-2">
        {[1, 2].map((i) => (
          <Skeleton key={i} className="h-40 w-full" />
        ))}
      </div>
    );
  }
  const rows = data?.rows ?? [];
  if (rows.length === 0) {
    const empty = {
      swapped: t('swapped.empty'),
      waiting: t('waiting.empty'),
      'not-found': t('notFound.empty'),
    }[section];
    return <p className="py-12 text-center text-muted-foreground">{empty}</p>;
  }
  if (section === 'not-found') return <NotFoundCarousel rows={rows as NotFoundRow[]} />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {section === 'swapped' &&
        (rows as SwappedRow[]).map((row) => <SwappedCard key={row.suggestion_id} row={row} />)}
      {section === 'waiting' &&
        (rows as WaitingRow[]).map((row) =>
          row.kind === 'options' ? (
            <OptionsCard key={row.suggestion_id} row={row} />
          ) : (
            <WaitingCard key={row.suggestion_id} row={row} />
          )
        )}
    </div>
  );
}

export function PhotoMatchingView() {
  const t = useTranslations('wardrobe.photoMatching');
  const enabled = usePhotoSearchEnabled();
  const { data: summary } = usePhotoMatchingSummary(enabled);
  const [section, setSection] = useState<MatchingSection>('swapped');
  const [receiptOpen, setReceiptOpen] = useState(false);
  const counts: Record<MatchingSection, number | undefined> = {
    swapped: summary?.swapped,
    waiting: summary?.waiting,
    'not-found': summary?.not_found,
  };
  const tabLabels: Record<MatchingSection, string> = {
    swapped: t('tabs.swapped'),
    waiting: t('tabs.waiting'),
    'not-found': t('tabs.notFound'),
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold">{t('title')}</h1>
          <p className="text-muted-foreground">{t('intro')}</p>
        </div>
        {enabled && (
          <Button
            type="button"
            variant="outline"
            className="h-11 shrink-0"
            onClick={() => setReceiptOpen(true)}
          >
            <Receipt className="mr-2 h-4 w-4" />
            {t('receipt.open')}
          </Button>
        )}
      </div>
      <Dialog open={receiptOpen} onOpenChange={setReceiptOpen}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t('receipt.title')}</DialogTitle>
            <DialogDescription>{t('receipt.subtitle')}</DialogDescription>
          </DialogHeader>
          {receiptOpen && <ReceiptScan onDone={() => setReceiptOpen(false)} />}
        </DialogContent>
      </Dialog>
      {!enabled ? (
        <p className="text-muted-foreground">{t('off')}</p>
      ) : (
        <>
          <div
            role="tablist"
            aria-label={t('title')}
            className="flex w-full gap-1 rounded-md bg-muted p-1 overflow-x-auto"
          >
            {SECTIONS.map((key) => (
              <button
                key={key}
                type="button"
                role="tab"
                id={`tab-${key}`}
                aria-selected={section === key}
                aria-controls={`panel-${key}`}
                onClick={() => setSection(key)}
                className={`flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-sm px-3 py-2 text-sm font-medium transition-colors ${
                  section === key
                    ? 'bg-background text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {tabLabels[key]}
                {counts[key] !== undefined && (
                  <Badge variant="secondary" className="px-1.5">
                    {counts[key]}
                  </Badge>
                )}
              </button>
            ))}
          </div>
          <div role="tabpanel" id={`panel-${section}`} aria-labelledby={`tab-${section}`}>
            <SectionList section={section} enabled={enabled} />
          </div>
        </>
      )}
    </div>
  );
}
