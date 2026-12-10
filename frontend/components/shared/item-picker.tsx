'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Image from 'next/image';
import { Check, Loader2, Search } from 'lucide-react';

import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { colorSwatch } from '@/lib/colors';
import { useColorDistribution, useItems, useItemTypes } from '@/lib/hooks/use-items';
import { cn } from '@/lib/utils';
import { NoPhotoYet } from '@/components/shared/no-photo-yet';
import { GRID_PAGE_SIZE } from '@/lib/pagination';
import type { Item } from '@/lib/types';
import { useTranslations } from 'next-intl';
import { useColorLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';

const ALL = 'all';
interface ItemPickerProps {
  selectedIds: Set<string>;
  onToggle: (item: Item) => void;
  hideNeedsWash?: boolean;
  filterType?: string;
  emptyMessage?: string;
  heightClass?: string;
}

export function ItemPicker({
  selectedIds,
  onToggle,
  hideNeedsWash = true,
  filterType,
  emptyMessage,
  heightClass = 'h-[360px]',
}: ItemPickerProps) {
  const typeLabel = useTypeLabel();
  const colorLabel = useColorLabel();
  const t = useTranslations('outfits.itemPicker');
  const { data: types } = useItemTypes();
  const { data: colors } = useColorDistribution();
  const [typeChoice, setTypeChoice] = useState(ALL);
  const [colorChoice, setColorChoice] = useState(ALL);
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [page, setPage] = useState(1);
  const [accumulatedItems, setAccumulatedItems] = useState<Item[]>([]);
  const [accVersion, setAccVersion] = useState(0);
  const scrollContainerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchQuery);
      setPage(1);
      setAccumulatedItems([]);
      setAccVersion((v) => v + 1);
    }, 300);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  // A new filter starts the list again from the first page.
  const choose = (set: (value: string) => void) => (value: string) => {
    set(value);
    setPage(1);
    setAccumulatedItems([]);
    setAccVersion((v) => v + 1);
  };
  const filtered = Boolean(debouncedSearch) || typeChoice !== ALL || colorChoice !== ALL;

  const { data: itemsData, isLoading, isFetching } = useItems(
    {
      search: debouncedSearch || undefined,
      is_archived: false,
      type: filterType ?? (typeChoice === ALL ? undefined : typeChoice),
      colors: colorChoice === ALL ? undefined : [colorChoice],
      needs_wash: hideNeedsWash ? false : undefined,
    },
    page,
    GRID_PAGE_SIZE
  );

  const hasMore = itemsData?.has_more ?? false;
  const totalItems = itemsData?.total ?? 0;

  useEffect(() => {
    if (itemsData?.items) {
      if (page === 1) {
        setAccumulatedItems(itemsData.items);
      } else {
        setAccumulatedItems((prev) => {
          const existingIds = new Set(prev.map((i) => i.id));
          const newItems = itemsData.items.filter(
            (i) => !existingIds.has(i.id)
          );
          return [...prev, ...newItems];
        });
      }
    }
  }, [itemsData?.items, page, accVersion]);

  const items =
    accumulatedItems.length > 0 ? accumulatedItems : itemsData?.items ?? [];

  const loadMore = useCallback(() => {
    if (hasMore && !isFetching) {
      setPage((p) => p + 1);
    }
  }, [hasMore, isFetching]);

  const handleScroll = useCallback(
    (e: React.UIEvent<HTMLDivElement>) => {
      const target = e.target as HTMLDivElement;
      const nearBottom =
        target.scrollHeight - target.scrollTop <= target.clientHeight + 100;
      if (nearBottom) loadMore();
    },
    [loadMore]
  );

  return (
    <div className="flex flex-col gap-2">
      <div className="relative">
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder={t('search')}
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="pl-9 h-9"
        />
      </div>

      <div className="flex flex-wrap gap-2">
        {!filterType && (
          <Select value={typeChoice} onValueChange={choose(setTypeChoice)}>
            <SelectTrigger className="h-8 w-auto min-w-[130px] text-xs" aria-label={t('type')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t('allTypes')}</SelectItem>
              {(types ?? []).map(({ type, count }) => (
                <SelectItem key={type} value={type}>
                  {typeLabel(type)} ({count})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <Select value={colorChoice} onValueChange={choose(setColorChoice)}>
          <SelectTrigger className="h-8 w-auto min-w-[130px] text-xs" aria-label={t('colour')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('allColours')}</SelectItem>
            {(colors ?? []).map(({ color, count }) => (
              <SelectItem key={color} value={color}>
                <span className="flex items-center gap-2">
                  <span
                    className="h-3 w-3 rounded-full border"
                    style={{ backgroundColor: colorSwatch(color) }}
                    aria-hidden="true"
                  />
                  {colorLabel(color)} ({count})
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        className={cn('overflow-y-auto py-2 -mx-1 px-1', heightClass)}
      >
        <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 gap-2">
          {items.map((item) => {
            const isSelected = selectedIds.has(item.id);
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onToggle(item)}
                className={cn(
                  'relative aspect-square rounded-lg overflow-hidden border-2 bg-tile transition-all',
                  isSelected
                    ? 'border-primary ring-2 ring-primary/20'
                    : 'border-border hover:border-muted-foreground/50'
                )}
              >
                {item.photo_missing ? (
                  <NoPhotoYet label={typeLabel(item.type)} />
                ) : item.thumbnail_url || item.image_url ? (
                  <Image
                    src={(item.thumbnail_url || item.image_url)!}
                    alt={item.name || typeLabel(item.type)}
                    fill
                    className="object-contain"
                    sizes="(max-width: 640px) 33vw, 20vw"
                    loading="lazy"
                  />
                ) : (
                  <div className="w-full h-full flex items-center justify-center bg-muted">
                    <span className="text-xs text-muted-foreground">
                      {typeLabel(item.type)}
                    </span>
                  </div>
                )}
                {isSelected && (
                  <div className="absolute inset-0 bg-primary/30 flex items-center justify-center">
                    <div className="rounded-full bg-primary p-1.5 shadow-lg">
                      <Check className="h-4 w-4 text-primary-foreground" />
                    </div>
                  </div>
                )}
                <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-black/70 to-transparent p-1.5">
                  <span className="text-[10px] sm:text-xs text-white font-medium truncate block">
                    {item.name ?? item.type}
                  </span>
                </div>
              </button>
            );
          })}
        </div>

        {isLoading && (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        )}

        {isFetching && !isLoading && (
          <div className="flex items-center justify-center py-4">
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground mr-2" />
            <span className="text-xs text-muted-foreground">
              {t('loadingMore')}
            </span>
          </div>
        )}

        {!isLoading && items.length === 0 && (
          <div className="text-center text-muted-foreground py-8">
            {filtered
              ? t('noMatch')
              : emptyMessage ?? t('noItems')}
          </div>
        )}

        {!isLoading && !hasMore && items.length > 0 && (
          <div className="text-center text-xs text-muted-foreground py-3">
            {t('showingAll', { count: totalItems })}
          </div>
        )}
      </div>
    </div>
  );
}
