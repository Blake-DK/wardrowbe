// Pages that only make sense with the AI on. Insights opens on Statistics instead of the
// learned style while the AI is off (app/dashboard/insights/layout.tsx).
const AI_ROUTE_PREFIXES = ['/dashboard/outfits/plan'];

export function isAiRoute(pathname: string): boolean {
  return AI_ROUTE_PREFIXES.some((route) => pathname === route || pathname.startsWith(route + '/'));
}

// Shown only while the server has the online photo search on.
export const PHOTO_MATCHING_ROUTE = '/dashboard/photo-matching';
