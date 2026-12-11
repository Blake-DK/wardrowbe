import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';

import { api } from '@/lib/api';
import { useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import type { Outfit } from '@/lib/hooks/use-outfits';
import type { OutfitWarning } from '@/lib/types';
import { queryKeys } from '@/lib/hooks/query-keys';
import { invalidateEveryItemWearCache } from '@/lib/hooks/cache-invalidation';

export interface StudioCreatePayload {
  items: string[];
  occasion: string;
  name?: string;
  scheduled_for?: string | null;
  mark_worn?: boolean;
  source_item_id?: string | null;
}

export function useCreateStudioOutfit() {
  const qc = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: (payload: StudioCreatePayload) =>
      api.post<Outfit>('/outfits/studio', payload),
    onSuccess: (_, payload) => {
      qc.invalidateQueries({ queryKey: queryKeys.outfits.all });
      qc.invalidateQueries({ queryKey: queryKeys.analytics.all });
      qc.invalidateQueries({ queryKey: queryKeys.learning.all });
      if (payload.mark_worn) invalidateEveryItemWearCache(qc);
    },
  });
}

// The outfit rules on an outfit before it is saved; Studio shows them as warnings.
export function useRuleWarnings(itemIds: string[], occasion: string | null) {
  const { status } = useSession();
  useSetTokenIfAvailable();
  return useQuery({
    queryKey: [...queryKeys.outfits.all, 'rules-check', itemIds, occasion] as const,
    queryFn: () =>
      api
        .post<{ warnings: OutfitWarning[] }>('/outfits/rules-check', { items: itemIds, occasion })
        .then((r) => r.warnings),
    enabled: status !== 'loading' && itemIds.length > 0 && !!occasion,
    staleTime: 30_000,
  });
}

export function useCloneToLookbook(sourceOutfitId: string) {
  const qc = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: (payload: { name: string }) =>
      api.post<Outfit>(`/outfits/${sourceOutfitId}/clone-to-lookbook`, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.outfits.all });
    },
  });
}

export function useWearToday(templateId: string) {
  const qc = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: (payload: { scheduled_for?: string | null }) =>
      api.post<Outfit>(`/outfits/${templateId}/wear-today`, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.outfits.all });
      qc.invalidateQueries({ queryKey: queryKeys.calendarOutfits.all });
      qc.invalidateQueries({ queryKey: queryKeys.outfit(templateId) });
      invalidateEveryItemWearCache(qc);
    },
  });
}

export interface OutfitWear {
  id: string;
  worn_on: string;
  // Set on a wear saved as a worn copy of the look (before wears were logged on the look).
  copy_outfit_id: string | null;
  rating: number | null;
  logged_by_id?: string | null;
}

export function useOutfitWears(outfitId: string, enabled: boolean) {
  const { status } = useSession();
  useSetTokenIfAvailable();
  return useQuery({
    queryKey: queryKeys.outfitWears(outfitId),
    queryFn: () => api.get<{ wears: OutfitWear[] }>(`/outfits/${outfitId}/wears`),
    enabled: enabled && !!outfitId && status !== 'loading',
  });
}

export function useRemoveOutfitWear(outfitId: string) {
  const qc = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: (wearId: string) => api.delete(`/outfits/${outfitId}/wears/${wearId}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.outfit(outfitId) });
      qc.invalidateQueries({ queryKey: queryKeys.outfits.all });
      qc.invalidateQueries({ queryKey: queryKeys.calendarOutfits.all });
      invalidateEveryItemWearCache(qc);
    },
  });
}

export interface PatchOutfitPayload {
  name?: string;
  items?: string[];
  // An empty string clears the notes.
  notes?: string;
}

export function usePatchOutfit() {
  const qc = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: PatchOutfitPayload }) =>
      api.patch<Outfit>(`/outfits/${id}`, payload),
    onSuccess: (updated, { id }) => {
      // Show the saved outfit at once rather than the old one until the refetch lands.
      qc.setQueryData(queryKeys.outfit(id), updated);
      qc.invalidateQueries({ queryKey: queryKeys.outfit(id) });
      qc.invalidateQueries({ queryKey: queryKeys.outfits.all });
    },
  });
}
