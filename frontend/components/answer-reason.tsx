'use client';

import { useState, useSyncExternalStore } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import {
  ACCEPT_REASONS,
  DISMISS_REASONS,
  useAcceptOutfit,
  useRejectOutfit,
  type AnswerReason,
  type Outfit,
} from '@/lib/hooks/use-outfits';
import { useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { useDescribeError } from '@/lib/errors';

const NOTE_MAX = 500;

type Ask = { outfit: Pick<Outfit, 'id' | 'items'>; accepted: boolean };

// The answer is saved by the Accept or Dismiss tap itself; this then asks why, and can be
// skipped. Kept outside the card that asked, because a dismissed card leaves the page.
let current: Ask | null = null;
const listeners = new Set<() => void>();

function set(next: Ask | null) {
  current = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const snapshot = () => current;
const serverSnapshot = () => null;

export function askAnswerReason(outfit: Ask['outfit'], accepted: boolean) {
  set({ outfit, accepted });
}

// Mounted once in the dashboard layout.
export function AnswerReasonHost() {
  const ask = useSyncExternalStore(subscribe, snapshot, serverSnapshot);
  if (!ask) return null;
  return (
    <AnswerReasonDialog
      key={`${ask.outfit.id}-${ask.accepted}`}
      outfit={ask.outfit}
      accepted={ask.accepted}
      onClose={() => set(null)}
    />
  );
}

export function AnswerReasonDialog({
  outfit,
  accepted,
  onClose,
}: Ask & { onClose: () => void }) {
  const t = useTranslations('outfits.answerReason');
  const typeLabel = useTypeLabel();
  const describeError = useDescribeError();
  const acceptOutfit = useAcceptOutfit();
  const rejectOutfit = useRejectOutfit();
  const answer = accepted ? acceptOutfit : rejectOutfit;
  const [code, setCode] = useState<string | null>(null);
  const [itemId, setItemId] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const codes: readonly string[] = accepted ? ACCEPT_REASONS : DISMISS_REASONS;
  const canSave = (code !== null || note.trim() !== '') && !answer.isPending;

  const save = async () => {
    const reason: AnswerReason = {};
    if (code) reason.reason_code = code;
    if (note.trim()) reason.reason_note = note.trim();
    if (code === 'dont_like_item' && itemId) reason.reason_item_id = itemId;
    try {
      await answer.mutateAsync({ outfitId: outfit.id, reason });
      toast.success(t('saved'));
      onClose();
    } catch (err) {
      toast.error(describeError(err, t('saveFailed')));
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t(accepted ? 'acceptTitle' : 'dismissTitle')}</DialogTitle>
          <DialogDescription>{t('description')}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap gap-2" role="group" aria-label={t('reasons')}>
          {codes.map((value) => (
            <Button
              key={value}
              type="button"
              size="sm"
              variant={code === value ? 'default' : 'outline'}
              aria-pressed={code === value}
              onClick={() => setCode(code === value ? null : value)}
            >
              {t(`codes.${value}`)}
            </Button>
          ))}
        </div>

        {code === 'dont_like_item' && outfit.items.length > 0 && (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">{t('whichItem')}</p>
            <div className="flex flex-wrap gap-2" role="group" aria-label={t('whichItem')}>
              {outfit.items.map((item) => (
                <Button
                  key={item.id}
                  type="button"
                  size="sm"
                  variant={itemId === item.id ? 'default' : 'outline'}
                  aria-pressed={itemId === item.id}
                  onClick={() => setItemId(itemId === item.id ? null : item.id)}
                >
                  {item.name || typeLabel(item.type)}
                </Button>
              ))}
            </div>
          </div>
        )}

        <Textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={NOTE_MAX}
          rows={2}
          aria-label={t('noteLabel')}
          placeholder={t('notePlaceholder')}
        />

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            {t('skip')}
          </Button>
          <Button type="button" onClick={save} disabled={!canSave}>
            {t('save')}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
