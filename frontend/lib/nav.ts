'use client';

import {
  Bell,
  Copy,
  HeartHandshake,
  Home,
  LayoutGrid,
  Lightbulb,
  ListChecks,
  ScanSearch,
  Settings,
  Shirt,
  ShoppingBag,
  Users,
  Wand2,
  type LucideIcon,
} from 'lucide-react';
import { useTranslations } from 'next-intl';
import { PHOTO_MATCHING_ROUTE } from '@/lib/ai-routes';
import { usePhotoSearchEnabled } from '@/lib/hooks/use-features';
import { useTryOnAvailable } from '@/lib/hooks/use-try-on';
import { INSIGHTS_ROUTE } from '@/lib/outfit-routes';

export interface NavEntry {
  name: string;
  href: string;
  icon: LucideIcon;
}

const TRY_ON_ROUTE = '/dashboard/try-on';
export const OUTFITS_ROUTE = '/dashboard/outfits';
export const SHOPPING_LIST_ROUTE = '/dashboard/shopping-list';

// The sidebar and the phone drawer list the same pages.
export function useNavigation(): { primary: NavEntry[]; secondary: NavEntry[] } {
  const t = useTranslations('nav');
  const photoSearchEnabled = usePhotoSearchEnabled();
  const tryOnAvailable = useTryOnAvailable();

  const primary = [
    { name: t('dashboard'), href: '/dashboard', icon: Home },
    { name: t('wardrobe'), href: '/dashboard/wardrobe', icon: Shirt },
    { name: t('outfits'), href: OUTFITS_ROUTE, icon: LayoutGrid },
    { name: t('insights'), href: INSIGHTS_ROUTE, icon: Lightbulb },
    { name: t('familyFeed'), href: '/dashboard/family/feed', icon: HeartHandshake },
    { name: t('shoppingList'), href: SHOPPING_LIST_ROUTE, icon: ShoppingBag },
    { name: t('wardrobeGaps'), href: '/dashboard/gaps', icon: ListChecks },
    { name: t('tryOn'), href: TRY_ON_ROUTE, icon: Wand2 },
    { name: t('photoMatching'), href: PHOTO_MATCHING_ROUTE, icon: ScanSearch },
    { name: t('duplicates'), href: '/dashboard/duplicates', icon: Copy },
  ]
    .filter((item) => photoSearchEnabled || item.href !== PHOTO_MATCHING_ROUTE)
    .filter((item) => tryOnAvailable || item.href !== TRY_ON_ROUTE);

  const secondary = [
    { name: t('family'), href: '/dashboard/family', icon: Users },
    { name: t('notifications'), href: '/dashboard/notifications', icon: Bell },
    { name: t('settings'), href: '/dashboard/settings', icon: Settings },
  ];

  return { primary, secondary };
}
