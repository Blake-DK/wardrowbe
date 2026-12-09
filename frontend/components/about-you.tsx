'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2, Save, UserRound } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  useUpdateUserProfile,
  useUserProfile,
  type Gender,
  type LifeStage,
} from '@/lib/hooks/use-user';

const MIN_BIRTH_YEAR = 1900;
const GENDERS: Gender[] = ['woman', 'man'];
const LIFE_STAGES: LifeStage[] = ['adult', 'child'];

function thisYear(): number {
  return new Date().getFullYear();
}

function validYear(value: string): boolean {
  const n = Number(value);
  return value === '' || (Number.isInteger(n) && n >= MIN_BIRTH_YEAR && n <= thisYear());
}

// One row of buttons; pressing the chosen one again clears it, as nothing is required.
function Choice<T extends string>({
  label,
  options,
  value,
  optionLabel,
  onChange,
}: {
  label: string;
  options: T[];
  value: T | null;
  optionLabel: (option: T) => string;
  onChange: (value: T | null) => void;
}) {
  return (
    <div className="space-y-2">
      <Label>{label}</Label>
      <div className="flex flex-wrap gap-2" role="group" aria-label={label}>
        {options.map((option) => (
          <Button
            key={option}
            type="button"
            size="sm"
            variant={value === option ? 'default' : 'outline'}
            aria-pressed={value === option}
            onClick={() => onChange(value === option ? null : option)}
          >
            {optionLabel(option)}
          </Button>
        ))}
      </div>
    </div>
  );
}

export function AboutYou() {
  const t = useTranslations('settings.aboutYou');
  const { data: profile, isLoading } = useUserProfile();
  const save = useUpdateUserProfile({ toastsOwnErrors: true });
  const [gender, setGender] = useState<Gender | null>(null);
  const [stage, setStage] = useState<LifeStage | null>(null);
  const [year, setYear] = useState('');

  useEffect(() => {
    if (!profile) return;
    setGender(profile.gender ?? null);
    setStage(profile.life_stage ?? null);
    setYear(profile.birth_year?.toString() ?? '');
  }, [profile]);

  const yearOk = validYear(year);
  const age = year && yearOk ? thisYear() - Number(year) : null;

  const onSave = async () => {
    try {
      await save.mutateAsync({
        gender,
        life_stage: stage,
        birth_year: year ? Number(year) : null,
      });
      toast.success(t('saved'));
    } catch {
      toast.error(t('saveFailed'));
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <UserRound className="h-5 w-5" />
          {t('title')}
        </CardTitle>
        <CardDescription>{t('description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {isLoading ? (
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        ) : (
          <>
            <Choice
              label={t('gender')}
              options={GENDERS}
              value={gender}
              optionLabel={(g) => t(`genders.${g}`)}
              onChange={setGender}
            />
            <Choice
              label={t('lifeStage')}
              options={LIFE_STAGES}
              value={stage}
              optionLabel={(s) => t(`lifeStages.${s}`)}
              onChange={setStage}
            />
            <div className="space-y-2">
              <Label htmlFor="about-birth-year">{t('birthYear')}</Label>
              <div className="flex items-center gap-3">
                <Input
                  id="about-birth-year"
                  type="text"
                  inputMode="numeric"
                  className="w-28"
                  placeholder={t('birthYearPlaceholder')}
                  value={year}
                  aria-invalid={!yearOk}
                  onChange={(e) => setYear(e.target.value.trim())}
                />
                {age !== null && (
                  <span className="text-sm text-muted-foreground">{t('age', { age })}</span>
                )}
              </div>
              {!yearOk && (
                <p className="text-xs text-destructive">
                  {t('birthYearInvalid', { min: MIN_BIRTH_YEAR, max: thisYear() })}
                </p>
              )}
            </div>
            <p className="text-xs text-muted-foreground">{t('hint')}</p>
            <Button onClick={onSave} disabled={!yearOk || save.isPending}>
              {save.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Save className="mr-2 h-4 w-4" />
              )}
              {t('save')}
            </Button>
          </>
        )}
      </CardContent>
    </Card>
  );
}
