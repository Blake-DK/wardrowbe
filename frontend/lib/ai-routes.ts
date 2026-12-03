const AI_ROUTES = ['/dashboard/suggest', '/dashboard/pairings', '/dashboard/learning'];

export function isAiRoute(pathname: string): boolean {
  return AI_ROUTES.some((route) => pathname === route || pathname.startsWith(route + '/'));
}

// Shown only while the server has the online photo search on.
export const PHOTO_MATCHING_ROUTE = '/dashboard/photo-matching';
