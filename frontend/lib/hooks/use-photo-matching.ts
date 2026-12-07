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
  MatchingItem,
  MatchingPage,
  MatchingSection,
  MatchingSummary,
  NotFoundRow,
  SearchLog,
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

// What the item's last finished photo search did; fetched once the owner opens it.
export function useSearchLog(itemId: string, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.photoMatching.searchLog(itemId),
    queryFn: () => api.get<SearchLog>(`/photo-matching/items/${itemId}/search-log`),
    enabled,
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

// Multipart POST through the Next.js proxy, with the session token when there is one.
async function postForm<R>(path: string, form: FormData, token?: string | null): Promise<R> {
  const headers: Record<string, string> = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const response = await fetch(`${API_BASE_PATH}${path}`, {
    method: 'POST',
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

function appendFields(form: FormData, fields: Array<[string, string | undefined]>) {
  for (const [name, value] of fields) {
    if (value && value.trim()) form.append(name, value.trim());
  }
}

export function useSearchAgain() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (input: SearchAgainInput) => {
      const form = new FormData();
      appendFields(form, [
        ['brand', input.brand],
        ['shop', input.shop],
        ['product_name', input.productName],
        ['product_url', input.productUrl],
        ['notes', input.notes],
      ]);
      if (input.label) form.append('label', input.label);
      return postForm<{ state: 'searching' }>(
        `/photo-matching/items/${input.itemId}/search`,
        form,
        session?.accessToken || getAccessToken()
      );
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
    },
  });
}

// The item was matched to the wrong product: drop that match and search from this page.
export function useRematchFromLink() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (input: { itemId: string; productUrl: string }) => {
      const form = new FormData();
      appendFields(form, [['product_url', input.productUrl]]);
      return postForm<{ state: 'searching' }>(
        `/photo-matching/items/${input.itemId}/rematch`,
        form,
        session?.accessToken || getAccessToken()
      );
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.items.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
    },
  });
}

// What Scan the label read on a tag; null where the tag does not say.
export interface LabelFields {
  brand: string | null;
  product_name: string | null;
  article_number: string | null;
  colour: string | null;
  size: string | null;
  material: string | null;
  shop: string | null;
  item_type: string | null;
  primary_color: string | null;
  // From the tag's QR code and barcode.
  product_url?: string | null;
  barcode?: string | null;
}

export function useReadLabel() {
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (label: File) => {
      const form = new FormData();
      form.append('label', label);
      return postForm<LabelFields>(
        '/photo-matching/label/read',
        form,
        session?.accessToken || getAccessToken()
      );
    },
  });
}

export interface AddFromLabelInput {
  label: File;
  // Without it the tag photo is used until the search finds the shop's photo.
  image?: File;
  type?: string;
  name?: string;
  brand?: string;
  primaryColor?: string;
  productName?: string;
  articleNumber?: string;
  colour?: string;
  size?: string;
  material?: string;
  shop?: string;
}

export function useAddFromLabel() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (input: AddFromLabelInput) => {
      const form = new FormData();
      if (input.image) form.append('image', input.image);
      form.append('label', input.label);
      appendFields(form, [
        ['type', input.type],
        ['name', input.name],
        ['brand', input.brand],
        ['primary_color', input.primaryColor],
        ['product_name', input.productName],
        ['article_number', input.articleNumber],
        ['colour', input.colour],
        ['size', input.size],
        ['material', input.material],
        ['shop', input.shop],
      ]);
      return postForm<Item>(
        '/photo-matching/label/items',
        form,
        session?.accessToken || getAccessToken()
      );
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.items.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
    },
  });
}

// One piece of clothing Scan a receipt read, with the owner's items that may be it.
export interface ReceiptLine {
  description: string | null;
  brand: string | null;
  article_number: string | null;
  colour: string | null;
  size: string | null;
  price: string | null;
  item_type: string | null;
  primary_color: string | null;
  matches: MatchingItem[];
  suggested_item_id: string | null;
}

export interface ReceiptRead {
  shop: string | null;
  purchase_date: string | null;
  currency: string | null;
  lines: ReceiptLine[];
}

export type ReceiptLineState = 'searching' | 'has_photos' | 'running' | 'not_found' | 'failed';

export function useReadReceipt() {
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async (receipt: File) => {
      const form = new FormData();
      form.append('receipt', receipt);
      return postForm<ReceiptRead>(
        '/photo-matching/receipt/read',
        form,
        session?.accessToken || getAccessToken()
      );
    },
  });
}

export interface ApplyReceiptInput {
  shop: string | null;
  purchase_date: string | null;
  lines: Array<
    Pick<
      ReceiptLine,
      | 'description'
      | 'brand'
      | 'article_number'
      | 'colour'
      | 'size'
      | 'price'
      | 'item_type'
      | 'primary_color'
    > & {
      // Without an item, a new item is added for the line.
      item_id: string | null;
      // Whose wardrobe the line goes to; the signed-in person when null.
      user_id: string | null;
    }
  >;
  // The receipt photo: a copy stands in for each new item's photo until its search finds one.
  receipt: File;
}

export function useApplyReceipt() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async ({ receipt, ...data }: ApplyReceiptInput) => {
      const form = new FormData();
      form.append('data', JSON.stringify(data));
      if (data.lines.some((line) => line.item_id === null)) form.append('receipt', receipt);
      return postForm<{ results: Array<{ item_id: string | null; state: ReceiptLineState }> }>(
        '/photo-matching/receipt/apply',
        form,
        session?.accessToken || getAccessToken()
      );
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.items.all });
      queryClient.invalidateQueries({ queryKey: queryKeys.photoMatching.all });
    },
  });
}
