// Where each part of the Outfits area lives.
export const OUTFIT_TABS = {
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

// The first tab: Plan, or Saved while the AI is off.
export function outfitsHome(aiUiEnabled: boolean | undefined): string {
  return aiUiEnabled === false ? OUTFIT_TABS.saved : OUTFIT_TABS.plan;
}
