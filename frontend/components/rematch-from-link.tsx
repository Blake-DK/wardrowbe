'use client';

import { useId, useState } from 'react';
import { Link2, Loader2, Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useDescribeError } from '@/lib/errors';
import { useRematchFromLink, useSearchAgain } from '@/lib/hooks/use-photo-matching';

// For an item matched to the wrong product: the owner pastes the right page and it is searched again.
export function RematchFromLink({ itemId }: { itemId: string }) {
  const t = useTranslations('wardrobe.photoMatching.rematch');
  const describeError = useDescribeError();
  const rematch = useRematchFromLink();
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState('');
  const inputId = useId();

  if (!open) {
    return (
      <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(true)}>
        <Link2 className="h-4 w-4 mr-1" />
        {t('open')}
      </Button>
    );
  }

  return (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!url.trim()) return;
        rematch.mutate(
          { itemId, productUrl: url },
          {
            onSuccess: () => {
              toast.success(t('started'));
              setOpen(false);
              setUrl('');
            },
            onError: (error) => toast.error(describeError(error, t('error'))),
          }
        );
      }}
    >
      <Label htmlFor={inputId}>{t('label')}</Label>
      <Input
        id={inputId}
        type="url"
        inputMode="url"
        required
        autoFocus
        value={url}
        maxLength={2048}
        placeholder="https://"
        onChange={(e) => setUrl(e.target.value)}
      />
      <p className="text-xs text-muted-foreground">{t('tip')}</p>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" disabled={rematch.isPending || !url.trim()}>
          {rematch.isPending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
          {t('submit')}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
          {t('cancel')}
        </Button>
      </div>
    </form>
  );
}

// Starts the photo search again with what the last search knew (tag, product page, notes).
export function FindPhotosOnline({ itemId }: { itemId: string }) {
  const t = useTranslations('wardrobe.photoMatching.rematch');
  const describeError = useDescribeError();
  const search = useSearchAgain();

  return (
    <Button
      type="button"
      size="sm"
      variant="ghost"
      disabled={search.isPending}
      onClick={() =>
        search.mutate(
          { itemId },
          {
            onSuccess: () => toast.success(t('finding')),
            onError: (error) => toast.error(describeError(error, t('findError'))),
          }
        )
      }
    >
      {search.isPending ? (
        <Loader2 className="h-4 w-4 mr-1 animate-spin" />
      ) : (
        <Search className="h-4 w-4 mr-1" />
      )}
      {t('find')}
    </Button>
  );
}
