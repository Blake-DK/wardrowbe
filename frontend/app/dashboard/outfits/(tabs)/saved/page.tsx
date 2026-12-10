'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ArrowUpDown, Plus, Search, CheckSquare } from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { OutfitCard } from '@/components/outfits/outfit-card';
import { BulkActionToolbar, BulkSelection } from '@/components/bulk-action-toolbar';
import {
  useBulkDeleteOutfits,
  useInfiniteOutfits,
  type OutfitSort,
  type BulkOutfitOperationParams,
  type Outfit,
} from '@/lib/hooks/use-outfits';
import { cn } from '@/lib/utils';
import { useOccasionsMatching } from '@/lib/hooks/use-translated-constants';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { GRID_PAGE_SIZE } from '@/lib/pagination';
import { OUTFIT_TABS, STUDIO_ROUTE } from '@/lib/outfit-routes';
import {
  AI_ONLY_CHIPS,
  CHIP_LABEL_KEYS,
  CHIP_ORDER,
  chipQueries,
  isChip,
  type FilterChip,
} from '@/lib/saved-filters';

function SavedPageContent() {
  const t = useTranslations('outfits');
  const tc = useTranslations('common');
  const router = useRouter();
  const searchParams = useSearchParams();
  const aiUiEnabled = useAiUiEnabled();
  const chips = CHIP_ORDER.filter((c) => aiUiEnabled !== false || !AI_ONLY_CHIPS.includes(c));
  const rawFilter = searchParams.get('filter');
  const chip: FilterChip = isChip(rawFilter) && chips.includes(rawFilter) ? rawFilter : 'all';

  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  // Wear filter and order apply to My looks only.
  const [notWorn, setNotWorn] = useState(false);
  const [sortBy, setSortBy] = useState<OutfitSort | undefined>(undefined);
  const looks = chip === 'my-looks';
  const [selectMode, setSelectMode] = useState(false);
  const [selection, setSelection] = useState<BulkSelection>({
    mode: 'none',
    selectedIds: new Set(),
    excludedIds: new Set(),
  });

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const occasionsMatching = useOccasionsMatching();
  const [firstFilters, secondFilters] = useMemo(() => {
    const queries = chipQueries(chip, debouncedSearch, occasionsMatching(debouncedSearch));
    if (!looks) return queries;
    return queries.map((q) => ({
      ...q,
      ...(notWorn && { not_worn: true }),
      ...(sortBy && { sort_by: sortBy }),
    }));
  }, [chip, debouncedSearch, occasionsMatching, looks, notWorn, sortBy]);

  const firstQuery = useInfiniteOutfits(firstFilters, GRID_PAGE_SIZE);
  // A hook cannot be skipped, so a one-query chip asks for the same list twice; React Query
  // shares the request and the result is ignored.
  const secondQuery = useInfiniteOutfits(secondFilters ?? firstFilters, GRID_PAGE_SIZE);
  const queries = secondFilters ? [firstQuery, secondQuery] : [firstQuery];
  const bulkDeleteOutfits = useBulkDeleteOutfits();

  // Clear selection when filters change, but not when another page loads, so that a selection
  // can span loaded pages.
  useEffect(() => {
    setSelection({ mode: 'none', selectedIds: new Set(), excludedIds: new Set() });
  }, [chip, debouncedSearch, notWorn]);

  const merged = Boolean(secondFilters);
  const outfits = useMemo(() => {
    const pages = (data: typeof firstQuery.data) => data?.pages.flatMap((page) => page.outfits) ?? [];
    if (!merged) return pages(firstQuery.data);
    return [...pages(firstQuery.data), ...pages(secondQuery.data)].sort((a, b) =>
      b.created_at.localeCompare(a.created_at),
    );
  }, [merged, firstQuery.data, secondQuery.data]);
  const total = queries.reduce((sum, q) => sum + (q.data?.pages[0]?.total ?? 0), 0);
  const listLoading = queries.some((q) => q.isLoading);
  const listError = queries.some((q) => q.isError);
  const hasNextPage = queries.some((q) => q.hasNextPage);
  const fetchingNextPage = queries.some((q) => q.isFetchingNextPage);
  const loaded = queries.every((q) => q.data);

  const handleChipClick = (next: FilterChip) => {
    const params = new URLSearchParams(searchParams.toString());
    if (next === 'all') params.delete('filter');
    else params.set('filter', next);
    router.replace(`${OUTFIT_TABS.saved}${params.toString() ? `?${params}` : ''}`);
  };

  const handleToggleSelectMode = () => {
    setSelectMode((prev) => {
      if (prev) {
        setSelection({ mode: 'none', selectedIds: new Set(), excludedIds: new Set() });
      }
      return !prev;
    });
  };

  const handleSelect = (id: string, checked: boolean) => {
    setSelection((prev) => {
      if (prev.mode === 'all') {
        const next = new Set(prev.excludedIds);
        if (checked) next.delete(id);
        else next.add(id);
        return { ...prev, excludedIds: next };
      }
      const next = new Set(prev.selectedIds);
      if (checked) next.add(id);
      else next.delete(id);
      return { mode: next.size > 0 ? 'some' : 'none', selectedIds: next, excludedIds: new Set() };
    });
  };

  const handleSelectPage = () => {
    setSelection((prev) => {
      const pageFullySelected =
        (prev.mode === 'all' && prev.excludedIds.size === 0) ||
        (prev.mode === 'some' && prev.selectedIds.size === outfits.length && outfits.length > 0);
      if (pageFullySelected) {
        return { mode: 'none', selectedIds: new Set(), excludedIds: new Set() };
      }
      return { mode: 'some', selectedIds: new Set(outfits.map((o) => o.id)), excludedIds: new Set() };
    });
  };

  const handleClearSelection = () => {
    setSelection({ mode: 'none', selectedIds: new Set(), excludedIds: new Set() });
  };

  const getBulkParams = (): BulkOutfitOperationParams => {
    if (selection.mode === 'all') {
      return {
        select_all: true,
        excluded_ids: Array.from(selection.excludedIds),
        filters: firstFilters,
      };
    }
    return { outfit_ids: Array.from(selection.selectedIds) };
  };

  const handleBulkDelete = async () => {
    try {
      const result = await bulkDeleteOutfits.mutateAsync(getBulkParams());
      toast.success(t('bulkActions.deleteSuccess', { count: result.deleted }));
      if (result.failed > 0) {
        toast.error(t('bulkActions.deletePartialFailed', { count: result.failed }));
      }
      handleClearSelection();
    } catch {
      toast.error(t('bulkActions.deleteError'));
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="flex flex-wrap gap-2">
          {chips.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => handleChipClick(c)}
              aria-pressed={chip === c}
              className={cn(
                'inline-flex items-center rounded-full border-2 px-4 py-1.5 text-sm font-medium transition-all',
                chip === c
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-muted bg-background hover:border-muted-foreground/50',
              )}
            >
              {t(`filters.${CHIP_LABEL_KEYS[c].filter}`)}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <Button variant={selectMode ? 'secondary' : 'outline'} onClick={handleToggleSelectMode}>
            <CheckSquare className="h-4 w-4 mr-2" />
            {selectMode ? tc('cancel') : t('bulkActions.select')}
          </Button>
          <Button asChild>
            <Link href={STUDIO_ROUTE}>
              <Plus className="h-4 w-4 mr-2" />
              {t('newOutfit')}
            </Link>
          </Button>
        </div>
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        {looks && (
          <>
            <button
              type="button"
              onClick={() => setNotWorn((value) => !value)}
              aria-pressed={notWorn}
              className={cn(
                'inline-flex h-9 items-center rounded-full border-2 px-3 text-sm font-medium transition-colors',
                notWorn
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-muted bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground',
              )}
            >
              {t('filters.notWorn')}
            </button>
            <Select
              value={sortBy ?? 'newest'}
              onValueChange={(value) => setSortBy(value === 'newest' ? undefined : (value as OutfitSort))}
            >
              <SelectTrigger className="h-9 w-[190px]" aria-label={t('sort.label')}>
                <ArrowUpDown className="h-3.5 w-3.5 mr-1.5 shrink-0" />
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="newest">{t('sort.newest')}</SelectItem>
                <SelectItem value="least_worn">{t('sort.leastWorn')}</SelectItem>
                <SelectItem value="worn_longest_ago">{t('sort.wornLongestAgo')}</SelectItem>
              </SelectContent>
            </Select>
          </>
        )}
        {looks && (
          <div className="relative min-w-[220px] flex-1 sm:flex-none">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder={t('search')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-9 h-9"
            />
          </div>
        )}
        {loaded && (
          <Badge variant="outline" className="ml-auto">
            {t('totalCount', { count: total })}
          </Badge>
        )}
      </div>

      {listError ? (
        <div className="text-center py-8 text-destructive">{t('loadError')}</div>
      ) : listLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="aspect-[5/4] rounded-lg" />
          ))}
        </div>
      ) : outfits.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 px-4 text-center">
          <p className="text-muted-foreground mb-6 max-w-sm">
            {t(looks && notWorn ? 'empty.notWorn' : `empty.${CHIP_LABEL_KEYS[chip].empty}`)}
          </p>
          {(chip === 'saved' || chip === 'my-looks') && !(looks && notWorn) && (
            <Button asChild>
              <Link href={STUDIO_ROUTE}>
                <Plus className="h-4 w-4 mr-2" />
                {t('newOutfit')}
              </Link>
            </Button>
          )}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {outfits.map((outfit: Outfit) => {
              const isSelected =
                selection.mode === 'all'
                  ? !selection.excludedIds.has(outfit.id)
                  : selection.selectedIds.has(outfit.id);
              return (
                <OutfitCard
                  key={outfit.id}
                  outfit={outfit}
                  selectMode={selectMode}
                  selected={isSelected}
                  onSelect={handleSelect}
                />
              );
            })}
          </div>
          {hasNextPage && (
            <div className="flex justify-center pt-4">
              <Button
                variant="outline"
                onClick={() => queries.forEach((q) => q.hasNextPage && q.fetchNextPage())}
                disabled={fetchingNextPage}
              >
                {t('loadMore')}
              </Button>
            </div>
          )}
        </>
      )}

      {selectMode && (
        <BulkActionToolbar
          selection={selection}
          totalItems={total}
          pageItems={outfits.length}
          onSelectAll={handleSelectPage}
          onSelectAllMatching={
            merged
              ? undefined
              : () => setSelection({ mode: 'all', selectedIds: new Set(), excludedIds: new Set() })
          }
          onClear={handleClearSelection}
          onDelete={handleBulkDelete}
          isDeleting={bulkDeleteOutfits.isPending}
          variant="outfits"
        />
      )}
    </div>
  );
}

export default function SavedPage() {
  return (
    <Suspense
      fallback={
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="aspect-[5/4] rounded-lg" />
          ))}
        </div>
      }
    >
      <SavedPageContent />
    </Suspense>
  );
}
