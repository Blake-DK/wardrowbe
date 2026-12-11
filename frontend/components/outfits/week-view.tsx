'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { CalendarPlus, Loader2, Repeat, Sparkles, Users, X } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { MatchDialog } from '@/components/outfits/match-dialog';
import { OutfitCard } from '@/components/outfits/outfit-card';
import { useDescribeError } from '@/lib/errors';
import { useAiUiEnabled } from '@/lib/hooks/use-features';
import { useFamily } from '@/lib/hooks/use-family';
import { useOutfits } from '@/lib/hooks/use-outfits';
import { useOccasionLabel, useOccasions } from '@/lib/hooks/use-translated-constants';
import { usePlanLook, useSuggestForDay, useWeek, type WeekDay } from '@/lib/hooks/use-week';
import { OUTFIT_TABS } from '@/lib/outfit-routes';
import { formatDate, formatDateKey } from '@/lib/utils';

type Translator = ReturnType<typeof useTranslations>;

// A day's slots: one per occasion its outfits are for, and one per scheduled occasion even before
// its suggestion arrives, scheduled ones first.
export function daySlots(day: WeekDay): { occasion: string; scheduled: boolean; outfits: WeekDay['outfits'] }[] {
  const occasions = [
    ...day.scheduled_occasions,
    ...day.outfits.map((entry) => entry.outfit.occasion),
  ].filter((occasion, index, all) => all.indexOf(occasion) === index);
  return occasions.map((occasion) => ({
    occasion,
    scheduled: day.scheduled_occasions.includes(occasion),
    outfits: day.outfits.filter((entry) => entry.outfit.occasion === occasion),
  }));
}

// Today and the six days after it, as YYYY-MM-DD: the days Suggest can dress for.
export function upcomingDays(today: string, count = 7): string[] {
  const [year, month, day] = today.split('-').map(Number);
  return Array.from({ length: count }, (_, i) => formatDateKey(new Date(year, month - 1, day + i)));
}

// For messages that put the day in a sentence: "for tomorrow", not "on Tomorrow".
export type DayWhen = 'today' | 'tomorrow' | 'other';
export function dayWhen(index: number): DayWhen {
  return index === 0 ? 'today' : index === 1 ? 'tomorrow' : 'other';
}

// t is the 'outfits.week' translator.
export function dayTitle(day: string, index: number, locale: string, t: Translator): string {
  if (index === 0) return t('today');
  if (index === 1) return t('tomorrow');
  return formatDate(day, locale, { weekday: 'long', day: 'numeric', month: 'long' });
}

function SuggestButton({
  day,
  occasion,
  size = 'sm',
}: {
  day: string;
  occasion: string;
  size?: 'sm' | 'default';
}) {
  const t = useTranslations('outfits.week');
  const describeError = useDescribeError();
  const suggest = useSuggestForDay();
  return (
    <Button
      size={size}
      variant="outline"
      disabled={suggest.isPending}
      onClick={() =>
        suggest.mutate(
          { occasion, day },
          { onError: (error) => toast.error(describeError(error, t('suggestFailed'))) }
        )
      }
    >
      {suggest.isPending ? (
        <Loader2 className="h-4 w-4 mr-1 animate-spin" />
      ) : (
        <Sparkles className="h-4 w-4 mr-1" />
      )}
      {suggest.isPending ? t('suggesting') : t('suggest')}
    </Button>
  );
}

