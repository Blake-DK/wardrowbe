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
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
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

function LineCard({
  line,
  currency,
  chosen,
  onChoose,
}: {
  line: ReceiptLine;
  currency: string | null;
  chosen: string | null;
  onChoose: (itemId: string | null) => void;
}) {
  const t = useTranslations('wardrobe.photoMatching.receipt');
  const typeLabel = useTypeLabel();
  const details = lineText(line, currency);

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="min-w-0">
          <p className="font-medium">{line.description || line.article_number}</p>
          {details && <p className="text-xs text-muted-foreground">{details}</p>}
        </div>
        {line.matches.length > 0 ? (
          <>
            <p className="text-sm text-muted-foreground">{t('whichItem')}</p>
            <ul className="flex gap-2 overflow-x-auto pb-1">
              {line.matches.map((item) => {
                const name = item.name || typeLabel(item.type);
                const selected = chosen === item.id;
                return (
                  <li key={item.id} className="w-20 flex-shrink-0">
                    <button
                      type="button"
                      aria-pressed={selected}
                      aria-label={name}
                      onClick={() => onChoose(selected ? null : item.id)}
                      className={`relative block aspect-square w-full overflow-hidden rounded-md bg-muted ring-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                        selected ? 'ring-2 ring-primary' : ''
                      }`}
                    >
                      {item.thumbnail_url && (
                        <Image src={item.thumbnail_url} alt="" fill className="object-cover" sizes="80px" />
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
            <Button
              type="button"
              variant={chosen === null ? 'secondary' : 'outline'}
              aria-pressed={chosen === null}
              className="h-11 w-full"
              onClick={() => onChoose(null)}
            >
              {t('notInWardrobe')}
            </Button>
          </>
        ) : (
          <p className="text-sm text-muted-foreground">{t('noMatches')}</p>
        )}
      </CardContent>
    </Card>
  );
}

export function ReceiptScan({ onDone }: { onDone: () => void }) {
  const t = useTranslations('wardrobe.photoMatching.receipt');
  const describeError = useDescribeError();
  const readReceipt = useReadReceipt();
  const applyReceipt = useApplyReceipt();
  const [read, setRead] = useState<ReceiptRead | null>(null);
  // The item chosen for each line, by its index; null when it is not in the wardrobe.
  const [chosen, setChosen] = useState<Array<string | null>>([]);

  const pick = (file: File) => {
    setRead(null);
    readReceipt.mutate(file, {
      onSuccess: (data) => {
        setRead(data);
        setChosen(data.lines.map((line) => line.suggested_item_id));
      },
    });
  };

  const choose = (index: number, itemId: string | null) => {
    setChosen((current) =>
      current.map((value, n) => {
        if (n === index) return itemId;
        // One item belongs to one line: choosing it here takes it off any other line.
        return itemId !== null && value === itemId ? null : value;
      })
    );
  };

  const matched = read
    ? read.lines.flatMap((line, n) => {
        const itemId = chosen[n];
        return itemId
          ? [
              {
                item_id: itemId,
                description: line.description,
                brand: line.brand,
                article_number: line.article_number,
                colour: line.colour,
                size: line.size,
                price: line.price,
              },
            ]
          : [];
      })
    : [];

  const apply = async () => {
    if (!read || matched.length === 0) return;
    try {
      const { results } = await applyReceipt.mutateAsync({
        shop: read.shop,
        purchase_date: read.purchase_date,
        lines: matched,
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
            chosen={chosen[n] ?? null}
            onChoose={(itemId) => choose(n, itemId)}
          />
        ))}
      </div>
      <Button
        type="button"
        className="h-12 w-full text-base"
        onClick={apply}
        disabled={matched.length === 0 || applyReceipt.isPending}
      >
        {applyReceipt.isPending ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            {t('applying')}
          </>
        ) : (
          t('apply', { count: matched.length })
        )}
      </Button>
      {takeButton(t('retake'), false)}
    </div>
  );
}
