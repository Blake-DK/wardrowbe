'use client';

import { useState } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { Loader2, Pencil, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { BriefFields } from '@/components/outfits/brief-fields';
import { OutfitCard } from '@/components/outfits/outfit-card';
import { useDescribeError } from '@/lib/errors';
import {
  useEditGroupBrief,
  useGroupAgain,
  useOutfitGroup,
  type GroupBrief,
  type GroupLook,
} from '@/lib/hooks/use-outfit-groups';
import {
  useColorLabel,
  useFormalityLabel,
  useOccasionLabel,
} from '@/lib/hooks/use-translated-constants';
import { OUTFIT_TABS } from '@/lib/outfit-routes';
import { formatDate } from '@/lib/utils';

function BriefSummary({ brief }: { brief: GroupBrief }) {
  const t = useTranslations('outfits.groups');
  const formalityLabel = useFormalityLabel();
  const colorLabel = useColorLabel();
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-muted-foreground">{t('formality')}:</span>
      <span>{brief.formality ? formalityLabel(brief.formality) : t('any')}</span>
      <span className="text-muted-foreground">{t('palette')}:</span>
      {brief.palette.length ? (
        brief.palette.map((colour) => (
          <Badge key={colour} variant="secondary">
            {colorLabel(colour)}
          </Badge>
        ))
      ) : (
        <span>{t('any')}</span>
      )}
      {brief.style_word && (
        <>
          <span className="text-muted-foreground">{t('styleWord')}:</span>
          <span>{brief.style_word}</span>
        </>
      )}
    </div>
  );
}

// Another person's look: shown, never answered from here.
function TheirLook({ look }: { look: GroupLook }) {
  const items = look.outfit?.items ?? [];
  return (
    <div className="grid grid-cols-3 gap-1 rounded-lg border p-2">
      {items.map((item) => {
        const src = item.thumbnail_url ?? item.image_url;
        return src ? (
          <div key={item.id} className="relative aspect-square overflow-hidden rounded bg-muted">
            <Image src={src} alt={item.name ?? item.type} fill className="object-contain" sizes="120px" />
          </div>
        ) : (
          <div key={item.id} className="aspect-square rounded bg-muted p-1 text-xs">
            {item.name ?? item.type}
          </div>
        );
      })}
    </div>
  );
}

export function OutfitGroupView({ groupId }: { groupId: string }) {
  const t = useTranslations('outfits.groups');
  const tErrors = useTranslations('errors');
  const locale = useLocale();
  const router = useRouter();
  const describeError = useDescribeError();
  const occasionLabel = useOccasionLabel();
  const { data: group, isLoading, isError } = useOutfitGroup(groupId);
  const editBrief = useEditGroupBrief(groupId);
  const again = useGroupAgain(groupId);
  const [draft, setDraft] = useState<GroupBrief | null>(null);
  // Why one person got no look, in their words if the code has a plain message.
  const errorText = (code: string | null) => {
    if (!code || !tErrors.has(code)) return null;
    try {
      return tErrors(code);
    } catch {
      return null;
    }
  };

  if (isError) {
    return (
      <div className="space-y-4 py-8 text-center">
        <p className="text-muted-foreground">{t('notFound')}</p>
        <Button asChild variant="outline">
          <Link href={OUTFIT_TABS.week}>{t('backToWeek')}</Link>
        </Button>
      </div>
    );
  }
  if (isLoading || !group) return <Skeleton className="h-64 w-full" />;

  const redo = (memberIds: string[]) =>
    again.mutate(memberIds, {
      onError: (error) => toast.error(describeError(error, t('againFailed'))),
    });
  const saveBrief = () =>
    draft &&
    editBrief.mutate(draft, {
      onSuccess: () => {
        setDraft(null);
        toast.success(t('briefSaved'));
      },
      onError: (error) => toast.error(describeError(error, t('briefSaveFailed'))),
    });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('setTitle', { occasion: occasionLabel(group.occasion) })}</h1>
        <p className="text-muted-foreground">
          {formatDate(group.day, locale, { weekday: 'long', day: 'numeric', month: 'long' })}
        </p>
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
          <CardTitle className="text-base">{t('brief')}</CardTitle>
          {draft === null && (
            <Button variant="ghost" size="sm" onClick={() => setDraft(group.brief)}>
              <Pencil className="h-4 w-4 mr-1" />
              {t('editBrief')}
            </Button>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          {draft === null ? (
            <BriefSummary brief={group.brief} />
          ) : (
            <>
              <BriefFields value={draft} onChange={setDraft} />
              <div className="flex gap-2">
                <Button size="sm" onClick={saveBrief} disabled={editBrief.isPending}>
                  {t('saveBrief')}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setDraft(null)}>
                  {t('cancel')}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">{t('briefAppliesNext')}</p>
            </>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {group.looks.map((look) => (
          <section key={look.member_id} className="space-y-2" aria-label={look.display_name}>
            <h2 className="text-sm font-semibold">
              {look.is_you ? t('you', { name: look.display_name }) : look.display_name}
            </h2>
            {look.outfit ? (
              look.is_you ? (
                <OutfitCard
                  outfit={look.outfit}
                  onClick={() => router.push(`/dashboard/outfits/${look.outfit?.id}`)}
                />
              ) : (
                <>
                  <TheirLook look={look} />
                  <p className="text-xs text-muted-foreground">{t('theirAnswer')}</p>
                </>
              )
            ) : (
              <p className="text-sm text-muted-foreground">
                {errorText(look.error_code) ?? t('noLook')}
              </p>
            )}
            {/* An accepted look is kept: the backend makes no new one for it either. */}
            {look.outfit?.status !== 'accepted' && (
              <Button
                size="sm"
                variant="outline"
                disabled={again.isPending}
                onClick={() => redo([look.member_id])}
              >
                <RefreshCw className="h-4 w-4 mr-1" />
                {t('againFor', { name: look.display_name })}
              </Button>
            )}
          </section>
        ))}
      </div>

      <Button
        onClick={() => redo(group.looks.map((look) => look.member_id))}
        disabled={again.isPending}
      >
        {again.isPending ? (
          <Loader2 className="h-4 w-4 mr-1 animate-spin" />
        ) : (
          <RefreshCw className="h-4 w-4 mr-1" />
        )}
        {again.isPending ? t('suggesting') : t('againAll')}
      </Button>
    </div>
  );
}
