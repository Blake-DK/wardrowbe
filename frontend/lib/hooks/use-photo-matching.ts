'use client';

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import {
  api,
  API_BASE_PATH,
  apiErrorFromBody,
  getAccessToken,
  networkErrorNow,
} from '@/lib/api';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import { queryKeys } from '@/lib/hooks/query-keys';
import { invalidatePrimaryImageQueries } from '@/lib/hooks/cache-invalidation';
import type {
  Item,
  MatchingPage,
  MatchingSection,
  MatchingSummary,
  NotFoundRow,
  SwappedRow,
  WaitingRow,
} from '@/lib/types';

// How often the page checks on searches the owner started.
export const SEARCHING_POLL_MS = 4000;
const PAGE_SIZE = 100;

type SectionRow<S extends MatchingSection> = S extends 'swapped'
  ? SwappedRow
  : S extends 'waiting'
    ? WaitingRow
    : NotFoundRow;

export function usePhotoMatchingSummary(enabled: boolean) {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.photoMatching.summary,
    queryFn: () => api.get<MatchingSummary>('/photo-matching/summary'),
    enabled: enabled && status !== 'loading',
    refetchInterval: (query) =>
      (query.state.data?.searching ?? 0) > 0 ? SEARCHING_POLL_MS : false,
  });
}

export function usePhotoMatchingSection<S extends MatchingSection>(section: S, enabled: boolean) {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.photoMatching.section(section),
    queryFn: () =>
      api.get<MatchingPage<SectionRow<S>>>(`/photo-matching/${section}`, {
        params: { limit: String(PAGE_SIZE) },
      }),
    enabled: enabled && status !== 'loading',
    // While a search the owner started is running, keep checking so the row moves on by itself.
    refetchInterval: (query) =>
      (query.state.data?.rows as NotFoundRow[] | undefined)?.some(
        (row) => 'state' in row && row.state === 'searching'
      )
        ? SEARCHING_POLL_MS
        : false,
  });
}

function useMatchingMutation<V, R>(
  request: (variables: V) => Promise<R>,
  itemIdOf: (variables: V, result: R) => string | undefined
) {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (variables: V) => {
      applySessionToken(session);
      return request(variables);
    },
    onSuccess: (result, variables) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
      const itemId = itemIdOf(variables, result);
      if (itemId) invalidatePrimaryImageQueries(queryClient, itemId);
    },
  });
}

export function useKeepSwap() {
  return useMatchingMutation(
    (suggestionId: string) => api.post<void>(`/photo-matching/swapped/${suggestionId}/keep`),
    () => undefined
  );
}

export function useUndoSwap() {
  return useMatchingMutation(
    (suggestionId: string) => api.post<Item>(`/photo-matching/swapped/${suggestionId}/undo`),
    (_, item) => item?.id
  );
}

export function useChooseOption() {
  return useMatchingMutation(
    ({ suggestionId, photoId }: { suggestionId: string; photoId: string }) =>
      api.post<Item>(`/photo-matching/waiting/${suggestionId}/choose`, { photo_id: photoId }),
    (_, item) => item?.id
  );
}

export function useNoneOfThese() {
  return useMatchingMutation(
    (suggestionId: string) => api.post<void>(`/photo-matching/waiting/${suggestionId}/none`),
    () => undefined
  );
}

export interface SearchAgainInput {
  itemId: string;
  brand?: string;
  shop?: string;
  productName?: string;
  productUrl?: string;
  notes?: string;
  label?: File | null;
}

export function useSearchAgain() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (input: SearchAgainInput) => {
      const token = session?.accessToken || getAccessToken();
      const form = new FormData();
      const fields: Array<[string, string | undefined]> = [
        ['brand', input.brand],
        ['shop', input.shop],
        ['product_name', input.productName],
        ['product_url', input.productUrl],
        ['notes', input.notes],
      ];
      for (const [name, value] of fields) {
        if (value && value.trim()) form.append(name, value.trim());
      }
      if (input.label) form.append('label', input.label);

      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const response = await fetch(
        `${API_BASE_PATH}/photo-matching/items/${input.itemId}/search`,
        { method: 'POST', body: form, credentials: 'include', headers }
      ).catch(() => {
        throw networkErrorNow();
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw apiErrorFromBody(response.status, data);
      }
      return response.json() as Promise<{ state: 'searching' }>;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
    },
  });
}
