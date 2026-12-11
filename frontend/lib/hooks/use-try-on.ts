'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { useActingAs } from '@/lib/act-as';
import {
  API_BASE_PATH,
  api,
  apiErrorFromBody,
  getAccessToken,
  networkErrorNow,
} from '@/lib/api';
import { useTryOnEnabled } from '@/lib/hooks/use-features';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { queryKeys } from '@/lib/hooks/query-keys';
import { ITEM_ROLE } from '@/lib/generated/garment-vocabulary';

export type TryOnCategory = 'upper' | 'lower' | 'overall';
export type TryOnArms = 'keep' | 'repaint';
export type TryOnStatus = 'pending' | 'processing' | 'completed' | 'failed';

export const TRY_ON_CATEGORIES: TryOnCategory[] = ['upper', 'lower', 'overall'];
export const TRY_ON_ARMS: TryOnArms[] = ['repaint', 'keep'];

// The layers an item takes when several are tried on together: one top, one bottom, one sweater
// and one jacket. A dress takes the top and the bottom; a suit takes them and the jacket too.
// Empty for shoes, bags and the like. The API checks the same (services/try_on.LAYERS_BY_ROLE).
const LAYERS_BY_ROLE: Record<string, readonly string[]> = {
  base_top: ['top'],
  bottom: ['bottom'],
  full_body: ['top', 'bottom'],
  suit: ['top', 'bottom', 'outer'],
  mid_layer: ['mid'],
  outer_layer: ['outer'],
};

export function tryOnLayers(type: string | null | undefined): readonly string[] {
  return LAYERS_BY_ROLE[ITEM_ROLE[(type ?? '').toLowerCase()] ?? ''] ?? [];
}

export interface TryOnPhoto {
  image_url: string;
  medium_url: string | null;
  updated_at: string | null;
}

export interface TryOn {
  id: string;
  item_id: string | null;
  item_name: string | null;
  garment_url: string | null;
  category: TryOnCategory;
  arms: TryOnArms;
  status: TryOnStatus;
  error_code: string | null;
  result_url: string | null;
  result_medium_url: string | null;
  duration_seconds: number | null;
  created_at: string;
  completed_at: string | null;
}

// Multipart request with the session token, as in use-photo-matching (which only POSTs).
async function sendForm<R>(
  path: string,
  form: FormData,
  token: string | null | undefined,
  method: 'POST' | 'PUT' = 'POST'
): Promise<R> {
  const headers: Record<string, string> = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const response = await fetch(`${API_BASE_PATH}${path}`, {
    method,
    body: form,
    credentials: 'include',
    headers,
  }).catch(() => {
    throw networkErrorNow();
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw apiErrorFromBody(response.status, data);
  }
  return response.json() as Promise<R>;
}

export function isRunning(tryOn: { status: TryOnStatus }): boolean {
  return tryOn.status === 'pending' || tryOn.status === 'processing';
}

// Try-on shows only when the server has it set up, and never while acting as a family member:
// the photos are of the person's own body.
export function useTryOnAvailable(): boolean {
  const enabled = useTryOnEnabled();
  const acting = useActingAs();
  return enabled && acting === null;
}

function useReady() {
  const { status } = useSession();
  useSetTokenIfAvailable();
  return useTryOnAvailable() && status !== 'loading';
}

export function useTryOnPhoto() {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.tryOn.photo,
    queryFn: () => api.get<TryOnPhoto | null>('/users/me/try-on-photo'),
    enabled: ready,
  });
}

function useToken() {
  const { data: session } = useSession();
  return () => {
    applySessionToken(session);
    return session?.accessToken || getAccessToken();
  };
}

export function useSetTryOnPhoto() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('image', file);
      return sendForm<TryOnPhoto>('/users/me/try-on-photo', form, token(), 'PUT');
    },
    onSuccess: (photo) => queryClient.setQueryData(queryKeys.tryOn.photo, photo),
  });
}

export function useRemoveTryOnPhoto() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: () => {
      token();
      return api.delete('/users/me/try-on-photo');
    },
    onSuccess: () => queryClient.setQueryData(queryKeys.tryOn.photo, null),
  });
}

