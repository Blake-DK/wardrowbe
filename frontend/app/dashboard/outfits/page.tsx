'use client';

import { Suspense, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { OUTFIT_TABS, outfitsHome } from '@/lib/outfit-routes';

// /dashboard/outfits opens the first tab. Links from before the tabs carried ?view=calendar or
// ?filter=, which now belong to Calendar and Saved.
function OutfitsRedirect() {
  const router = useRouter();
  const params = useSearchParams();
  const aiUiEnabled = useAiUiEnabled();

  useEffect(() => {
    if (params.get('view') === 'calendar') {
      router.replace(OUTFIT_TABS.calendar);
    } else if (params.get('filter')) {
      router.replace(`${OUTFIT_TABS.saved}?${params}`);
    } else if (aiUiEnabled !== undefined) {
      router.replace(outfitsHome(aiUiEnabled));
    }
  }, [params, aiUiEnabled, router]);

  return null;
}

export default function OutfitsPage() {
  return (
    <Suspense fallback={null}>
      <OutfitsRedirect />
    </Suspense>
  );
}
