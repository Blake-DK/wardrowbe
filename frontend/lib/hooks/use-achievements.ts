'use client';

import { useMutation, useQuery } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { queryKeys } from '@/lib/hooks/query-keys';

export type BadgeCategory = 'wardrobe' | 'outfits' | 'streak' | 'loyalty';
export type BadgeCounter =
  | 'items_added'
  | 'wears_logged'
  | 'suggestions_accepted'
  | 'feedback_given'
  | 'streak'
  | 'active_months';

export interface AchievementBadge {
  id: string;
  category: BadgeCategory;
  counter: BadgeCounter;
  target: number;
  progress: number;
  unlocked_at: string | null;
  seen: boolean;
}

export interface Achievements {
  points: number;
  level: number;
  level_start: number;
  next_level_at: number;
  current_streak: number;
  longest_streak: number;
  freezes_left: number;
  counts: Record<string, number>;
  badges: AchievementBadge[];
}

export function useAchievements() {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.achievements,
    queryFn: () => api.get<Achievements>('/achievements'),
    enabled: status !== 'loading',
  });
}

// Clears the "New" mark from badges once the owner has seen them on the page. The page keeps
// showing the mark until it is next loaded.
export function useMarkBadgesSeen() {
  const { data: session } = useSession();
  return useMutation({
    mutationFn: async () => {
      applySessionToken(session);
      return api.post('/achievements/seen');
    },
  });
}