// The history, newest first; polls while a try-on is still rendering.
export function useTryOns(category: TryOnCategory | 'all' = 'all') {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.tryOn.list(category),
    queryFn: () =>
      api.get<TryOn[]>('/try-on', category === 'all' ? undefined : { params: { category } }),
    enabled: ready,
    refetchInterval: (query) => (query.state.data?.some(isRunning) ? 3000 : false),
  });
}

// The category and arms setting the server picks for an item; null when it cannot be tried on.
export function useTryOnDefaults(itemId: string | null) {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.tryOn.defaults(itemId ?? ''),
    queryFn: () =>
      api.get<{ category: TryOnCategory; arms: TryOnArms } | null>(
        `/try-on/items/${itemId}/defaults`
      ),
    enabled: ready && !!itemId,
  });
}

export interface StartTryOnInput {
  itemId?: string;
  garment?: File;
  category?: TryOnCategory;
  arms?: TryOnArms;
}

export function useStartTryOn() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: (input: StartTryOnInput) => {
      const form = new FormData();
      if (input.itemId) form.append('item_id', input.itemId);
      if (input.garment) form.append('garment', input.garment);
      if (input.category) form.append('category', input.category);
      if (input.arms) form.append('arms', input.arms);
      return sendForm<TryOn>('/try-on', form, token());
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.tryOn.all }),
  });
}

export function useDeleteTryOn() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: (id: string) => {
      token();
      return api.delete(`/try-on/${id}`);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.tryOn.all }),
  });
}

// Whole-outfit try-on: each clothing garment rendered in turn onto the person's photo.
export interface OutfitTryOn {
  id: string;
  // Null for items picked together on the Try on page.
  outfit_id: string | null;
  // The picked items' names, in the order picked (empty for a saved look).
  item_names: string[];
  status: TryOnStatus;
  garments: number;
  done: number;
  current_item_id: string | null;
  failed_item_id: string | null;
  error_code: string | null;
  // The finished image, or the last good one after a failure.
  result_url: string | null;
  result_medium_url: string | null;
  duration_seconds: number | null;
  created_at: string;
  completed_at: string | null;
}

// The latest whole-outfit try-on of an outfit (null when there is none); polls while it renders.
export function useOutfitTryOn(outfitId: string, enabled = true) {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.tryOn.outfit(outfitId),
    queryFn: () => api.get<OutfitTryOn | null>(`/try-on/outfits/${outfitId}`),
    enabled: ready && enabled && !!outfitId,
    refetchInterval: (query) => (query.state.data && isRunning(query.state.data) ? 5000 : false),
  });
}

export function useStartOutfitTryOn(outfitId: string) {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: () => {
      token();
      return api.post<OutfitTryOn>(`/try-on/outfits/${outfitId}`);
    },
    onSuccess: (row) => queryClient.setQueryData(queryKeys.tryOn.outfit(outfitId), row),
  });
}

// Deletes the look's try-on pictures, files included.
export function useDeleteOutfitTryOn(outfitId: string) {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: () => {
      token();
      return api.delete(`/try-on/outfits/${outfitId}`);
    },
    onSuccess: () => queryClient.setQueryData(queryKeys.tryOn.outfit(outfitId), null),
  });
}

// Several items picked on the Try on page and tried on together, newest first; polls while one
// renders.
export function usePickedTryOns() {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.tryOn.picked,
    queryFn: () => api.get<OutfitTryOn[]>('/try-on-picks'),
    enabled: ready,
    refetchInterval: (query) => (query.state.data?.some(isRunning) ? 5000 : false),
  });
}

export function useStartPickedTryOn() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: (itemIds: string[]) => {
      token();
      return api.post<OutfitTryOn>('/try-on-picks', { item_ids: itemIds });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.tryOn.picked }),
  });
}

export function useDeletePickedTryOn() {
  const queryClient = useQueryClient();
  const token = useToken();
  return useMutation({
    mutationFn: (id: string) => {
      token();
      return api.delete(`/try-on-picks/${id}`);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.tryOn.picked }),
  });
}
