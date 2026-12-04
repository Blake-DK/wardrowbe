// Fills in the shop from the brand the owner types, using the shops "Find one" searches.

// Second-level labels under a country code (next.co.uk, rogueseason.com.au).
const SECOND_LEVEL = new Set(['co', 'com', 'org', 'net']);
// Shorter names only count when typed in full.
const MIN_PARTIAL = 4;

// The brand a shop's domain names: "en-ae.6thstreet.com" -> "6thstreet".
export function shopLabel(domain: string): string {
  const parts = domain.toLowerCase().split('.').slice(0, -1);
  if (parts.length > 1 && SECOND_LEVEL.has(parts[parts.length - 1])) parts.pop();
  return parts[parts.length - 1] ?? '';
}

function keys(brand: string): string[] {
  const plain = brand
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();
  const strip = (text: string) => text.replace(/[^a-z0-9]/g, '');
  const both = [strip(plain.replace(/&/g, 'and')), strip(plain)];
  return both.filter((key, index) => key && both.indexOf(key) === index);
}

// The first listed shop whose name matches the brand ("Marks & Spencer" -> marksandspencer.ae),
// or null. The list order decides between a brand's shops, so its local store goes first.
export function shopForBrand(brand: string, sites: string[]): string | null {
  const wanted = keys(brand);
  for (const site of sites) {
    const label = shopLabel(site);
    if (!label) continue;
    const matches = wanted.some(
      (key) =>
        key === label || (label.length >= MIN_PARTIAL && key.length > label.length && key.includes(label))
    );
    if (matches) return site;
  }
  return null;
}
