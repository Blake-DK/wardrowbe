'use client';

import { useEffect } from 'react';
import { Award, Flame, HelpCircle, Snowflake, Trophy } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { Badge as Chip } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Progress } from '@/components/ui/progress';
import { Skeleton } from '@/components/ui/skeleton';
import {
  type AchievementBadge,
  type BadgeCategory,
  useAchievements,
  useMarkBadgesSeen,
} from '@/lib/hooks/use-achievements';
import { cn, formatShortDate } from '@/lib/utils';

export const BADGE_CATEGORIES: BadgeCategory[] = ['wardrobe', 'outfits', 'streak', 'loyalty'];

// The actions that earn points, in the order the "How it works" dialog lists them.
export const POINT_RULES = [
  ['items_added', 10],
  ['wears_logged', 5],
  ['outfits_worn', 15],
  ['suggestions_accepted', 20],
  ['feedback_given', 10],
  ['active_day', 5],
] as const;

function HowItWorks() {
  const t = useTranslations('achievements.howItWorks');
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <HelpCircle className="mr-2 h-4 w-4" />
          {t('button')}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('title')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 text-sm">
          <div>
            <h3 className="mb-2 font-medium">{t('pointsTitle')}</h3>
            <ul className="space-y-1">
              {POINT_RULES.map(([key, points]) => (
                <li key={key} className="flex justify-between gap-4">
                  <span>{t(`actions.${key}`)}</span>
                  <span className="font-medium tabular-nums">{t('pointsValue', { points })}</span>
                </li>
              ))}
            </ul>
            <p className="mt-2 text-muted-foreground">{t('wornNote')}</p>
          </div>
          <p>{t('levels')}</p>
          <p>{t('streak')}</p>
          <p>{t('activeMonth')}</p>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function BadgeCard({ badge }: { badge: AchievementBadge }) {
  const t = useTranslations('achievements');
  const locale = useLocale();
  const unlocked = badge.unlocked_at !== null;
  return (
    <div
      className={cn(
        'flex items-start gap-3 rounded-lg border p-3',
        unlocked ? 'bg-card' : 'bg-muted/40 text-muted-foreground'
      )}
    >
      <Award className={cn('mt-0.5 h-6 w-6 shrink-0', unlocked ? 'text-amber-500' : 'opacity-40')} />
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex items-center gap-2">
          <span className={cn('font-medium', unlocked && 'text-foreground')}>
            {t(`badges.${badge.id}`)}
          </span>
          {unlocked && !badge.seen && <Chip>{t('new')}</Chip>}
        </div>
        <p className="text-xs">{t(`goals.${badge.counter}`, { count: badge.target })}</p>
        {unlocked ? (
          <p className="text-xs">
            {t('unlockedOn', { date: formatShortDate(badge.unlocked_at as string, locale) })}
          </p>
        ) : (
          <div className="flex items-center gap-2">
            <Progress value={(badge.progress / badge.target) * 100} className="h-2" />
            <span className="text-xs tabular-nums">
              {t('progress', { current: badge.progress, target: badge.target })}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

export function AchievementsView() {
  const t = useTranslations('achievements');
  const { data, isLoading, isError } = useAchievements();
  const { mutate } = useMarkBadgesSeen();
  const hasUnseen = !!data?.badges.some((b) => b.unlocked_at && !b.seen);

  useEffect(() => {
    if (hasUnseen) mutate();
  }, [hasUnseen, mutate]);

  const header = (
    <div className="flex items-start justify-between gap-4">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">{t('title')}</h2>
        <p className="text-muted-foreground">{t('subtitle')}</p>
      </div>
      <HowItWorks />
    </div>
  );

  if (isLoading) {
    return (
      <div className="space-y-6">
        {header}
        <div className="grid gap-4 md:grid-cols-2">
          <Skeleton className="h-32" />
          <Skeleton className="h-32" />
        </div>
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="space-y-6">
        {header}
        <p className="text-muted-foreground">{t('loadError')}</p>
      </div>
    );
  }

  const levelSpan = data.next_level_at - data.level_start;
  const levelDone = ((data.points - data.level_start) / levelSpan) * 100;

  return (
    <div className="space-y-6">
      {header}
      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">{t('level', { level: data.level })}</CardTitle>
            <Trophy className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-2">
            <div className="text-2xl font-bold">{t('points', { points: data.points })}</div>
            <Progress value={levelDone} className="h-2" />
            <p className="text-xs text-muted-foreground">
              {t('toNextLevel', {
                points: data.next_level_at - data.points,
                level: data.level + 1,
              })}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">{t('streak.title')}</CardTitle>
            <Flame className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-1">
            <div className="text-2xl font-bold">{t('streak.days', { days: data.current_streak })}</div>
            <p className="text-xs text-muted-foreground">
              {t('streak.longest', { days: data.longest_streak })}
            </p>
            <p className="flex items-center gap-1 text-xs text-muted-foreground">
              <Snowflake className="h-3 w-3" />
              {t('streak.freezes', { count: data.freezes_left })}
            </p>
          </CardContent>
        </Card>
      </div>

      {BADGE_CATEGORIES.map((category) => {
        const badges = data.badges.filter((b) => b.category === category);
        const unlocked = badges.filter((b) => b.unlocked_at).length;
        return (
          <Card key={category}>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <CardTitle className="text-base">{t(`categories.${category}`)}</CardTitle>
              <span className="text-sm text-muted-foreground tabular-nums">
                {t('progress', { current: unlocked, target: badges.length })}
              </span>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {badges.map((badge) => (
                <BadgeCard key={badge.id} badge={badge} />
              ))}
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
}
