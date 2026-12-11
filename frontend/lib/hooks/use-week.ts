import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';

import { api } from '@/lib/api';
import { invalidateOutfitCaches } from '@/lib/hooks/cache-invalidation';
import { queryKeys } from '@/lib/hooks/query-keys';
import { useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import type { Outfit } from '@/lib/types';

// suggestion: Suggest's outfit for the day, not answered yet; planned: accepted, built for the
// day, or a saved look put on it; worn: worn that day.
export type WeekPart = 'suggestion' | 'planned' | 'worn';

export interface WeekDay {
  day: string;
  // Occasions of the scheduled suggestions for this weekday (Settings → Notifications).
  scheduled_occasions: string[];
  outfits: { part: WeekPart; outfit: Outfit }[];
}

export function useWeek() {
  const { status } = useSession();
  useSetTokenIfAvailable();
  return useQuery({
    queryKey: queryKeys.outfits.week,
    queryFn: () => api.get<{ days: WeekDay[] }>('/outfits/week'),
    enabled: status !== 'loading',
  });
}

export function useSuggestForDay() {
  const queryClient = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: ({ occasion, day }: { occasion: string; day: string }) =>
      api.post<Outfit[]>('/outfits/suggest-options', { occasion, target_date: day }),
    onSuccess: () => invalidateOutfitCaches(queryClient),
  });
}

export function usePlanLook() {
  const queryClient = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: ({ outfitId, day }: { outfitId: string; day: string | null }) =>
      day
        ? api.post<Outfit>(`/outfits/${outfitId}/plan`, { day })
        : api.delete<Outfit>(`/outfits/${outfitId}/plan`),
    onSuccess: (_, { outfitId }) => invalidateOutfitCaches(queryClient, outfitId),
  });
}
