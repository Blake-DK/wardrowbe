// Pages that only make sense with the AI on. Insights itself is the learned style; its
// statistics and achievements pages work without the AI.
const AI_ROUTE_PREFIXES = ['/dashboard/outfits/plan'];
const AI_ROUTES_EXACT = ['/dashboard/outfits/insights'];

export function isAiRoute(pathname: string): boolean {
  return (
    AI_ROUTES_EXACT.includes(pathname) ||
    AI_ROUTE_PREFIXES.some((route) => pathname === route || pathname.startsWith(route + '/'))
  );
}

// Shown only while the server has the online photo search on.
export const PHOTO_MATCHING_ROUTE = '/dashboard/photo-matching';
