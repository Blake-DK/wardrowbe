'use client';

import { useState } from 'react';
import { Loader2, Plus, Shirt, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  addCustomItemType,
  removeCustomItemType,
  useCustomItemTypes,
} from '@/lib/custom-item-types';
import { useDescribeError } from '@/lib/errors';
import { ROLE_VALUES } from '@/lib/generated/garment-vocabulary';
import { useRoleLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';

export function ItemTypesCard() {
  const t = useTranslations('settings.itemTypes');
  const describeError = useDescribeError();
  const typeLabel = useTypeLabel();
  const roleLabel = useRoleLabel();
  const types = useCustomItemTypes();
  const [name, setName] = useState('');
  const [role, setRole] = useState<string>('base_top');
  const [busy, setBusy] = useState(false);

  const add = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      await addCustomItemType(name.trim(), role);
      setName('');
      toast.success(t('added'));
    } catch (error) {
      toast.error(describeError(error, t('addError')));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (value: string) => {
    try {
      await removeCustomItemType(value);
    } catch (error) {
      toast.error(describeError(error, t('removeError')));
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Shirt className="h-5 w-5" />
          {t('title')}
        </CardTitle>
        <CardDescription>{t('description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {types.length > 0 && (
          <ul className="divide-y rounded-md border">
            {types.map((type) => (
              <li key={type.value} className="flex items-center justify-between gap-3 px-3 py-2">
                <div className="min-w-0">
                  <p className="truncate font-medium">{typeLabel(type.value)}</p>
                  <p className="text-xs text-muted-foreground">{roleLabel(type.role)}</p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="h-11 w-11 shrink-0"
                  aria-label={t('remove', { name: typeLabel(type.value) })}
                  onClick={() => remove(type.value)}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        )}
        <form
          className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            void add();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="item-type-name">{t('name')}</Label>
            <Input
              id="item-type-name"
              value={name}
              maxLength={50}
              placeholder={t('namePlaceholder')}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="item-type-role">{t('wornAs')}</Label>
            <Select value={role} onValueChange={setRole}>
              <SelectTrigger id="item-type-role">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ROLE_VALUES.map((value) => (
                  <SelectItem key={value} value={value}>
                    {roleLabel(value)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button type="submit" className="h-10" disabled={!name.trim() || busy}>
            {busy ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Plus className="mr-2 h-4 w-4" />
            )}
            {t('add')}
          </Button>
        </form>
        <p className="text-xs text-muted-foreground">{t('hint')}</p>
      </CardContent>
    </Card>
  );
}
