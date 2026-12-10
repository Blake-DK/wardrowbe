const MS_PER_DAY = 24 * 60 * 60 * 1000;

// Whole days until a deleted item is deleted for good; 0 on its last day.
export function daysLeft(purgeAt: string | null, now: Date = new Date()): number | null {
  if (!purgeAt) return null;
  return Math.max(0, Math.ceil((new Date(purgeAt).getTime() - now.getTime()) / MS_PER_DAY));
}