function SavedLookPicker({
  day,
  title,
  when,
  open,
  onClose,
}: {
  day: string;
  title: string;
  when: DayWhen;
  open: boolean;
  onClose: () => void;
}) {
  const t = useTranslations('outfits.week');
  const describeError = useDescribeError();
  const occasionLabel = useOccasionLabel();
  const plan = usePlanLook();
  const { data, isLoading } = useOutfits({ is_lookbook: true }, 1, 50);
  const looks = data?.outfits ?? [];

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('pickSavedLook')}</DialogTitle>
          <DialogDescription>{t('pickSavedLookDescription', { day: title, when })}</DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <Skeleton className="h-24 w-full" />
        ) : looks.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('noSavedLooks')}</p>
        ) : (
          <ul className="max-h-80 space-y-2 overflow-y-auto">
            {looks.map((look) => (
              <li key={look.id}>
                <Button
                  variant="outline"
                  className="w-full justify-between"
                  disabled={plan.isPending}
                  onClick={() =>
                    plan.mutate(
                      { outfitId: look.id, day },
                      {
                        onSuccess: () => {
                          toast.success(t('planned', { day: title, when }));
                          onClose();
                        },
                        onError: (error) => toast.error(describeError(error, t('planFailed'))),
                      }
                    )
                  }
                >
                  <span className="truncate">{look.name || occasionLabel(look.occasion)}</span>
                  <span className="text-xs text-muted-foreground">{occasionLabel(look.occasion)}</span>
                </Button>
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}

function DayCard({ day, index }: { day: WeekDay; index: number }) {
  const t = useTranslations('outfits.week');
  const locale = useLocale();
  const router = useRouter();
  const describeError = useDescribeError();
  const aiUiEnabled = useAiUiEnabled();
  const occasions = useOccasions();
  const occasionLabel = useOccasionLabel();
  const plan = usePlanLook();
  const [occasion, setOccasion] = useState('casual');
  const [picking, setPicking] = useState(false);
  const [matching, setMatching] = useState(false);
  const { data: family } = useFamily();
  const canMatch = aiUiEnabled !== false && (family?.members?.length ?? 0) > 1;
  const title = dayTitle(day.day, index, locale, t);
  const slots = daySlots(day);

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {slots.length === 0 && <p className="text-sm text-muted-foreground">{t('nothingPlanned')}</p>}
        {slots.map((slot) => (
          <section key={slot.occasion} className="space-y-2" aria-label={occasionLabel(slot.occasion)}>
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold">{occasionLabel(slot.occasion)}</h3>
              {slot.scheduled && (
                <Badge variant="secondary" className="gap-1">
                  <Repeat className="h-3 w-3" />
                  {t('everyWeek')}
                </Badge>
              )}
            </div>
            {slot.outfits.length === 0 ? (
              aiUiEnabled === false ? (
                <p className="text-sm text-muted-foreground">{t('nothingPlanned')}</p>
              ) : (
                <SuggestButton day={day.day} occasion={slot.occasion} />
              )
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {slot.outfits.map(({ part, outfit }) => (
                  <div key={`${part}-${outfit.id}`} className="space-y-1">
                    <OutfitCard
                      outfit={outfit}
                      onClick={() => router.push(`/dashboard/outfits/${outfit.id}`)}
                    />
                    {part === 'worn' && <Badge variant="outline">{t('worn')}</Badge>}
                    {outfit.group_id && (
                      <Button asChild variant="link" size="sm" className="px-0">
                        <Link href={`/dashboard/outfits/groups/${outfit.group_id}`}>
                          {t('seeMatchingSet')}
                        </Link>
                      </Button>
                    )}
                    {outfit.planned_for === day.day && (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={plan.isPending}
                        onClick={() =>
                          plan.mutate(
                            { outfitId: outfit.id, day: null },
                            {
                              onSuccess: () => toast.success(t('removedFromDay')),
                              onError: (error) =>
                                toast.error(describeError(error, t('planFailed'))),
                            }
                          )
                        }
                      >
                        <X className="h-4 w-4 mr-1" />
                        {t('removeFromDay')}
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        ))}
        <div className="flex flex-wrap items-center gap-2 border-t pt-3">
          {aiUiEnabled !== false && (
            <>
              <Select value={occasion} onValueChange={setOccasion}>
                <SelectTrigger className="w-40" aria-label={t('occasion')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {occasions.map((o) => (
                    <SelectItem key={o.value} value={o.value}>
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <SuggestButton day={day.day} occasion={occasion} />
            </>
          )}
          <Button variant="outline" size="sm" onClick={() => setPicking(true)}>
            <CalendarPlus className="h-4 w-4 mr-1" />
            {t('putSavedLook')}
          </Button>
          {canMatch && (
            <Button variant="outline" size="sm" onClick={() => setMatching(true)}>
              <Users className="h-4 w-4 mr-1" />
              {t('matchFamily')}
            </Button>
          )}
        </div>
      </CardContent>
      {matching && (
        <MatchDialog
          day={day.day}
          dayTitle={title}
          dayWhen={dayWhen(index)}
          occasion={occasion}
          onClose={() => setMatching(false)}
        />
      )}
      {/* Mounted only while open, so the saved looks load only when asked for. */}
      {picking && (
        <SavedLookPicker day={day.day} title={title} when={dayWhen(index)} open onClose={() => setPicking(false)} />
      )}
    </Card>
  );
}

export function WeekView() {
  const t = useTranslations('outfits.week');
  const aiUiEnabled = useAiUiEnabled();
  const { data, isLoading, isError } = useWeek();

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-muted-foreground">{t('intro')}</p>
        {aiUiEnabled !== false && (
          <Button asChild variant="outline" size="sm">
            <Link href={OUTFIT_TABS.plan}>{t('moreOptions')}</Link>
          </Button>
        )}
      </div>
      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : isError || !data ? (
        <p className="text-destructive">{t('failed')}</p>
      ) : (
        data.days.map((day, index) => <DayCard key={day.day} day={day} index={index} />)
      )}
    </div>
  );
}
