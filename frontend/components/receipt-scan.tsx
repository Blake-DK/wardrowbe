'use client';

import { useState, type CSSProperties } from 'react';
import Image from 'next/image';
import { Check, Loader2, Receipt } from 'lucide-react';
import { toast } from 'sonner';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
  useApplyReceipt,
  useReadReceipt,
  type ReceiptLine,
  type ReceiptRead,
} from '@/lib/hooks/use-photo-matching';
import { useFamily } from '@/lib/hooks/use-family';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { useUserProfile } from '@/lib/hooks/use-user';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import { useDescribeError } from '@/lib/errors';

// The file input covers its big button, so the tap lands on the input itself (Safari on
// iPhone can ignore a scripted click on a hidden input).
const COVERING_INPUT: CSSProperties = {
  position: 'absolute',
  inset: 0,
  width: '100%',
  height: '100%',
  opacity: 0,
  cursor: 'pointer',
};

function lineText(line: ReceiptLine, currency: string | null): string {
  const price = line.price ? [currency, line.price].filter(Boolean).join(' ') : null;
  return [line.article_number, line.colour, line.size, price].filter(Boolean).join(' · ');
}

// What a line becomes: one of the owner's items, a new item ('new'), or nothing (null).
type Choice = string | 'new' | null;

interface LineChoice {
  owner: string | null;
  choice: Choice;
}

function LineCard({
  line,
  currency,
  members,
  me,
  value,
  onChange,
}: {
  line: ReceiptLine;
  currency: string | null;
  members: Array<{ id: string; display_name: string }>;
  me: string | null;
  value: LineChoice;
  onChange: (value: LineChoice) => void;
}) {
  const t = useTranslations('wardrobe.photoMatching.receipt');
  const typeLabel = useTypeLabel();
  const details = lineText(line, currency);
  const owner = value.owner ?? me;
  const matches = line.matches.filter((item) => (item.user_id ?? me) === owner);
  const option = (label: string, choice: Choice) => (
    <Button
      type="button"
      variant={value.choice === choice ? 'secondary' : 'outline'}
      aria-pressed={value.choice === choice}
      className="h-11 flex-1"
      onClick={() => onChange({ ...value, choice })}
    >
      {label}
    </Button>
  );

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="min-w-0">
          <p className="font-medium">{line.description || line.article_number}</p>
          {details && <p className="text-xs text-muted-foreground">{details}</p>}
        </div>
        {members.length > 1 && (
          <div className="space-y-1">
            <p className="text-sm text-muted-foreground">{t('forWhom')}</p>
            <div className="flex flex-wrap gap-2">
              {members.map((member) => (
                <Button
                  key={member.id}
                  type="button"
                  size="sm"
                  variant={owner === member.id ? 'secondary' : 'outline'}
                  aria-pressed={owner === member.id}
                  className="h-9"
                  // Another person's line cannot stay on this person's item.
                  onClick={() =>
                    onChange({
                      owner: member.id,
                      choice:
                        value.choice !== 'new' && value.choice !== null && member.id !== owner
                          ? 'new'
                          : value.choice,
                    })
                  }
                >
                  {member.display_name}
                </Button>
              ))}
            </div>
          </div>
        )}
        {matches.length > 0 && (
          <>
            <p className="text-sm text-muted-foreground">{t('whichItem')}</p>
            <ul className="grid grid-cols-3 gap-2">
              {matches.map((item) => {
                const name = item.name || typeLabel(item.type);
                const selected = value.choice === item.id;
                return (
                  <li key={item.id} className="min-w-0">
                    <button
                      type="button"
                      aria-pressed={selected}
                      aria-label={name}
                      onClick={() => onChange({ ...value, choice: selected ? 'new' : item.id })}
                      className={`relative block aspect-square w-full overflow-hidden rounded-md bg-muted ring-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                        selected ? 'ring-2 ring-primary' : ''
                      }`}
                    >
                      {item.thumbnail_url && (
                        <Image src={item.thumbnail_url} alt="" fill className="object-cover" sizes="160px" />
                      )}
                      {selected && (
                        <span className="absolute right-1 top-1 rounded-full bg-primary p-0.5 text-primary-foreground">
                          <Check className="h-3 w-3" />
                        </span>
                      )}
                    </button>
                    <p className="mt-1 truncate text-center text-[11px] text-muted-foreground">
                      {name}
                    </p>
                  </li>
                );
              })}
            </ul>
          </>
        )}
        <div className="flex gap-2">
          {option(t('newItem'), 'new')}
          {option(t('skip'), null)}
        </div>
      </CardContent>
    </Card>
  );
}

