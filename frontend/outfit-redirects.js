// Old addresses keep working: bookmarks, notification links and the pages that became tabs.
// The query string (e.g. ?item= for Suggest) is passed on. Used by next.config.js.
module.exports = [
  { source: '/dashboard/suggest', destination: '/dashboard/outfits/plan', permanent: false },
  { source: '/dashboard/history', destination: '/dashboard/outfits/calendar', permanent: false },
  { source: '/dashboard/pairings', destination: '/dashboard/outfits/saved?filter=pairings', permanent: false },
  { source: '/dashboard/learning', destination: '/dashboard/insights', permanent: false },
  { source: '/dashboard/analytics', destination: '/dashboard/insights', permanent: false },
  // Achievements was removed; Statistics became a section of the one Insights page.
  { source: '/dashboard/achievements', destination: '/dashboard/insights', permanent: false },
  { source: '/dashboard/insights/achievements', destination: '/dashboard/insights', permanent: false },
  { source: '/dashboard/insights/statistics', destination: '/dashboard/insights', permanent: false },
  // Insights was briefly a tab of Outfits.
  { source: '/dashboard/outfits/insights/:path*', destination: '/dashboard/insights', permanent: false },
];
