'use client';

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { invalidateItemListCaches } from '@/lib/hooks/cache-invalidation';
import { queryKeys } from '@/lib/hooks/query-keys';
import type { Item } from '@/lib/types';

export type DuplicateReason = 'photo' | 'link' | 'details';

export interface DuplicateGroup {
  reasons: DuplicateReason[];
  items: Item[];
}

export function useDuplicates() {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.duplicates,
    queryFn: () => api.get<{ groups: DuplicateGroup[] }>('/duplicates'),
    enabled: status !== 'loading',
  });
}

// Keep one item of a group: the others are archived as duplicates (restorable from the archive).
export function useKeepOne() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async ({ archiveIds }: { keepId: string; archiveIds: string[] }) => {
      applySessionToken(session);
      for (const id of archiveIds) {
        await api.post<Item>(`/items/${id}/archive`, { reason: 'duplicate' });
      }
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.duplicates });
      invalidateItemListCaches(queryClient);
    },
  });
}

export function useNotDuplicates() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (itemIds: string[]) => {
      applySessionToken(session);
      return api.post<void>('/duplicates/not-duplicates', { item_ids: itemIds });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.duplicates });
    },
  });
}
