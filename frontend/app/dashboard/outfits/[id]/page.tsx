'use client';

import { useState } from 'react';
import Link from 'next/link';
import Image from 'next/image';
import { useParams, useRouter } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import {
  BookmarkPlus,
  CalendarPlus,
  ChevronLeft,
  Loader2,
  Pencil,
  Star,
  Trash2,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';

import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { Textarea } from '@/components/ui/textarea';
import { SourceBadge } from '@/components/shared/source-badge';
import { LineageCard } from '@/components/shared/lineage-card';
import { NoFootwearNote, OutfitWeatherExtras } from '@/components/shared/outfit-weather-extras';
import { OutfitWeatherStrip } from '@/components/outfits/outfit-weather-strip';
import { CloneToLookbookDialog } from '@/components/shared/clone-to-lookbook-dialog';
import { useDeleteOutfit, useOutfit } from '@/lib/hooks/use-outfits';
import {
  useOutfitWears,
  usePatchOutfit,
  useRemoveOutfitWear,
  useWearToday,
} from '@/lib/hooks/use-studio';
import { useUserToday } from '@/lib/hooks/use-user';
import { useOutfitTitle } from '@/lib/hooks/use-outfit-title';
import { useOccasionLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { useDescribeError } from '@/lib/errors';
import { formatDate, formatRelativeDate } from '@/lib/utils';
import { OUTFIT_TABS } from '@/lib/outfit-routes';
import { OutfitVoting } from '@/components/outfit-voting';
import { OutfitStatusIcon } from '@/components/outfit-status';
import { ActedBy, answerKind, feedbackGivenBy } from '@/components/acted-by';
import { FeedbackDialog } from '@/components/feedback-dialog';
import { StarRatingDisplay } from '@/components/shared/star-rating';
import { useTryOnAvailable } from '@/lib/hooks/use-try-on';
import { OutfitTryOnCard } from '@/components/outfit-try-on';

export default function OutfitDetailPage() {
  const typeLabel = useTypeLabel();
  const t = useTranslations('outfits');
  const tc = useTranslations('common');
  const th = useTranslations('history');
  const tItem = useTranslations('wardrobe.itemDetail');
  const tryOnAvailable = useTryOnAvailable();
  const describeError = useDescribeError();
  const occasionLabel = useOccasionLabel();
  const getTitle = useOutfitTitle();
  const locale = useLocale();
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const outfitId = params?.id;

  const { data: outfit, isLoading, isError } = useOutfit(outfitId);
  const deleteMutation = useDeleteOutfit();
  const wearTodayMutation = useWearToday(outfitId ?? '');
  const patchMutation = usePatchOutfit();
  const getUserToday = useUserToday();

  const [cloneDialogOpen, setCloneDialogOpen] = useState(false);
  const [rating, setRating] = useState(false);
  // null means today; a past date logs a wear that was not logged on the day (#289).
  const [wornOn, setWornOn] = useState<string | null>(null);
  // null until the notes are edited, so the saved notes show when they load or change.
  const [notesDraft, setNotesDraft] = useState<string | null>(null);

  const isTemplate =
    outfit !== undefined && outfit !== null && outfit.scheduled_for === null;
  const isWorn = !!outfit?.feedback?.worn_at;

  const { data: wearsData } = useOutfitWears(outfitId ?? '', isTemplate);
  const removeWearMutation = useRemoveOutfitWear(outfitId ?? '');
  const wears = wearsData?.wears;

  // Deleted, or another person's outfit: say so instead of loading forever.
  if (isError) {
    return (
      <div className="space-y-4 py-8 text-center">
        <p className="text-muted-foreground">{t('detail.notFound')}</p>
        <Button asChild variant="outline">
          <Link href={OUTFIT_TABS.saved}>{t('detail.backToOutfits')}</Link>
        </Button>
      </div>
    );
  }

  if (isLoading || !outfit) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-10 w-64" />
        <Skeleton className="h-64" />
      </div>
    );
  }

  const today = getUserToday();

  const handleWearToday = async () => {
    try {
      const result = await wearTodayMutation.mutateAsync({ scheduled_for: wornOn ?? today });
      toast.success(wornOn ? t('detail.wornLogged') : t('detail.addedToToday'));
      router.push(`/dashboard/outfits/${result.id}`);
    } catch (error) {
      toast.error(describeError(error, t('detail.wearTodayError')));
    }
  };

  const handleSaveNotes = async () => {
    if (notesDraft === null) return;
    try {
      await patchMutation.mutateAsync({ id: outfit.id, payload: { notes: notesDraft } });
      setNotesDraft(null);
      toast.success(t('detail.notesSaved'));
    } catch (error) {
      toast.error(describeError(error, t('detail.notesSaveError')));
    }
  };

  const handleDelete = async () => {
    if (!confirm(t('detail.deleteConfirm'))) return;
    try {
      await deleteMutation.mutateAsync(outfit.id);
      toast.success(t('detail.deleted'));
      router.push(OUTFIT_TABS.saved);
    } catch (error) {
      toast.error(describeError(error, t('detail.deleteError')));
    }
  };

  const title = getTitle(outfit);

  return (
    <div className="space-y-6 max-w-4xl mx-auto">
      <div className="flex items-center justify-between gap-4">
        <Button variant="ghost" size="sm" asChild>
          <Link href={OUTFIT_TABS.saved}>
            <ChevronLeft className="h-4 w-4 mr-1" />
            {t('detail.backToOutfits')}
          </Link>
        </Button>
      </div>

      <div>
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        <div className="flex items-center gap-2 mt-2">
          <Badge variant="outline" className="capitalize">
            {occasionLabel(outfit.occasion)}
          </Badge>
          <SourceBadge source={outfit.source} />
          <span className="flex items-center gap-1 text-sm text-muted-foreground">
            <OutfitStatusIcon status={outfit.status} />
            {th(`status.${outfit.status}`)}
          </span>
          <span className="text-sm text-muted-foreground">
            {outfit.scheduled_for
              ? formatRelativeDate(outfit.scheduled_for, locale, getUserToday())
              : t('detail.lookbookTemplate')}
          </span>
        </div>
        {outfit.vibe && (
          <p className="mt-2 text-sm text-muted-foreground italic">
            {th('card.vibe', { vibe: outfit.vibe })}
          </p>
        )}
        {outfit.answered_by_id && (
          <p className="mt-1">
            <ActedBy id={outfit.answered_by_id} kind={answerKind(outfit.status)} />
          </p>
        )}
        {outfit.feedback?.rating && (
          <div className="mt-2">
            <StarRatingDisplay value={outfit.feedback.rating} />
          </div>
        )}
        {feedbackGivenBy(outfit.feedback) && (
          <p className="mt-1">
            <ActedBy id={feedbackGivenBy(outfit.feedback)} kind="feedback" />
          </p>
        )}
        <div className="mt-3 max-w-xs">
          <OutfitVoting outfit={outfit} onFeedback={() => setRating(true)} />
        </div>

        {/* AI reasoning */}
        {((outfit.name && outfit.reasoning) ||
          (outfit.highlights && outfit.highlights.length > 0)) && (
          <div className="mt-2 space-y-1.5 text-xs flex-1">
            {outfit.name && outfit.reasoning && (
              <p className="font-medium text-foreground break-words">{outfit.reasoning}</p>
            )}
            {outfit.highlights && outfit.highlights.length > 0 && (
              <ul className="space-y-0.5">
                {outfit.highlights.slice(0, 3).map((highlight, index) => (
                  <li key={index} className="flex items-start gap-1.5 text-muted-foreground">
                    <span className="text-primary">•</span>
                    <span>{highlight}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {/* Styling tip */}
        {outfit.style_notes && (
          <div className="mt-2 p-2 bg-muted rounded border text-xs">
            <p className="text-muted-foreground">
              <span className="font-medium text-foreground">{t('detail.stylingTip')}</span>{' '}
              {outfit.style_notes}
            </p>
          </div>
        )}

      </div>

      <LineageCard outfit={outfit} />

      <OutfitWeatherStrip outfit={outfit} />

      <NoFootwearNote outfit={outfit} />

      <OutfitWeatherExtras ifCooler={outfit.if_cooler} ifWarmer={outfit.if_warmer} items={outfit.items} />

      <Card>
        <CardContent className="p-4">
          <h2 className="text-sm font-semibold text-muted-foreground mb-3 uppercase tracking-wide">
            {t('detail.items', { count: outfit.items.length })}
          </h2>
          <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 gap-3">
            {outfit.items.map((item) => (
              <Link
                key={item.id}
                href={`/dashboard/wardrobe?item=${item.id}`}
                className="group"
              >
                <div className="relative aspect-square rounded-lg overflow-hidden border bg-tile">
                  {item.thumbnail_url || item.image_url ? (
                    <Image
                      src={(item.thumbnail_url || item.image_url)!}
                      alt={item.name || typeLabel(item.type)}
                      fill
                      className="object-contain"
                      sizes="(max-width: 640px) 33vw, 20vw"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center">
                      <span className="text-xs text-muted-foreground">
                        {typeLabel(item.type)}
                      </span>
                    </div>
                  )}
                </div>
                <p className="text-xs text-muted-foreground mt-1 truncate">
                  {item.name || typeLabel(item.type)}
                </p>
                {tryOnAvailable && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 w-full px-1 text-xs"
                    onClick={(e) => {
                      e.preventDefault();
                      router.push(`/dashboard/try-on?item=${item.id}`);
                    }}
                  >
                    <Wand2 className="h-3 w-3 mr-1" />
                    {tItem('actions.tryOn')}
                  </Button>
                )}
              </Link>
            ))}
          </div>
        </CardContent>
      </Card>

      <OutfitTryOnCard outfitId={outfit.id} items={outfit.items} />

      <Card>
        <CardContent className="p-4 space-y-3">
          <Label
            htmlFor="outfit-notes"
            className="block text-sm font-semibold text-muted-foreground uppercase tracking-wide"
          >
            {t('detail.notes')}
          </Label>
          <Textarea
            id="outfit-notes"
            value={notesDraft ?? outfit.notes ?? ''}
            onChange={(e) => setNotesDraft(e.target.value)}
            placeholder={t('detail.notesPlaceholder')}
            maxLength={2000}
            rows={3}
          />
          {notesDraft !== null && notesDraft !== (outfit.notes ?? '') && (
            <div className="flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setNotesDraft(null)}>
                {tc('cancel')}
              </Button>
              <Button size="sm" onClick={handleSaveNotes} disabled={patchMutation.isPending}>
                {patchMutation.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                {tc('save')}
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        {isTemplate && (
          <div className="flex gap-2">
            <Input
              type="date"
              aria-label={t('detail.wornOn')}
              className="w-auto"
              value={wornOn ?? today}
              max={today}
              onChange={(e) =>
                setWornOn(e.target.value && e.target.value !== today ? e.target.value : null)
              }
            />
            <Button
              onClick={handleWearToday}
              disabled={wearTodayMutation.isPending || (wornOn !== null && wornOn > today)}
            >
              {wearTodayMutation.isPending ? (
                <Loader2 className="h-4 w-4 mr-2 animate-spin" />
              ) : (
                <CalendarPlus className="h-4 w-4 mr-2" />
              )}
              {wornOn ? t('detail.logWorn') : t('detail.wearToday')}
            </Button>
          </div>
        )}
        {!isTemplate && (
          <Button variant="outline" onClick={() => setCloneDialogOpen(true)}>
            <BookmarkPlus className="h-4 w-4 mr-2" />
            {t('detail.saveToLookbook')}
          </Button>
        )}
        {!isWorn && (
          <Button variant="outline" asChild>
            <Link href={`/dashboard/outfits/new?edit=${outfit.id}`}>
              <Pencil className="h-4 w-4 mr-2" />
              {tc('edit')}
            </Link>
          </Button>
        )}
        <Button
          variant="outline"
          className="text-destructive hover:text-destructive"
          onClick={handleDelete}
          disabled={deleteMutation.isPending}
        >
          <Trash2 className="h-4 w-4 mr-2" />
          {tc('delete')}
        </Button>
      </div>

      {isTemplate && wears && wears.length > 0 && (
        <Card>
          <CardContent className="p-4">
            <h2 className="text-sm font-semibold text-muted-foreground mb-3 uppercase tracking-wide">
              {t('detail.wornCount', { count: wears.length })}
            </h2>
            <div className="space-y-2">
              {wears.map((wear) => {
                const day = formatDate(wear.worn_on, locale, {
                  month: 'short',
                  day: 'numeric',
                  year: 'numeric',
                });
                return wear.copy_outfit_id ? (
                  <Link
                    key={wear.id}
                    href={`/dashboard/outfits/${wear.copy_outfit_id}`}
                    className="flex items-center justify-between rounded-lg border px-3 py-2 hover:bg-muted/50"
                  >
                    <span className="text-sm">
                      {day} <ActedBy id={wear.logged_by_id} kind="logged" />
                    </span>
                    {wear.rating && (
                      <div className="flex items-center gap-1 text-xs text-muted-foreground">
                        <Star className="h-3 w-3 fill-yellow-400 text-yellow-400" />
                        {wear.rating}
                      </div>
                    )}
                  </Link>
                ) : (
                  <div
                    key={wear.id}
                    className="flex items-center justify-between rounded-lg border px-3 py-2"
                  >
                    <span className="text-sm">
                      {day} <ActedBy id={wear.logged_by_id} kind="logged" />
                    </span>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={removeWearMutation.isPending}
                      onClick={() =>
                        removeWearMutation.mutate(wear.id, {
                          onSuccess: () => toast.success(t('detail.wearRemoved')),
                          onError: (error) =>
                            toast.error(describeError(error, t('detail.wearRemoveError'))),
                        })
                      }
                    >
                      {t('detail.removeWear')}
                    </Button>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>
      )}

      {isTemplate && wears && wears.length === 0 && (
        <Alert className="border-muted">
          <AlertDescription className="text-sm text-muted-foreground">
            {t('detail.notWornYet')}
          </AlertDescription>
        </Alert>
      )}

      {rating && <FeedbackDialog outfit={outfit} open={rating} onClose={() => setRating(false)} />}

      {!isTemplate && (
        <CloneToLookbookDialog
          open={cloneDialogOpen}
          sourceOutfitId={outfit.id}
          sourceOccasion={outfit.occasion}
          onClose={() => setCloneDialogOpen(false)}
          onSuccess={(newId) => router.push(`/dashboard/outfits/${newId}`)}
        />
      )}
    </div>
  );
}
