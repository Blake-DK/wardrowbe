'use client';

import Image from 'next/image';
import Link from 'next/link';
import { Shirt, Star, Trophy } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { formatDate } from '@/lib/utils';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useFamilyStats, type FamilyStats, type WearStats } from '@/lib/hooks/use-analytics';
import { useOccasionLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';

function Thumb({ url, alt }: { url: string | null; alt: string }) {
  return (
    <div className="w-10 h-10 rounded bg-tile overflow-hidden relative flex-shrink-0">
      {url ? (
        <Image src={url} alt={alt} fill className="object-cover" sizes="40px" />
      ) : (
        <div className="w-full h-full flex items-center justify-center">
          <Shirt className="h-5 w-5 text-muted-foreground" />
        </div>
      )}
    </div>
  );
}

function ItemRow({ item, note }: { item: WearStats; note: string }) {
  const typeLabel = useTypeLabel();
  const label = item.name || typeLabel(item.type);
  return (
    <li className="flex items-center gap-2 text-sm">
      <Thumb url={item.thumbnail_url} alt={label} />
      <span className="flex-1 min-w-0 truncate">{label}</span>
      <span className="text-xs text-muted-foreground">{note}</span>
    </li>
  );
}

export function FamilyStatsView({ stats }: { stats: FamilyStats }) {
  const t = useTranslations('family.stats');
  const occasionLabel = useOccasionLabel();
  const locale = useLocale();
  const names = new Map(stats.members.map((m) => [m.user_id, m.display_name]));
  const nameOf = (id: string) => names.get(id) ?? t('someone');
  const rate = (value: number | null) => (value == null ? '-' : t('percent', { value }));
  const stars = (value: number | null) => (value == null ? '-' : value.toFixed(1));

  return (
    <section className="space-y-4" aria-label={t('title')}>
      <div>
        <h2 className="text-xl font-semibold tracking-tight">{t('title')}</h2>
        <p className="text-sm text-muted-foreground">{t('description')}</p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Trophy className="h-5 w-5" />
              {t('leaderboard.mostWorn')}
            </CardTitle>
            <CardDescription>{t('leaderboard.thisMonth')}</CardDescription>
          </CardHeader>
          <CardContent>
            {stats.most_worn_this_month.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t('leaderboard.empty')}</p>
            ) : (
              <ol className="space-y-1 text-sm">
                {stats.most_worn_this_month.map((entry, i) => (
                  <li key={entry.user_id} className="flex justify-between">
                    <span>{t('leaderboard.place', { place: i + 1, name: nameOf(entry.user_id) })}</span>
                    <span className="text-muted-foreground">{t('looksWornCount', { count: entry.value })}</span>
                  </li>
                ))}
              </ol>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Star className="h-5 w-5" />
              {t('leaderboard.bestRating')}
            </CardTitle>
            <CardDescription>{t('leaderboard.thisMonth')}</CardDescription>
          </CardHeader>
          <CardContent>
            {stats.best_rating_this_month.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t('leaderboard.empty')}</p>
            ) : (
              <ol className="space-y-1 text-sm">
                {stats.best_rating_this_month.map((entry, i) => (
                  <li key={entry.user_id} className="flex justify-between">
                    <span>{t('leaderboard.place', { place: i + 1, name: nameOf(entry.user_id) })}</span>
                    <span className="text-muted-foreground">{t('stars', { value: entry.value.toFixed(1) })}</span>
                  </li>
                ))}
              </ol>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>{t('sideBySide.title')}</CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-muted-foreground">
                <th scope="col" className="py-1 pr-3 font-medium">{t('sideBySide.person')}</th>
                <th scope="col" className="py-1 pr-3 font-medium">{t('sideBySide.accepted')}</th>
                <th scope="col" className="py-1 pr-3 font-medium">{t('sideBySide.worn')}</th>
                <th scope="col" className="py-1 pr-3 font-medium">{t('sideBySide.averageRating')}</th>
                <th scope="col" className="py-1 font-medium">{t('sideBySide.acceptanceRate')}</th>
              </tr>
            </thead>
            <tbody>
              {stats.members.map((m) => (
                <tr key={m.user_id} className="border-t">
                  <th scope="row" className="py-1 pr-3 text-left font-medium">{m.display_name}</th>
                  <td className="py-1 pr-3">{m.looks_accepted}</td>
                  <td className="py-1 pr-3">{m.looks_worn}</td>
                  <td className="py-1 pr-3">{stars(m.average_rating)}</td>
                  <td className="py-1">{rate(m.acceptance_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('topRated.title')}</CardTitle>
          <CardDescription>{t('topRated.description')}</CardDescription>
        </CardHeader>
        <CardContent>
          {stats.top_rated_looks.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('topRated.empty')}</p>
          ) : (
            <ol className="space-y-2">
              {stats.top_rated_looks.map((look) => (
                <li key={look.outfit_id}>
                  <Link
                    href={`/dashboard/outfits/${look.outfit_id}`}
                    className="flex items-center gap-3 rounded-lg p-1 hover:bg-muted transition-colors"
                  >
                    <div className="flex gap-1">
                      {look.thumbnail_urls.map((url) => (
                        <Thumb key={url} url={url} alt={occasionLabel(look.occasion)} />
                      ))}
                    </div>
                    <span className="flex-1 min-w-0 text-sm">
                      {t('topRated.whose', { name: nameOf(look.user_id), occasion: occasionLabel(look.occasion) })}
                    </span>
                    <span className="text-sm text-muted-foreground">
                      {t('topRated.rating', { value: look.average_rating.toFixed(1), count: look.ratings })}
                    </span>
                  </Link>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-2">
        {stats.members.map((m) => (
          <Card key={m.user_id}>
            <CardHeader>
              <CardTitle>{m.display_name}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div>
                <h3 className="text-sm font-medium mb-1">{t('items.mostWorn')}</h3>
                {m.most_worn.length === 0 ? (
                  <p className="text-sm text-muted-foreground">{t('items.none')}</p>
                ) : (
                  <ul className="space-y-1">
                    {m.most_worn.map((item) => (
                      <ItemRow key={item.id} item={item} note={t('items.wears', { count: item.wear_count })} />
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <h3 className="text-sm font-medium mb-1">{t('items.notWornLately')}</h3>
                {m.not_worn_lately.length === 0 ? (
                  <p className="text-sm text-muted-foreground">{t('items.none')}</p>
                ) : (
                  <ul className="space-y-1">
                    {m.not_worn_lately.map((item) => (
                      <ItemRow
                        key={item.id}
                        item={item}
                        note={item.last_worn_at ? t('items.lastWorn', {
                            date: formatDate(item.last_worn_at, locale, { month: 'short', year: 'numeric' }),
                          }) : t('items.neverWorn')}
                      />
                    ))}
                  </ul>
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </section>
  );
}

// The family feed's stats and rankings; the feed itself stays as it is.
export function FamilyStatsSection() {
  const { data, isLoading, isError } = useFamilyStats();
  if (isLoading) return <Skeleton className="h-40 w-full" />;
  if (isError || !data) return null;
  return <FamilyStatsView stats={data} />;
}
