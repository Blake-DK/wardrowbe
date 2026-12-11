import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';

import { api } from '@/lib/api';
import { invalidateOutfitCaches } from '@/lib/hooks/cache-invalidation';
import { queryKeys } from '@/lib/hooks/query-keys';
import { useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';
import type { Outfit } from '@/lib/types';

export interface GroupBrief {
  formality: string | null;
  palette: string[];
  style_word: string | null;
}

export interface GroupLook {
  member_id: string;
  display_name: string;
  // Only the wearer answers their own look.
  is_you: boolean;
  outfit: Outfit | null;
  // Why no look could be made for this person this time.
  error_code: string | null;
}

export interface OutfitGroup {
  id: string;
  occasion: string;
  day: string;
  brief: GroupBrief;
  created_by: string | null;
  looks: GroupLook[];
}

export function useOutfitGroup(groupId: string) {
  const { status } = useSession();
  useSetTokenIfAvailable();
  return useQuery({
    queryKey: queryKeys.outfitGroup(groupId),
    queryFn: () => api.get<OutfitGroup>(`/outfit-groups/${groupId}`),
    enabled: !!groupId && status !== 'loading',
  });
}

function useGroupMutation<V>(request: (vars: V) => Promise<OutfitGroup>) {
  const queryClient = useQueryClient();
  useSetTokenIfAvailable();
  return useMutation({
    mutationFn: request,
    onSuccess: (group) => {
      // Show the answer at once, including looks that could not be made this time.
      queryClient.setQueryData(queryKeys.outfitGroup(group.id), group);
      invalidateOutfitCaches(queryClient);
    },
  });
}

export function useStartGroup() {
  return useGroupMutation(
    (payload: { member_ids: string[]; occasion: string; day: string; brief?: GroupBrief }) =>
      api.post<OutfitGroup>('/outfit-groups', payload)
  );
}

export function useEditGroupBrief(groupId: string) {
  return useGroupMutation((brief: GroupBrief) =>
    api.patch<OutfitGroup>(`/outfit-groups/${groupId}`, { brief })
  );
}

export function useGroupAgain(groupId: string) {
  return useGroupMutation((memberIds: string[]) =>
    api.post<OutfitGroup>(`/outfit-groups/${groupId}/again`, { member_ids: memberIds })
  );
}
