'use client';

import { ThumbsUp, ThumbsDown, Star } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useAcceptOutfit, useRejectOutfit, type Outfit } from '@/lib/hooks/use-outfits';

// Dismiss / Accept while an outfit waits for an answer, then Rate once it is accepted.
// Shared by the History and Outfits cards so both vote the same way.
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

function VoteButtons({ outfit }: { outfit: Outfit }) {
  const t = useTranslations('history.card');
  const acceptOutfit = useAcceptOutfit();
  const rejectOutfit = useRejectOutfit();

  const handleAccept = async () => {
    try {
      await acceptOutfit.mutateAsync(outfit.id);
      toast.success(t('outfitAccepted'));
    } catch {
      toast.error(t('acceptFailed'));
    }
  };

  const handleReject = async () => {
    try {
      await rejectOutfit.mutateAsync(outfit.id);
      toast.success(t('outfitDismissed'));
    } catch {
      toast.error(t('dismissFailed'));
    }
  };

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