export function ReceiptScan({ onDone }: { onDone: () => void }) {
  const t = useTranslations('wardrobe.photoMatching.receipt');
  const describeError = useDescribeError();
  const readReceipt = useReadReceipt();
  const applyReceipt = useApplyReceipt();
  const { data: family } = useFamily();
  const { data: profile } = useUserProfile();
  const me = profile?.id ?? null;
  const members = family?.members ?? [];
  const [photo, setPhoto] = useState<File | null>(null);
  const [read, setRead] = useState<ReceiptRead | null>(null);
  // What each line becomes, by its index.
  const [chosen, setChosen] = useState<LineChoice[]>([]);

  const pick = (file: File) => {
    setRead(null);
    setPhoto(file);
    readReceipt.mutate(file, {
      onSuccess: (data) => {
        setRead(data);
        setChosen(
          data.lines.map((line) => ({
            owner:
              line.matches.find((item) => item.id === line.suggested_item_id)?.user_id ?? null,
            choice: line.suggested_item_id ?? 'new',
          }))
        );
      },
    });
  };

  const choose = (index: number, value: LineChoice) => {
    setChosen((current) =>
      current.map((other, n) => {
        if (n === index) return value;
        // One item belongs to one line: choosing it here makes the other line a new item, and
        // no longer its owner's.
        return value.choice !== 'new' && value.choice !== null && other.choice === value.choice
          ? { owner: null, choice: 'new' }
          : other;
      })
    );
  };

  const lines =
    read && photo
      ? read.lines.flatMap((line, n) => {
          const value = chosen[n];
          if (!value || value.choice === null) return [];
          return [
            {
              item_id: value.choice === 'new' ? null : value.choice,
              user_id: value.owner,
              description: line.description,
              brand: line.brand,
              article_number: line.article_number,
              colour: line.colour,
              size: line.size,
              price: line.price,
              item_type: line.item_type,
              primary_color: line.primary_color,
            },
          ];
        })
      : [];

  const apply = async () => {
    if (!read || !photo || lines.length === 0) return;
    try {
      const { results } = await applyReceipt.mutateAsync({
        shop: read.shop,
        purchase_date: read.purchase_date,
        lines,
        receipt: photo,
      });
      const searching = results.filter((r) => r.state === 'searching').length;
      toast.success(
        searching > 0 ? t('applied', { count: searching }) : t('appliedNoSearch')
      );
      onDone();
    } catch (error) {
      toast.error(describeError(error, t('applyFailed')));
    }
  };

  const takeButton = (label: string, big: boolean) => (
    <div className="relative">
      {big ? (
        <div className="flex h-32 w-full flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-primary/50 bg-primary/5 text-base font-medium">
          <Receipt className="h-8 w-8" />
          {label}
        </div>
      ) : (
        <Button type="button" variant="outline" className="h-11 w-full">
          {label}
        </Button>
      )}
      <input
        type="file"
        accept={ACCEPTED_IMAGE_INPUT}
        aria-label={label}
        style={COVERING_INPUT}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = '';
          if (file) pick(file);
        }}
      />
    </div>
  );

  if (readReceipt.isPending) {
    return (
      <p className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('reading')}
      </p>
    );
  }

  if (!read) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">{t('intro')}</p>
        {readReceipt.isError && (
          <p className="text-sm text-destructive">
            {describeError(readReceipt.error, t('readFailed'))}
          </p>
        )}
        {takeButton(t('takeButton'), true)}
        <p className="text-center text-sm text-muted-foreground">{t('takeHint')}</p>
      </div>
    );
  }

  if (read.lines.length === 0) {
    return (
      <div className="space-y-4">
        <p className="text-sm">{t('noLines')}</p>
        {takeButton(t('retake'), false)}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <p className="text-sm">
        {[read.shop, read.purchase_date].filter(Boolean).join(' · ')}
        {read.shop || read.purchase_date ? ' — ' : ''}
        {t('found', { count: read.lines.length })}
      </p>
      <div className="space-y-3">
        {read.lines.map((line, n) => (
          <LineCard
            key={n}
            line={line}
            currency={read.currency}
            members={members}
            me={me}
            value={chosen[n] ?? { owner: null, choice: null }}
            onChange={(value) => choose(n, value)}
          />
        ))}
      </div>
      <Button
        type="button"
        className="h-12 w-full text-base"
        onClick={apply}
        disabled={lines.length === 0 || applyReceipt.isPending}
      >
        {applyReceipt.isPending ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            {t('applying')}
          </>
        ) : (
          t('apply', { count: lines.length })
        )}
      </Button>
      {takeButton(t('retake'), false)}
    </div>
  );
}
