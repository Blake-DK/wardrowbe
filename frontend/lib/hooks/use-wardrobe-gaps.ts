'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { queryKeys } from '@/lib/hooks/query-keys';

export type StaplesSet = 'menswear' | 'womenswear' | 'mixed';
export type WantStatus = 'wanted' | 'bought' | 'owned' | 'dismissed';

export interface GapItem {
  id: string;
  name: string | null;
  type: string;
  primary_color: string | null;
  thumbnail_url: string | null;
  wear_count: number;
}

export interface StapleRow {
  key: string;
  item: GapItem | null;
  want_id: string | null;
  want_status: WantStatus | null;
}

export interface GapRow {
  key: string;
  params: Record<string, string | number>;
  items: GapItem[];
}

export type ShopSearchStatus = 'searching' | 'found' | 'failed';

export interface ShopProduct {
  name: string;
  shop: string;
  url: string;
  price: string | null;
  reason: string | null;
  thumbnail_url: string | null;
  image_url: string | null;
}

export interface Want {
  id: string;
  staple_key: string | null;
  title: string;
  type: string | null;
  color: string | null;
  notes: string | null;
  status: WantStatus;
  bought_at: string | null;
  created_at: string;
  search_status: ShopSearchStatus | null;
  search_results: ShopProduct[];
  product: ShopProduct | null;
}

export interface WardrobeIdea {
  title: string;
  type: string | null;
  color: string | null;
  reason: string | null;
}

// How often the page checks on a shop search the owner started.
export const SHOP_SEARCH_POLL_MS = 5000;

export interface WardrobeGaps {
  staples_set: StaplesSet;
  staples_set_guessed: boolean;
  staples: StapleRow[];
  gaps: GapRow[];
  wants: Want[];
}

export function useWardrobeGaps() {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.wardrobeGaps,
    queryFn: () => api.get<WardrobeGaps>('/wardrobe-gaps'),
    enabled: status !== 'loading',
    refetchInterval: (query) =>
      query.state.data?.wants.some((w) => w.search_status === 'searching')
        ? SHOP_SEARCH_POLL_MS
        : false,
  });
}

function useGapsMutation<V, R = unknown>(request: (variables: V) => Promise<R>) {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (variables: V) => {
      applySessionToken(session);
      return request(variables);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.wardrobeGaps }),
  });
}

export function useSetStaplesSet() {
  return useGapsMutation((staplesSet: StaplesSet | null) =>
    api.post('/wardrobe-gaps/staples-set', { staples_set: staplesSet })
  );
}

export interface NewWant {
  staple_key?: string;
  title?: string;
  type?: string | null;
  color?: string | null;
  notes?: string | null;
  status?: WantStatus;
}

export function useAddWant() {
  return useGapsMutation((want: NewWant) => api.post<Want>('/wardrobe-gaps/wants', want));
}

export function useSetWantStatus() {
  return useGapsMutation(({ id, status }: { id: string; status: WantStatus }) =>
    api.patch<Want>(`/wardrobe-gaps/wants/${id}`, { status })
  );
}

export function useRemoveWant() {
  return useGapsMutation((id: string) => api.delete(`/wardrobe-gaps/wants/${id}`));
}

// Ideas are only suggestions: nothing is stored until the owner adds one to the list.
export function useWardrobeIdeas() {
  const { data: session } = useSession();
  return useMutation({
    mutationFn: async () => {
      applySessionToken(session);
      return api.post<{ ideas: WardrobeIdea[] }>('/wardrobe-gaps/ideas');
    },
  });
}

export function useFindProducts() {
  return useGapsMutation((id: string) => api.post<Want>(`/wardrobe-gaps/wants/${id}/find`));
}

export function useChooseProduct() {
  return useGapsMutation(({ id, index }: { id: string; index: number }) =>
    api.post<Want>(`/wardrobe-gaps/wants/${id}/choose`, { index })
  );
}

export function useClearProducts() {
  return useGapsMutation((id: string) => api.delete<Want>(`/wardrobe-gaps/wants/${id}/results`));
}
