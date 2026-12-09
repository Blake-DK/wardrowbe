// Old addresses keep working: bookmarks, notification links and the pages that became tabs.
// The query string (e.g. ?item= for Suggest) is passed on. Used by next.config.js.
module.exports = [
  { source: '/dashboard/suggest', destination: '/dashboard/outfits/plan', permanent: false },
  { source: '/dashboard/history', destination: '/dashboard/outfits/calendar', permanent: false },
  { source: '/dashboard/pairings', destination: '/dashboard/outfits/saved?filter=pairings', permanent: false },
  { source: '/dashboard/learning', destination: '/dashboard/insights', permanent: false },
  { source: '/dashboard/analytics', destination: '/dashboard/insights/statistics', permanent: false },
  { source: '/dashboard/achievements', destination: '/dashboard/insights/achievements', permanent: false },
  // Insights was briefly a tab of Outfits.
  { source: '/dashboard/outfits/insights/:path*', destination: '/dashboard/insights/:path*', permanent: false },
];
