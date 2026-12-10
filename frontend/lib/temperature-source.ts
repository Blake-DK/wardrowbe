import type { Preferences } from '@/lib/types';

// Cold and hot shown in Settings come from the person's location until they change one. Saving
// the rest of the form must not turn those shown values into the person's own, so they are left
// out unless the person changed them.
export function preferencesToSave(
  formData: Partial<Preferences>,
  saved: Preferences | undefined,
): Partial<Preferences> {
  const { temperature_source: _source, ...payload } = formData;
  if (
    saved &&
    saved.temperature_source !== 'own' &&
    payload.cold_threshold === saved.cold_threshold &&
    payload.hot_threshold === saved.hot_threshold
  ) {
    delete payload.cold_threshold;
    delete payload.hot_threshold;
  }
  return payload;
}
