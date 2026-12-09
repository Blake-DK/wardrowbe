// Pages that became tabs of Outfits. Bookmarks and notification links keep working, and the
// query string (e.g. ?item= for Suggest) is passed on. Used by next.config.js.
module.exports = [
  { source: '/dashboard/suggest', destination: '/dashboard/outfits/plan', permanent: false },
  { source: '/dashboard/history', destination: '/dashboard/outfits/calendar', permanent: false },
  { source: '/dashboard/pairings', destination: '/dashboard/outfits/saved?filter=pairings', permanent: false },
  { source: '/dashboard/learning', destination: '/dashboard/outfits/insights', permanent: false },
  { source: '/dashboard/analytics', destination: '/dashboard/outfits/insights/statistics', permanent: false },
  { source: '/dashboard/achievements', destination: '/dashboard/outfits/insights/achievements', permanent: false },
];
