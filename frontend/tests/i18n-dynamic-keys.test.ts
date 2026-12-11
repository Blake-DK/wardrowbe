import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { OCCASION_VALUES } from '@/lib/generated/garment-vocabulary';
import { CLOTHING_COLORS, CLOTHING_SUBTYPES, CLOTHING_TYPES, OUTFIT_STATUSES } from '@/lib/types';
import { SUPPORTED_LOCALES } from '@/lib/i18n/locales';
import { CHIP_LABEL_KEYS } from '@/lib/saved-filters';
import { RULE_WARNING_CODES } from '@/lib/studio/rule-warnings';

// scripts/i18n-keys.mjs resolves t('literal') call sites, but several components build the key at
// runtime, e.g. t(`status.${status}`) or t(ct.value). Those are invisible to static analysis and
// render a raw key path for any value missing from the catalog, so they are asserted here instead.

const MESSAGES = resolve(__dirname, '..', 'messages');

function flatten(obj: Record<string, unknown>, prefix = ''): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) Object.assign(out, flatten(v as Record<string, unknown>, path));
    else out[path] = v;
  }
  return out;
}

function loadLocale(locale: string): Record<string, unknown> {
  const dir = join(MESSAGES, locale);
  const flat: Record<string, unknown> = {};
  for (const file of readdirSync(dir).filter((f) => f.endsWith('.json'))) {
    const ns = file.slice(0, -5);
    for (const [k, v] of Object.entries(flatten(JSON.parse(readFileSync(join(dir, file), 'utf8'))))) {
      flat[`${ns}.${k}`] = v;
    }
  }
  return flat;
}

const en = loadLocale('en');

// Mirrors of module-private lists. Importing them would pull whole page components into jsdom, so
// they are duplicated here; if one of these lists changes at its source, this test must change too.
const NOTIFICATION_DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'] as const;
const CALENDAR_WEEKDAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const;
const WARDROBE_SORTS = [
  'newestFirst', 'oldestFirst', 'recentlyWorn', 'leastRecentlyWorn',
  'mostWorn', 'leastWorn', 'nameAZ', 'nameZA',
] as const;
const BODY_FIELDS = ['height', 'weight', 'chest', 'waist', 'hips', 'inseam'] as const;
const SIZE_FIELDS = ['shirt_size', 'pants_size', 'dress_size', 'shoe_size'] as const;
const STYLE_VALUES = ['bold', 'casual', 'formal', 'minimalist', 'sporty'] as const;
const WEATHER_CONDITIONS = ['clear', 'cloudy', 'rain', 'snow'] as const;
// The Wardrobe gaps page names each staple the API sends by its key.
const STAPLES = JSON.parse(
  readFileSync(resolve(__dirname, '..', '..', 'backend', 'app', 'data', 'staples.json'), 'utf8'),
) as { sets: string[]; staples: Array<{ key: string }> };

// The Achievements page names each badge, category, goal and point rule the API sends by its id.
// Mirrors BADGES and POINTS in backend/app/services/achievements.py.
const BADGE_IDS = [
  'items_added_1', 'items_added_10', 'items_added_50', 'items_added_100',
  'wears_logged_50', 'wears_logged_250', 'suggestions_accepted_1', 'suggestions_accepted_25',
  'feedback_given_10', 'streak_3', 'streak_7', 'streak_14', 'streak_30', 'streak_60',
  'streak_100', 'streak_200', 'streak_365', 'active_months_1', 'active_months_6', 'active_months_12',
] as const;
const BADGE_COUNTERS = [
  'items_added', 'wears_logged', 'suggestions_accepted', 'feedback_given', 'streak', 'active_months',
] as const;
const BADGE_CATEGORIES = ['wardrobe', 'outfits', 'streak', 'loyalty'] as const;
const POINT_ACTIONS = [
  'items_added', 'wears_logged', 'outfits_worn', 'suggestions_accepted', 'feedback_given', 'active_day',
] as const;

// The Try on page names each category, arms setting, status, tip and job error the same way.
const TRY_ON_CATEGORIES = ['upper', 'lower', 'overall'] as const;
const TRY_ON_ARMS = ['keep', 'repaint'] as const;
const TRY_ON_STATUSES = ['pending', 'processing', 'completed', 'failed'] as const;
const TRY_ON_TIPS = ['fullBody', 'light', 'background', 'upright'] as const;
const TRY_ON_ERRORS = ['timedOut', 'missingPhoto', 'busy', 'disabled', 'failed'] as const;

const DYNAMIC_KEYS: Array<[string, readonly string[]]> = [
  ['constants.types', CLOTHING_TYPES.map((t) => t.value)],
  ['constants.colors', CLOTHING_COLORS.map((c) => c.value)],
  ['constants.subtypes', Array.from(new Set(Object.values(CLOTHING_SUBTYPES).flat()))],
  ['constants.occasions', OCCASION_VALUES],
  ['constants.styles', STYLE_VALUES],
  ['constants.weatherConditions', WEATHER_CONDITIONS],
  ['constants.layers', ['base', 'mid', 'outer']],
  ['outfits.details.ruleWarnings', RULE_WARNING_CODES],
  ['history.status', OUTFIT_STATUSES],
  ['notifications.days', NOTIFICATION_DAYS],
  ['outfits.calendar.weekDays', CALENDAR_WEEKDAYS],
  ['wardrobe.sort', WARDROBE_SORTS],
  ['settings.body.fields', BODY_FIELDS],
  ['settings.body.sizePlaceholders', SIZE_FIELDS],
  ['wardrobe.gaps.sets', STAPLES.sets],
  ['wardrobe.gaps.staple', STAPLES.staples.map((s) => s.key)],
  ['achievements.badges', BADGE_IDS],
  ['achievements.goals', BADGE_COUNTERS],
  ['achievements.categories', BADGE_CATEGORIES],
  ['achievements.howItWorks.actions', POINT_ACTIONS],
  ['tryOn.category', TRY_ON_CATEGORIES],
  ['tryOn.arms', TRY_ON_ARMS],
  ['tryOn.status', TRY_ON_STATUSES],
  ['tryOn.photo.tips', TRY_ON_TIPS],
  ['tryOn.errors', TRY_ON_ERRORS],
  ['outfits.filters', Object.values(CHIP_LABEL_KEYS).map((k) => k.filter)],
  ['outfits.empty', Object.values(CHIP_LABEL_KEYS).map((k) => k.empty)],
];

describe('runtime-built translation keys', () => {
  for (const [namespace, values] of DYNAMIC_KEYS) {
    it(`${namespace} covers all ${values.length} values`, () => {
      const missing = values.filter((v) => en[`${namespace}.${v}`] === undefined);
      expect(missing, `missing from messages/en: ${missing.map((m) => `${namespace}.${m}`).join(', ')}`).toEqual([]);
    });
  }
});

describe('locale catalogs', () => {
  const locales = readdirSync(MESSAGES).filter((d) => statSync(join(MESSAGES, d)).isDirectory());

  it('ships exactly the supported locales', () => {
    expect(locales.sort()).toEqual([...SUPPORTED_LOCALES].sort());
  });

  for (const locale of SUPPORTED_LOCALES) {
    if (locale === 'en') continue;
    it(`${locale} has the same key set as en`, () => {
      const target = loadLocale(locale);
      const missing = Object.keys(en).filter((k) => target[k] === undefined);
      const extra = Object.keys(target).filter((k) => en[k] === undefined);
      expect({ missing: missing.slice(0, 20), extra: extra.slice(0, 20) }).toEqual({ missing: [], extra: [] });
    });
  }
});
