'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronDown, ChevronUp, Loader2, Save } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  useSaveWashSettings,
  useWashSettings,
  type WashCategory,
} from '@/lib/hooks/use-preferences';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';

const MAX_WEARS = 99;

// What each box holds: '' means "not set here".
type Drafts = Record<string, string>;

function valid(value: string): boolean {
  const n = Number(value);
  return value === '' || (Number.isInteger(n) && n >= 1 && n <= MAX_WEARS);
}

function numbers(drafts: Drafts): Record<string, number> {
  return Object.fromEntries(
    Object.entries(drafts)
      .filter(([, value]) => value !== '')
      .map(([key, value]) => [key, Number(value)]),
  );
}

// The built-in numbers of a category's types, as one placeholder: "4" or "2-6".
function defaultsOf(group: WashCategory): string {
  const values = group.types.map((w) => w.default);
  const low = Math.min(...values);
  const high = Math.max(...values);
  return low === high ? String(low) : `${low}-${high}`;
}

function WearsBox({
  id,
  value,
  placeholder,
  onChange,
}: {
  id: string;
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
}) {
  return (
    <Input
      id={id}
      type="text"
      inputMode="numeric"
      className="w-20 shrink-0"
      placeholder={placeholder}
      value={value}
      aria-invalid={!valid(value)}
      onChange={(e) => onChange(e.target.value.trim())}
    />
  );
}

export function WashSettings() {
  const t = useTranslations('settings.wash');
  const tc = useTranslations('common');
  const typeLabel = useTypeLabel();
  const { data, isLoading } = useWashSettings();
  const save = useSaveWashSettings();
  const [categories, setCategories] = useState<Drafts>({});
  const [types, setTypes] = useState<Drafts>({});
  const [open, setOpen] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!data) return;
    const groups = data.categories;
    setCategories(
      Object.fromEntries(
        groups.filter((g) => g.category).map((g) => [g.category, g.own?.toString() ?? '']),
      ),
    );
    setTypes(
      Object.fromEntries(
        groups.flatMap((g) => g.types.map((w) => [w.type, w.own?.toString() ?? ''])),
      ),
    );
    // A category whose types have their own numbers starts open, so they are seen.
    setOpen(
      Object.fromEntries(
        groups.map((g) => [g.category ?? '', g.types.some((w) => w.own !== null)]),
      ),
    );
  }, [data]);

  const groups = data?.categories ?? [];
  const allValid = [...Object.values(categories), ...Object.values(types)].every(valid);

  const onSave = async () => {
    try {
      await save.mutateAsync({ categories: numbers(categories), types: numbers(types) });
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
        ) : groups.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('empty')}</p>
        ) : (
          <>
            <div className="divide-y">
              {groups.map((group) => {
                const name = group.category;
                const key = name ?? '';
                const categoryValue = name ? (categories[name] ?? '') : '';
                const showTypes = !name || open[key];
                return (
                  <div key={key} className="space-y-2 py-2">
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <label
                          htmlFor={name ? `wash-category-${name}` : undefined}
                          className="text-sm font-medium"
                        >
                          {t(`categories.${name ?? 'other'}`)}
                          <span className="ml-1 font-normal text-muted-foreground">
                            ({group.items})
                          </span>
                        </label>
                        {name && (
                          <button
                            type="button"
                            className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                            aria-expanded={showTypes}
                            onClick={() => setOpen({ ...open, [key]: !open[key] })}
                          >
                            {t('byType')}
                            {showTypes ? (
                              <ChevronUp className="h-3 w-3" />
                            ) : (
                              <ChevronDown className="h-3 w-3" />
                            )}
                          </button>
                        )}
                      </div>
                      {name && (
                        <WearsBox
                          id={`wash-category-${name}`}
                          value={categoryValue}
                          placeholder={defaultsOf(group)}
                          onChange={(value) => setCategories({ ...categories, [name]: value })}
                        />
                      )}
                    </div>
                    {showTypes && (
                      <div className="space-y-2 border-l pl-4">
                        {group.types.map((w) => {
                          const kind = w.type;
                          return (
                            <div key={kind} className="flex items-center justify-between gap-3">
                              <label
                                htmlFor={`wash-type-${kind}`}
                                className="min-w-0 truncate text-sm"
                              >
                                {typeLabel(kind)}
                                <span className="ml-1 text-muted-foreground">({w.items})</span>
                              </label>
                              <WearsBox
                                id={`wash-type-${kind}`}
                                value={types[kind] ?? ''}
                                placeholder={categoryValue || String(w.default)}
                                onChange={(value) => setTypes({ ...types, [kind]: value })}
                              />
                            </div>
                          );
                        })}
                      </div>
                    )}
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
