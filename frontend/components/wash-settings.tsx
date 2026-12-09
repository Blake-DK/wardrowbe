'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2, Save } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { useSaveWashSettings, useWashSettings } from '@/lib/hooks/use-preferences';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';

const MAX_WEARS = 99;

// What the box holds: '' means the type keeps its default.
type Drafts = Record<string, string>;

function valid(value: string): boolean {
  const n = Number(value);
  return value === '' || (Number.isInteger(n) && n >= 1 && n <= MAX_WEARS);
}

export function WashSettings() {
  const t = useTranslations('settings.wash');
  const tc = useTranslations('common');
  const typeLabel = useTypeLabel();
  const { data, isLoading } = useWashSettings();
  const save = useSaveWashSettings();
  const [drafts, setDrafts] = useState<Drafts>({});

  useEffect(() => {
    if (data) {
      setDrafts(Object.fromEntries(data.types.map((w) => [w.type, w.own?.toString() ?? ''])));
    }
  }, [data]);

  const types = data?.types ?? [];
  const allValid = Object.values(drafts).every(valid);

  const onSave = async () => {
    const own: Record<string, number> = {};
    for (const [type, value] of Object.entries(drafts)) {
      if (value !== '') own[type] = Number(value);
    }
    try {
      await save.mutateAsync(own);
      toast.success(t('saved'));
    } catch {
      toast.error(t('saveFailed'));
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('title')}</CardTitle>
        <CardDescription>{t('description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {isLoading ? (
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        ) : types.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('empty')}</p>
        ) : (
          <>
            <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
              {types.map((w) => {
                const kind = w.type;
                const value = drafts[kind] ?? '';
                return (
                  <div key={kind} className="flex items-center justify-between gap-3">
                    <label htmlFor={`wash-${kind}`} className="min-w-0 truncate text-sm">
                      {typeLabel(kind)}
                      <span className="ml-1 text-muted-foreground">({w.items})</span>
                    </label>
                    <Input
                      id={`wash-${kind}`}
                      type="number"
                      inputMode="numeric"
                      min={1}
                      max={MAX_WEARS}
                      className="w-20 shrink-0"
                      placeholder={w.default.toString()}
                      value={value}
                      aria-invalid={!valid(value)}
                      onChange={(e) => setDrafts({ ...drafts, [kind]: e.target.value })}
                    />
                  </div>
                );
              })}
            </div>
            <p className="text-xs text-muted-foreground">{t('hint', { max: MAX_WEARS })}</p>
            <Button onClick={onSave} disabled={!allValid || save.isPending}>
              {save.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Save className="mr-2 h-4 w-4" />
              )}
              {tc('save')}
            </Button>
          </>
        )}
      </CardContent>
    </Card>
  );
}
