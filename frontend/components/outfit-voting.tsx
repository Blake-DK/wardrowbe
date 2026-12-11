'use client';

import { ThumbsUp, ThumbsDown, Star } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { askAnswerReason } from '@/components/answer-reason';
import { useAcceptOutfit, useRejectOutfit, type Outfit } from '@/lib/hooks/use-outfits';

// Dismiss / Accept while an outfit waits for an answer, then Rate once it is accepted. One tap
// answers; the optional reason is asked for afterwards (components/answer-reason.tsx).
// Shared by the outfit cards, the outfit page and the dashboard so all vote the same way.
export function OutfitVoting({ outfit, onFeedback }: { outfit: Outfit; onFeedback: () => void }) {
  const t = useTranslations('history.card');
  const isPending = outfit.status === 'pending' || outfit.status === 'sent' || outfit.status === 'viewed';

  if (isPending) return <VoteButtons outfit={outfit} />;

  if (outfit.status === 'accepted' && outfit.feedback?.actually_worn !== false) {
    return (
      <Button size="sm" variant="outline" className="w-full h-8 text-xs" onClick={onFeedback}>
        <Star className="h-3 w-3 mr-1" />
        {outfit.feedback?.rating ? t('update') : t('rate')}
      </Button>
    );
  }

  return null;
}

// compact: icon-only buttons for tight rows such as the dashboard's waiting list.
export function VoteButtons({ outfit, compact = false }: { outfit: Outfit; compact?: boolean }) {
  const t = useTranslations('history.card');
  const acceptOutfit = useAcceptOutfit();
  const rejectOutfit = useRejectOutfit();

  const handleAccept = async () => {
    try {
      await acceptOutfit.mutateAsync(outfit.id);
      toast.success(t('outfitAccepted'));
      askAnswerReason(outfit, true);
    } catch {
      toast.error(t('acceptFailed'));
    }
  };

  const handleReject = async () => {
    try {
      await rejectOutfit.mutateAsync(outfit.id);
      toast.success(t('outfitDismissed'));
      askAnswerReason(outfit, false);
    } catch {
      toast.error(t('dismissFailed'));
    }
  };

  if (compact) {
    return (
      <div className="flex gap-1">
        <Button
          size="icon"
          variant="ghost"
          className="h-8 w-8 text-red-500 hover:text-red-600 hover:bg-red-50"
          onClick={handleReject}
          disabled={rejectOutfit.isPending}
          aria-label={t('dismiss')}
        >
          <ThumbsDown className="h-4 w-4" />
        </Button>
        <Button
          size="icon"
          variant="ghost"
          className="h-8 w-8 text-green-500 hover:text-green-600 hover:bg-green-50"
          onClick={handleAccept}
          disabled={acceptOutfit.isPending}
          aria-label={t('accept')}
        >
          <ThumbsUp className="h-4 w-4" />
        </Button>
      </div>
    );
  }

  return (
    <div className="flex gap-2">
      <Button
        size="sm"
        variant="outline"
        className="flex-1 h-8 text-xs"
        onClick={handleReject}
        disabled={rejectOutfit.isPending}
      >
        <ThumbsDown className="h-3 w-3 mr-1" />
        {t('dismiss')}
      </Button>
      <Button
        size="sm"
        className="flex-1 h-8 text-xs"
        onClick={handleAccept}
        disabled={acceptOutfit.isPending}
      >
        <ThumbsUp className="h-3 w-3 mr-1" />
        {t('accept')}
      </Button>
    </div>
  );
}
