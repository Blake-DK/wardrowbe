'use client';

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { useSetTokenIfAvailable, applySessionToken } from '@/lib/hooks/use-session-token';
import { Preferences } from '@/lib/types';
import { queryKeys } from '@/lib/hooks/query-keys';

export function usePreferences() {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.preferences,
    queryFn: () => api.get<Preferences>('/users/me/preferences'),
    enabled: status !== 'loading',
  });
}

export function useUpdatePreferences() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: (data: Partial<Preferences>) => {
      applySessionToken(session);
      return api.patch<Preferences>('/users/me/preferences', data);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.preferences });
    },
  });
}

export function useResetPreferences() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: () => {
      applySessionToken(session);
      return api.post<Preferences>('/users/me/preferences/reset');
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.preferences });
    },
  });
}

export function useSetItemExcluded() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: ({ itemId, excluded }: { itemId: string; excluded: boolean }) => {
      applySessionToken(session);
      const path = `/users/me/preferences/excluded-items/${itemId}`;
      return excluded
        ? api.post<{ excluded_item_ids: string[] }>(path)
        : api.delete<{ excluded_item_ids: string[] }>(path);
    },
    // Settled, so a lost response after a saved change still reconciles the switch.
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.preferences });
      queryClient.invalidateQueries({ queryKey: queryKeys.learning.all });
    },
  });
}

interface AITestResult {
  status: 'connected' | 'error';
  available_models?: string[];
  vision_models?: string[];
  text_models?: string[];
  error?: string;
  error_code?: string;
  params?: Record<string, string | number>;
}

export function useTestAIEndpoint() {
  const { data: session } = useSession();

  return useMutation({
    // Without a typed key (undefined) the server tests with the saved key of endpoint `id`, if the URL
    // still matches. An empty key, as after "Remove key", tests without one.
    mutationFn: ({ url, id, api_key }: { url: string; id?: string | null; api_key?: string }) => {
      applySessionToken(session);
      return api.post<AITestResult>('/users/me/preferences/test-ai-endpoint', {
        url,
        id: id ?? undefined,
        api_key,
      });
    },
  });
}

export interface WashType {
  type: string;
  // The built-in number; the category's own number, when set, stands in for it.
  default: number;
  own: number | null;
  items: number;
}

export interface WashCategory {
  // null groups the types outside the built-in list, which are set one by one.
  category: string | null;
  own: number | null;
  items: number;
  types: WashType[];
}

export interface WashNumbers {
  categories: Record<string, number>;
  types: Record<string, number>;
}

export function useWashSettings() {
  const { status } = useSession();
  useSetTokenIfAvailable();

  return useQuery({
    queryKey: queryKeys.washSettings,
    queryFn: () => api.get<{ categories: WashCategory[] }>('/users/me/preferences/wash'),
    enabled: status !== 'loading',
  });
}

export function useSaveWashSettings() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: (numbers: WashNumbers) => {
      applySessionToken(session);
      return api.patch<{ categories: WashCategory[] }>('/users/me/preferences/wash', numbers);
    },
    onSuccess: (data) => {
      queryClient.setQueryData(queryKeys.washSettings, data);
      // Items show their wash count and "needs a wash" from these numbers.
      queryClient.invalidateQueries({ queryKey: queryKeys.items.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.everyItem });
    },
  });
}
