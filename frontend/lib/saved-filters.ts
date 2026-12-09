import type { OutfitFilters } from '@/lib/hooks/use-outfits';

// Outfits the AI made; they stay suggestions until someone answers them.
const AI_SOURCES = 'scheduled,on_demand,pairing,external';

// "saved" is the default: what the person built or said yes to. Unanswered and dismissed
// suggestions are kept and listed under their own filters.
export type FilterChip =
  | 'saved'
  | 'my-looks'
  | 'worn'
  | 'replacements'
  | 'pairings'
  | 'unanswered'
  | 'dismissed'
  | 'all';

// All comes first: the Catalogue tab opens on it (Alex, 2026-12-09).
export const CHIP_ORDER: FilterChip[] = [
  'all',
  'saved',
  'my-looks',
  'worn',
  'replacements',
  'pairings',
  'unanswered',
  'dismissed',
];

// Message keys under outfits.filters and outfits.empty.
export const CHIP_LABEL_KEYS: Record<FilterChip, { filter: string; empty: string }> = {
  saved: { filter: 'saved', empty: 'saved' },
  'my-looks': { filter: 'lookbook', empty: 'myLooks' },
  worn: { filter: 'worn', empty: 'worn' },
  replacements: { filter: 'replacements', empty: 'replacements' },
  pairings: { filter: 'pairings', empty: 'pairings' },
  unanswered: { filter: 'unanswered', empty: 'unanswered' },
  dismissed: { filter: 'dismissed', empty: 'dismissed' },
  all: { filter: 'all', empty: 'all' },
};

export const AI_ONLY_CHIPS: FilterChip[] = ['pairings', 'unanswered', 'dismissed'];

export function isChip(value: string | null): value is FilterChip {
  return CHIP_ORDER.includes(value as FilterChip);
}

// Each chip is one or more /outfits queries; "saved" needs two because the backend cannot OR
// a source with a status.
export function chipQueries(chip: FilterChip, search: string, occasions: string[]): OutfitFilters[] {
  const base: OutfitFilters = {};
  if (search) base.search = search;
  if (search && occasions.length > 0) base.occasions = occasions;
  switch (chip) {
    case 'saved':
      return [
        { ...base, source: 'manual' },
        { ...base, source: AI_SOURCES, status: 'accepted' },
      ];
    case 'my-looks':
      return [{ ...base, is_lookbook: true }];
    case 'worn':
      return [{ ...base, is_lookbook: false, worn: true }];
    case 'replacements':
      return [{ ...base, is_replacement: true }];
    case 'pairings':
      return [{ ...base, has_source_item: true }];
    case 'unanswered':
      return [{ ...base, source: AI_SOURCES, status: 'pending,sent,viewed' }];
    case 'dismissed':
      return [{ ...base, source: AI_SOURCES, status: 'rejected,skipped,expired' }];
    case 'all':
    default:
      return [base];
  }
}
