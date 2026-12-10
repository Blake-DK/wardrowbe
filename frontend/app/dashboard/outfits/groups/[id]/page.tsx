'use client';

import { useParams } from 'next/navigation';
import { OutfitGroupView } from '@/components/outfits/outfit-group-view';

export default function OutfitGroupPage() {
  const params = useParams<{ id: string }>();
  return <OutfitGroupView groupId={params.id} />;
}
