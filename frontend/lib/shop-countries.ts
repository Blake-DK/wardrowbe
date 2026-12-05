// The countries the Shopping list can shop in (backend app/utils/shop_countries.py).
export const SHOP_COUNTRIES = [
  'AE', 'SA', 'QA', 'KW', 'BH', 'OM', 'GB', 'IE', 'US', 'CA',
  'AU', 'NZ', 'FR', 'DE', 'IT', 'ES', 'NL', 'IN', 'SG', 'JP',
] as const;

// The country's name in the page's language.
export function countryName(code: string, locale: string): string {
  try {
    return new Intl.DisplayNames([locale], { type: 'region' }).of(code) ?? code;
  } catch {
    return code;
  }
}
