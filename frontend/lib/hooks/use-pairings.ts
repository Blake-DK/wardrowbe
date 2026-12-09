'use client';

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import { api } from '@/lib/api';
import { applySessionToken } from '@/lib/hooks/use-session-token';
import type { GeneratePairingsResponse } from '@/lib/types';
import { queryKeys } from '@/lib/hooks/query-keys';

export function useGeneratePairings() {
  const queryClient = useQueryClient();
  const { data: session } = useSession();

  return useMutation({
    mutationFn: async ({
      itemId,
      numPairings = 3,
    }: {
      itemId: string;
      numPairings?: number;
    }) => {
      applySessionToken(session);
      return api.post<GeneratePairingsResponse>(`/pairings/generate/${itemId}`, {
        num_pairings: numPairings,
      });
    },
    // The outfits built around the item are listed with every other outfit.
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.outfits.all });
    },
  });
}
