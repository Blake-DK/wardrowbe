'use client';

// Insights' plain sections: what you wear, spending and cost per wear, how suggestions are going.

import {
  Shirt,
  Sparkles,
  TrendingUp,
  Activity,
  Lightbulb,
  PieChart,
  BarChart,
  Wallet,
  Clock,
  Coins,
} from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { Progress } from '@/components/ui/progress';
import { useAnalytics, type ItemCostPerWear, type WearStats } from '@/lib/hooks/use-analytics';
import { AcceptanceTrendChart, ratedWeeks } from '@/components/acceptance-trend-chart';
import { SpendingByTypeChart, SpendingByYearChart } from '@/components/spending-charts';
import { formatPrice } from '@/lib/utils';
import { useColorLabel, useTypeLabel } from '@/lib/hooks/use-translated-constants';
import { useAnalyticsInsightLines } from '@/lib/hooks/use-insight-text';
import { colorSwatch } from '@/lib/colors';
import Image from 'next/image';
import Link from 'next/link';
import { useLocale, useTranslations } from 'next-intl';

function StatCard({
  title,
  value,
  description,
  icon: Icon,
  trend,
}: {
  title: string;
  value: string | number;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
  trend?: 'up' | 'down' | 'neutral';
}) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
        <CardTitle className="text-sm font-medium">{title}</CardTitle>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold">{value}</div>
        <p className="text-xs text-muted-foreground flex items-center gap-1">
          {trend === 'up' && <TrendingUp className="h-3 w-3 text-green-500" />}
          {trend === 'down' && <TrendingUp className="h-3 w-3 text-red-500 rotate-180" />}
          {description}
        </p>
      </CardContent>
    </Card>
  );
}

