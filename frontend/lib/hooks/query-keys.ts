import type { ItemFilter } from '@/lib/types';
import type { OutfitFilters } from '@/lib/hooks/use-outfits';

// Invariant: the optimistic updaters call setQueriesData on queryKeys.items.all and
// queryKeys.outfits.all and assume every cache entry under those prefixes is a list response
// (for outfits, either one page or the infinite list's pages),
// so a single-item or single-outfit key must never be nested under ['items'] or ['outfits'].
const ITEMS = ['items'] as const;
const OUTFITS = ['outfits'] as const;
const CALENDAR_OUTFITS = ['calendarOutfits'] as const;
const PENDING_OUTFITS = ['pendingOutfits'] as const;
const FAMILY_OUTFITS = ['familyOutfits'] as const;
const FAMILY_ITEMS = ['familyItems'] as const;
const ANALYTICS = ['analytics'] as const;
const LEARNING = ['learning'] as const;
const ITEM = ['item'] as const;
const OUTFIT = ['outfit'] as const;
const WEAR_STATS = ['wear-stats'] as const;
const WEAR_HISTORY = ['wear-history'] as const;
const PHOTO_MATCHING = ['photo-matching'] as const;

export const queryKeys = {
  authConfig: ['auth-config'] as const,
  authUser: ['auth-user'] as const,
  userProfile: ['user-profile'] as const,
  features: ['features'] as const,
  weather: ['weather'] as const,
  preferences: ['preferences'] as const,
  washSettings: ['wash-settings'] as const,
  family: ['family'] as const,
  apiKeys: ['api-keys'] as const,
  duplicates: ['duplicates'] as const,
  // Recently deleted: its own key, not under ['items'], whose optimistic updaters would drop rows.
  deletedItems: (page: number, pageSize: number) => ['deleted-items', page, pageSize] as const,
  everyDeletedItem: ['deleted-items'] as const,
  oauthCheck: (request: Record<string, string>) => ['oauth-authorize-check', request] as const,

  items: {
    all: ITEMS,
    list: (filters: ItemFilter, page: number, pageSize: number) =>
      [...ITEMS, filters, page, pageSize] as const,
  },
  item: (itemId: string) => [...ITEM, itemId] as const,
  everyItem: ITEM,
  itemTypes: ['item-types'] as const,
  colorDistribution: ['color-distribution'] as const,
  taggingProgress: ['tagging-progress'] as const,
  washHistory: (itemId: string) => ['wash-history', itemId] as const,
  garmentDetection: (itemId: string) => ['garment-detection', itemId] as const,
  photoSuggestion: (itemId: string) => ['photo-suggestion', itemId] as const,
  wardrobeGaps: ['wardrobe-gaps'] as const,
  tryOn: {
    all: ['try-on'] as const,
    photo: ['try-on', 'photo'] as const,
    list: (category: string) => ['try-on', 'list', category] as const,
    defaults: (itemId: string) => ['try-on', 'defaults', itemId] as const,
    outfit: (outfitId: string) => ['try-on', 'outfit', outfitId] as const,
    picked: ['try-on', 'picked'] as const,
  },
  photoMatching: {
    all: PHOTO_MATCHING,
    summary: [...PHOTO_MATCHING, 'summary'] as const,
    section: (section: string) => [...PHOTO_MATCHING, 'section', section] as const,
    searchLog: (itemId: string) => [...PHOTO_MATCHING, 'search-log', itemId] as const,
  },
  wearStats: {
    all: WEAR_STATS,
    item: (itemId: string) => [...WEAR_STATS, itemId] as const,
  },
  wearHistory: {
    all: WEAR_HISTORY,
    item: (itemId: string) => [...WEAR_HISTORY, itemId] as const,
    list: (itemId: string, limit: number) => [...WEAR_HISTORY, itemId, limit] as const,
  },

  outfits: {
    all: OUTFITS,
    list: (filters: OutfitFilters, page: number, pageSize: number) =>
      [...OUTFITS, filters, page, pageSize] as const,
    infinite: (filters: OutfitFilters, pageSize: number) =>
      [...OUTFITS, 'infinite', filters, pageSize] as const,
    // Under outfits, so whatever refreshes the outfit lists refreshes the Week view too.
    week: [...OUTFITS, 'week'] as const,
    rulesCheck: (itemIds: string[], occasion: string | null) =>
      [...OUTFITS, 'rules-check', itemIds, occasion] as const,
  },
  outfit: (outfitId: string) => [...OUTFIT, outfitId] as const,
  // Under the outfit's own key, so refreshing the outfit refreshes its wears.
  outfitWears: (outfitId: string) => [...OUTFIT, outfitId, 'wears'] as const,
  everyOutfit: OUTFIT,
  outfitGroup: (groupId: string) => ['outfit-group', groupId] as const,
  calendarOutfits: {
    all: CALENDAR_OUTFITS,
    month: (year: number, month: number, filters: OutfitFilters) =>
      [...CALENDAR_OUTFITS, year, month, filters] as const,
  },
  pendingOutfits: {
    all: PENDING_OUTFITS,
    list: (limit: number) => [...PENDING_OUTFITS, limit] as const,
  },
  familyItems: {
    all: FAMILY_ITEMS,
    list: (memberId: string, page: number) => [...FAMILY_ITEMS, memberId, page] as const,
  },
  familyOutfits: {
    all: FAMILY_OUTFITS,
    list: (memberId: string | undefined, page: number, pageSize: number) =>
      [...FAMILY_OUTFITS, memberId, page, pageSize] as const,
  },

  analytics: {
    all: ANALYTICS,
    summary: (days: number) => [...ANALYTICS, days] as const,
    family: [...ANALYTICS, 'family'] as const,
  },
  learning: {
    all: LEARNING,
  },

  notificationSettings: ['notification-settings'] as const,
  ntfyDefaults: ['ntfy-defaults'] as const,
  schedules: ['schedules'] as const,
  // Other people's schedules that dress you too; under schedules, so one invalidation covers both.
  joinedSchedules: ['schedules', 'joined'] as const,
};
