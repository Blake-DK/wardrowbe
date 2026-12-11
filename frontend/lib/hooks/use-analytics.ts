import { useQuery } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { queryKeys } from '@/lib/hooks/query-keys';
import { SLOW_STALE_TIME } from '@/lib/hooks/query-timing';
import type { KeyedInsight } from '@/lib/insights';

export interface ColorDistribution {
  color: string;
  count: number;
  percentage: number;
}

export interface TypeDistribution {
  type: string;
  count: number;
  percentage: number;
}

export interface WearStats {
  id: string;
  name: string | null;
  type: string;
  primary_color: string | null;
  thumbnail_path: string | null;
  thumbnail_url: string | null;
  wear_count: number;
  last_worn_at: string | null;
}

export interface AcceptanceRateTrend {
  period: string;
  period_start: string;
  total: number;
  accepted: number;
  rejected: number;
  // null when nothing that week was accepted or dismissed.
  rate: number | null;
}

export interface WardrobeStats {
  total_items: number;
  items_by_status: Record<string, number>;
  total_outfits: number;
  outfits_this_week: number;
  outfits_this_month: number;
  acceptance_rate: number | null;
  average_rating: number | null;
  total_wears: number;
  // Days a look was worn; the family feed shows the same number.
  looks_worn?: number;
}

export interface SpendingByYear {
  year: number;
  total: number;
  count: number;
}

export interface SpendingByType {
  type: string;
  total: number;
  count: number;
}

// Over the items still in the wardrobe that have a purchase price. No currency: the app does
// not know which one was paid in.
export interface ItemCostPerWear {
  id: string;
  name: string | null;
  type: string;
  thumbnail_url: string | null;
  price: number;
  wear_count: number;
  cost_per_wear: number;
}

export interface SpendingStats {
  total: number;
  priced_items: number;
  average: number | null;
  cost_per_wear?: number | null;
  best_value?: ItemCostPerWear[];
  least_value?: ItemCostPerWear[];
  by_year: SpendingByYear[];
  undated_total: number;
  undated_count: number;
  by_type: SpendingByType[];
}

export interface AnalyticsData {
  wardrobe: WardrobeStats;
  color_distribution: ColorDistribution[];
  type_distribution: TypeDistribution[];
  most_worn: WearStats[];
  least_worn: WearStats[];
  never_worn: WearStats[];
  // In the wardrobe but not worn for 90 days.
  not_worn_lately?: WearStats[];
  acceptance_trend: AcceptanceRateTrend[];
  // Missing from API versions that predate purchase prices.
  spending?: SpendingStats;
  // English sentences from older API versions; insight_items is what the UI renders.
  insights: string[];
  insight_items?: KeyedInsight[];
}

export function useAnalytics(days = 30) {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.analytics.summary(days),
    queryFn: () => api.get<AnalyticsData>('/analytics', {
      params: { days: String(days) },
    }),
    enabled: status !== 'loading',
    staleTime: SLOW_STALE_TIME,
  });
}

export interface FamilyPersonStats {
  user_id: string;
  display_name: string;
  avatar_url: string | null;
  looks_accepted: number;
  looks_answered: number;
  looks_worn: number;
  average_rating: number | null;
  acceptance_rate: number | null;
  most_worn: WearStats[];
  not_worn_lately: WearStats[];
}

export interface FamilyTopLook {
  outfit_id: string;
  user_id: string;
  occasion: string;
  average_rating: number;
  ratings: number;
  thumbnail_urls: string[];
}

export interface LeaderboardEntry {
  user_id: string;
  value: number;
}

export interface FamilyStats {
  members: FamilyPersonStats[];
  top_rated_looks: FamilyTopLook[];
  month_start: string;
  most_worn_this_month: LeaderboardEntry[];
  best_rating_this_month: LeaderboardEntry[];
}

// The numbers Insights shows, side by side for the whole family (the family feed).
export function useFamilyStats(enabled = true) {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.analytics.family,
    queryFn: () => api.get<FamilyStats>('/analytics/family'),
    enabled: enabled && status !== 'loading',
    staleTime: SLOW_STALE_TIME,
  });
}
