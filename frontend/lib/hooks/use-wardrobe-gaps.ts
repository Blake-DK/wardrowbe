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
}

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
  });
}

function useGapsMutation<V>(request: (variables: V) => Promise<unknown>) {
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