function LoadingSkeleton() {
  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {[1, 2, 3, 4].map((i) => (
          <Card key={i}>
            <CardHeader className="pb-2">
              <Skeleton className="h-4 w-24" />
            </CardHeader>
            <CardContent>
              <Skeleton className="h-8 w-16 mb-1" />
              <Skeleton className="h-3 w-32" />
            </CardContent>
          </Card>
        ))}
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-32" />
          </CardHeader>
          <CardContent>
            <div className="space-y-2">
              {[1, 2, 3, 4, 5].map((i) => (
                <Skeleton key={i} className="h-6 w-full" />
              ))}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-32" />
          </CardHeader>
          <CardContent>
            <div className="space-y-2">
              {[1, 2, 3, 4, 5].map((i) => (
                <Skeleton key={i} className="h-6 w-full" />
              ))}
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function ColorBar({ color, percentage }: { color: string; percentage: number }) {
  const t = useTranslations('analytics');
  const colorLabel = useColorLabel();

  return (
    <div className="flex items-center gap-3">
      <div className="w-4 h-4 rounded border" style={{ backgroundColor: colorSwatch(color) }} />
      <div className="flex-1">
        <div className="flex justify-between text-sm mb-1">
          <span>{colorLabel(color)}</span>
          <span className="text-muted-foreground">{t('percent', { value: percentage.toFixed(1) })}</span>
        </div>
        <Progress value={percentage} className="h-2" />
      </div>
    </div>
  );
}

export function ItemCard({
  item,
  badge,
}: {
  item: { id: string; name: string | null; type: string; thumbnail_url: string | null; wear_count: number };
  badge?: string;
}) {
  const typeLabel = useTypeLabel();
  const t = useTranslations('analytics');
  return (
    <Link
      href={`/dashboard/wardrobe?item=${item.id}`}
      className="flex items-center gap-3 p-2 rounded-lg hover:bg-muted transition-colors"
    >
      <div className="w-12 h-12 rounded bg-tile overflow-hidden relative flex-shrink-0">
        {item.thumbnail_url ? (
          <Image
            src={item.thumbnail_url}
            alt={item.name || typeLabel(item.type)}
            fill
            className="object-cover"
            sizes="48px"
          />
        ) : (
          <div className="w-full h-full flex items-center justify-center">
            <Shirt className="h-6 w-6 text-muted-foreground" />
          </div>
        )}
      </div>
      <div className="flex-1 min-w-0">
        <p className="font-medium truncate">{item.name || typeLabel(item.type)}</p>
        <p className="text-sm text-muted-foreground capitalize">{typeLabel(item.type)}</p>
      </div>
      <Badge variant="secondary">{badge ?? t('wearCount', { count: item.wear_count })}</Badge>
    </Link>
  );
}

export function Section({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {children}
    </section>
  );
}

function ItemList({
  title,
  description,
  empty,
  items,
}: {
  title: string;
  description: string;
  empty: string;
  items: WearStats[];
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        {items.length === 0 ? (
          <p className="text-muted-foreground text-sm">{empty}</p>
        ) : (
          <div className="space-y-1">
            {items.map((item) => (
              <ItemCard key={item.id} item={item} />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function CostPerWearList({ title, description, items }: { title: string; description: string; items: ItemCostPerWear[] }) {
  const t = useTranslations('analytics.spending.costPerWear');
  const locale = useLocale();
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Coins className="h-5 w-5" />
          {title}
        </CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        {items.length === 0 ? (
          <p className="text-muted-foreground text-sm">{t('noData')}</p>
        ) : (
          <div className="space-y-1">
            {items.map((item) => (
              <ItemCard
                key={item.id}
                item={item}
                badge={t('perWear', { amount: formatPrice(item.cost_per_wear, locale) })}
              />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function InsightsStatistics() {
  const typeLabel = useTypeLabel();
  const t = useTranslations('analytics');
  const ts = useTranslations('analytics.sections');
  const locale = useLocale();
  const { data, isLoading, isError } = useAnalytics(60);
  const insights = useAnalyticsInsightLines(data);

  if (isLoading) {
    return <LoadingSkeleton />;
  }

  if (isError || !data) {
    return (
      <div className="text-center py-8 text-red-500">
        {t('loadError')}
      </div>
    );
  }

  const { wardrobe, color_distribution, type_distribution, most_worn, never_worn, acceptance_trend, spending } = data;
  const notWornLately = data.not_worn_lately ?? [];

  return (
    <div className="space-y-10">
      <Section title={ts('wear.title')} description={ts('wear.description')}>
        <div className="grid gap-4 md:grid-cols-2">
          <StatCard
            title={t('stats.totalItems.title')}
            value={wardrobe.total_items}
            description={t('stats.totalItems.description', { count: wardrobe.items_by_status.ready })}
            icon={Shirt}
          />
          <StatCard
            title={t('stats.totalWears.title')}
            value={wardrobe.total_wears}
            description={ts('wear.totalWearsDescription')}
            icon={Activity}
          />
        </div>

        <div className="grid gap-4 md:grid-cols-3">
          <ItemList
            title={t('insights.mostWorn.title')}
            description={t('insights.mostWorn.description')}
            empty={t('insights.mostWorn.noData')}
            items={most_worn}
          />
          <ItemList
            title={ts('wear.notWornLately.title')}
            description={ts('wear.notWornLately.description')}
            empty={ts('wear.notWornLately.noData')}
            items={notWornLately}
          />
          <ItemList
            title={t('insights.neverWorn.title')}
            description={t('insights.neverWorn.description')}
            empty={t('insights.neverWorn.noData')}
            items={never_worn}
          />
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <PieChart className="h-5 w-5" />
                {t('insights.colorDistribution.title')}
              </CardTitle>
              <CardDescription>{t('insights.colorDistribution.description')}</CardDescription>
            </CardHeader>
            <CardContent>
              {color_distribution.length === 0 ? (
                <p className="text-muted-foreground text-sm">{t('insights.colorDistribution.noData')}</p>
              ) : (
                <div className="space-y-3">
                  {color_distribution.slice(0, 8).map((color) => (
                    <ColorBar key={color.color} color={color.color} percentage={color.percentage} />
                  ))}
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <BarChart className="h-5 w-5" />
                {t('insights.itemTypes.title')}
              </CardTitle>
              <CardDescription>{t('insights.itemTypes.description')}</CardDescription>
            </CardHeader>
            <CardContent>
              {type_distribution.length === 0 ? (
                <p className="text-muted-foreground text-sm">{t('insights.itemTypes.noData')}</p>
              ) : (
                <div className="space-y-3">
                  {type_distribution.map((type) => (
                    <div key={type.type} className="flex items-center justify-between">
                      <span className="capitalize">{typeLabel(type.type)}</span>
                      <div className="flex items-center gap-2">
                        <Progress value={type.percentage} className="w-24 h-2" />
                        <span className="text-sm text-muted-foreground w-12 text-right">
                          {type.count}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </Section>

      {spending && (
        <Section title={ts('spending.title')} description={ts('spending.description')}>
          <div className="grid gap-4 md:grid-cols-2">
            <StatCard
              title={t('stats.totalInvestment.title')}
              value={spending.priced_items > 0 ? formatPrice(spending.total, locale) : '-'}
              description={
                spending.priced_items > 0 && spending.average != null
                  ? t('stats.totalInvestment.description', {
                      count: spending.priced_items,
                      average: formatPrice(spending.average, locale),
                    })
                  : t('stats.totalInvestment.noData')
              }
              icon={Wallet}
            />
            <StatCard
              title={t('spending.costPerWear.title')}
              value={spending.cost_per_wear != null ? formatPrice(spending.cost_per_wear, locale) : '-'}
              description={
                spending.cost_per_wear != null
                  ? t('spending.costPerWear.description')
                  : t('spending.costPerWear.noData')
              }
              icon={Coins}
            />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <CostPerWearList
              title={t('spending.costPerWear.bestValue.title')}
              description={t('spending.costPerWear.bestValue.description')}
              items={spending.best_value ?? []}
            />
            <CostPerWearList
              title={t('spending.costPerWear.leastValue.title')}
              description={t('spending.costPerWear.leastValue.description')}
              items={spending.least_value ?? []}
            />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Wallet className="h-5 w-5" />
                  {t('spending.byYear.title')}
                </CardTitle>
                <CardDescription>{t('spending.byYear.description')}</CardDescription>
              </CardHeader>
              <CardContent>
                <SpendingByYearChart spending={spending} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Wallet className="h-5 w-5" />
                  {t('spending.byType.title')}
                </CardTitle>
                <CardDescription>{t('spending.byType.description')}</CardDescription>
              </CardHeader>
              <CardContent>
                <SpendingByTypeChart spending={spending} />
              </CardContent>
            </Card>
          </div>
        </Section>
      )}

      <Section title={ts('suggestions.title')} description={ts('suggestions.description')}>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
          <StatCard
            title={t('stats.outfitsGenerated.title')}
            value={wardrobe.total_outfits}
            description={t('stats.outfitsGenerated.description', { count: wardrobe.outfits_this_week })}
            icon={Sparkles}
          />
          <StatCard
            title={t('stats.acceptanceRate.title')}
            value={wardrobe.acceptance_rate != null ? t('percent', { value: wardrobe.acceptance_rate }) : '-'}
            description={wardrobe.acceptance_rate != null ? t('stats.acceptanceRate.description') : t('stats.totalWears.noData')}
            icon={TrendingUp}
            trend={wardrobe.acceptance_rate != null && wardrobe.acceptance_rate > 50 ? 'up' : undefined}
          />
          <StatCard
            title={ts('suggestions.averageRating')}
            value={wardrobe.average_rating != null ? wardrobe.average_rating.toFixed(1) : '-'}
            description={
              wardrobe.average_rating != null
                ? t('stats.avgRating', { rating: wardrobe.average_rating })
                : ts('suggestions.noRatings')
            }
            icon={Activity}
          />
          <StatCard
            title={ts('suggestions.looksWorn')}
            value={wardrobe.looks_worn ?? 0}
            description={ts('suggestions.looksWornDescription')}
            icon={Clock}
          />
        </div>

        {ratedWeeks(acceptance_trend).length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle>{t('insights.acceptanceTrend.title')}</CardTitle>
              <CardDescription>{t('insights.acceptanceTrend.description')}</CardDescription>
            </CardHeader>
            <CardContent>
              <AcceptanceTrendChart data={acceptance_trend} />
            </CardContent>
          </Card>
        )}

        {insights.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Lightbulb className="h-5 w-5" />
                {t('insights.title')}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="space-y-2">
                {insights.map((insight, i) => (
                  <li key={i} className="flex items-start gap-2 text-sm">
                    <div className="h-1.5 w-1.5 rounded-full bg-primary mt-2 flex-shrink-0" />
                    <span>{insight}</span>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        )}
      </Section>
    </div>
  );
}
