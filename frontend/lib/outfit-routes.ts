// Where each part of the Outfits area lives.
export const OUTFIT_TABS = {
  week: '/dashboard/outfits/week',
  // Not a tab any more: the Week view links to it for the fuller Suggest form.
  plan: '/dashboard/outfits/plan',
  calendar: '/dashboard/outfits/calendar',
  saved: '/dashboard/outfits/saved',
} as const;

// Insights has its own sidebar entry, with these three sections.
export const INSIGHTS = {
  style: '/dashboard/insights',
  statistics: '/dashboard/insights/statistics',
  achievements: '/dashboard/insights/achievements',
} as const;

export const STUDIO_ROUTE = '/dashboard/outfits/new';

// Outfits opens on the Week view, with or without the AI (its Suggest buttons need the AI).
export function outfitsHome(): string {
  return OUTFIT_TABS.week;
}
