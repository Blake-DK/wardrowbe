'use client';

import { useTranslations } from 'next-intl';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { FORMALITY_VALUES } from '@/lib/generated/garment-vocabulary';
import type { GroupBrief } from '@/lib/hooks/use-outfit-groups';
import { useClothingColors, useFormalityLabel } from '@/lib/hooks/use-translated-constants';

const ANY = 'any';
const PALETTE_SLOTS = [0, 1, 2];

export const EMPTY_BRIEF: GroupBrief = { formality: null, palette: [], style_word: null };

// The brief of a matching set: a formality, up to three colours and a style word.
export function BriefFields({
  value,
  onChange,
}: {
  value: GroupBrief;
  onChange: (brief: GroupBrief) => void;
}) {
  const t = useTranslations('outfits.groups');
  const formalityLabel = useFormalityLabel();
  const colours = useClothingColors();

  const setColour = (slot: number, colour: string) => {
    const palette = [...value.palette];
    palette[slot] = colour === ANY ? '' : colour;
    onChange({ ...value, palette: palette.filter(Boolean) });
  };

  return (
    <div className="space-y-3">
      <div className="space-y-1">
        <Label>{t('formality')}</Label>
        <Select
          value={value.formality ?? ANY}
          onValueChange={(v) => onChange({ ...value, formality: v === ANY ? null : v })}
        >
          <SelectTrigger aria-label={t('formality')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ANY}>{t('any')}</SelectItem>
            {FORMALITY_VALUES.map((f) => (
              <SelectItem key={f} value={f}>
                {formalityLabel(f)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1">
        <Label>{t('palette')}</Label>
        <div className="grid grid-cols-3 gap-2">
          {PALETTE_SLOTS.map((slot) => (
            <Select
              key={slot}
              value={value.palette[slot] ?? ANY}
              onValueChange={(v) => setColour(slot, v)}
              disabled={slot > value.palette.length}
            >
              <SelectTrigger aria-label={t('colour', { number: slot + 1 })}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY}>{t('any')}</SelectItem>
                {colours.map((c) => (
                  <SelectItem key={c.value} value={c.value}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ))}
        </div>
      </div>
      <div className="space-y-1">
        <Label htmlFor="brief-style-word">{t('styleWord')}</Label>
        <Input
          id="brief-style-word"
          value={value.style_word ?? ''}
          maxLength={40}
          placeholder={t('styleWordPlaceholder')}
          onChange={(e) => onChange({ ...value, style_word: e.target.value || null })}
        />
      </div>
    </div>
  );
}
