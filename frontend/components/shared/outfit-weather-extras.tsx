'use client';

import Image from 'next/image';
import Link from 'next/link';
import { Footprints, Shirt } from 'lucide-react';
import { useTranslations } from 'next-intl';

import { ITEM_ROLE } from '@/lib/generated/garment-vocabulary';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import type { Outfit, OutfitExtraItem } from '@/lib/types';

type NamedPiece = { type: string; name?: string | null };

interface OutfitWeatherExtrasProps {
  ifCooler?: OutfitExtraItem | null;
  ifWarmer?: OutfitExtraItem | null;
  // The outfit's own pieces, so an outer layer offered for cooler weather reads as a swap for
  // the one already worn rather than a second jacket on top.
  items?: NamedPiece[];
}

const isOuter = (piece: { type: string }) => ITEM_ROLE[piece.type] === 'outer_layer';

// The outer layer an if-cooler pick replaces, or undefined when it is simply added.
export function swappedOuterLayer(cooler: { type: string }, items: NamedPiece[] = []) {
  return isOuter(cooler) ? items.find(isOuter) : undefined;
}

function ExtraRow({
  item,
  messageKey,
  replaces,
}: {
  item: OutfitExtraItem;
  messageKey: 'ifCooler' | 'ifWarmer';
  replaces?: NamedPiece;
}) {
  const t = useTranslations('outfits.weatherExtras');
  const typeLabel = useTypeLabel();
  const label = item.name || typeLabel(item.type);
  const text = replaces
    ? t('swapCooler', { current: replaces.name || typeLabel(replaces.type), item: label })
    : t(messageKey, { item: label });
  return (
    <li>
      <Link
        href={`/dashboard/wardrobe?item=${item.id}`}
        className="flex items-center gap-2.5 rounded-lg border bg-muted/40 p-1.5 pr-3 text-xs sm:text-sm hover:bg-muted/70 transition-colors"
      >
        <span className="relative h-9 w-9 flex-shrink-0 overflow-hidden rounded-md bg-muted">
          {item.thumbnail_url ? (
            <Image src={item.thumbnail_url} alt={label} fill className="object-cover" sizes="36px" />
          ) : (
            <span className="flex h-full w-full items-center justify-center">
              <Shirt className="h-4 w-4 text-muted-foreground/50" />
            </span>
          )}
        </span>
        <span className="min-w-0 truncate">{text}</span>
      </Link>
    </li>
  );
}

export function OutfitWeatherExtras({ ifCooler, ifWarmer, items }: OutfitWeatherExtrasProps) {
  if (!ifCooler && !ifWarmer) return null;
  return (
    <ul className="space-y-1.5" data-testid="outfit-weather-extras">
      {ifCooler && (
        <ExtraRow item={ifCooler} messageKey="ifCooler" replaces={swappedOuterLayer(ifCooler, items)} />
      )}
      {ifWarmer && <ExtraRow item={ifWarmer} messageKey="ifWarmer" />}
    </ul>
  );
}

const SUGGESTED_SOURCES = new Set(['on_demand', 'scheduled']);

// A suggestion includes shoes whenever the wardrobe has any that suit the occasion and weather,
// so one without them says why instead of leaving them out silently.
export function NoFootwearNote({ outfit }: { outfit: Pick<Outfit, 'source' | 'items'> }) {
  const t = useTranslations('outfits.weatherExtras');
  if (!SUGGESTED_SOURCES.has(outfit.source)) return null;
  if (outfit.items.some((item) => ITEM_ROLE[item.type] === 'footwear')) return null;
  return (
    <p
      className="flex items-start gap-2 rounded-lg border border-dashed p-2 text-xs text-muted-foreground"
      data-testid="no-footwear-note"
    >
      <Footprints className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
      <span>{t('noFootwear')}</span>
    </p>
  );
}
