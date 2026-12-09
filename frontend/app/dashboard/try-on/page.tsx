'use client';

import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { TryOnView } from '@/components/try-on';

function TryOnPageContent() {
  const searchParams = useSearchParams();
  return <TryOnView initialItemId={searchParams.get('item')} />;
}

// useSearchParams needs a Suspense boundary for the page to build.
export default function TryOnPage() {
  return (
    <Suspense fallback={null}>
      <TryOnPageContent />
    </Suspense>
  );
}
