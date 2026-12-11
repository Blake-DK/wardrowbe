'use client';

import { useCallback } from 'react';
import { useTranslations } from 'next-intl';
import {
  useFormalityLabel,
  useOccasionLabel,
  useSubtypeLabel,
  useTypeLabel,
} from '@/lib/hooks/use-translated-constants';
import type { OutfitWarning } from '@/lib/types';

export const RULE_WARNING_CODES = [
  'SUIT_PIECE_ALONE',
  'OUTSIDE_OCCASION',
  'FORMALITY_SPREAD',
  'SEASON_MIX',
  'NO_FOOTWEAR',
] as const;

// An outfit-rules warning in the person's language, its values translated too; null for a code
// this version of the app does not know, so nothing raw is shown.
export function useDescribeRuleWarning() {
  const t = useTranslations('outfits.details.ruleWarnings');
  const typeLabel = useTypeLabel();
  const subtypeLabel = useSubtypeLabel();
  const formalityLabel = useFormalityLabel();
  const occasionLabel = useOccasionLabel();
  return useCallback(
    ({ code, params }: OutfitWarning): string | null => {
      if (!(RULE_WARNING_CODES as readonly string[]).includes(code)) return null;
      const p = params ?? {};
      return t(code, {
        type: p.type ? typeLabel(p.type) : '',
        subtype: p.subtype ? subtypeLabel(p.subtype) : '',
        formality: p.formality ? formalityLabel(p.formality) : '',
        occasion: p.occasion ? occasionLabel(p.occasion) : '',
        low: p.low ? formalityLabel(p.low) : '',
        high: p.high ? formalityLabel(p.high) : '',
      });
    },
    [t, typeLabel, subtypeLabel, formalityLabel, occasionLabel]
  );
}
