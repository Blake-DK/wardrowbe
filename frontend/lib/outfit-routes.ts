// Where each part of the Outfits area lives.
export const OUTFIT_TABS = {
  plan: '/dashboard/outfits/plan',
  calendar: '/dashboard/outfits/calendar',
  saved: '/dashboard/outfits/saved',
  insights: '/dashboard/outfits/insights',
  statistics: '/dashboard/outfits/insights/statistics',
  achievements: '/dashboard/outfits/insights/achievements',
} as const;

export const STUDIO_ROUTE = '/dashboard/outfits/new';

// The first tab: Plan, or Saved while the AI is off.
export function outfitsHome(aiUiEnabled: boolean | undefined): string {
  return aiUiEnabled === false ? OUTFIT_TABS.saved : OUTFIT_TABS.plan;
}
