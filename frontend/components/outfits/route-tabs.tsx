'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { cn } from '@/lib/utils';

export interface RouteTab {
  label: string;
  href: string;
  // Paths that also count as this tab, e.g. its sub-pages.
  match?: (pathname: string) => boolean;
}

// A row of links styled as tabs; it scrolls sideways when it does not fit, so more can be added.
export function RouteTabs({ tabs, label, size = 'md' }: { tabs: RouteTab[]; label: string; size?: 'md' | 'sm' }) {
  const pathname = usePathname();
  return (
    <nav aria-label={label} className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
      <ul className={cn('flex w-max gap-1', size === 'md' ? 'border-b' : 'gap-2')}>
        {tabs.map((tab) => {
          const active = tab.match ? tab.match(pathname) : pathname === tab.href;
          return (
            <li key={tab.href}>
              <Link
                href={tab.href}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'inline-flex items-center whitespace-nowrap font-medium transition-colors',
                  size === 'md'
                    ? cn(
                        '-mb-px border-b-2 px-4 py-2 text-sm',
                        active
                          ? 'border-primary text-foreground'
                          : 'border-transparent text-muted-foreground hover:text-foreground',
                      )
                    : cn(
                        'rounded-full border-2 px-4 py-1.5 text-sm',
                        active
                          ? 'border-primary bg-primary/10 text-primary'
                          : 'border-muted bg-background hover:border-muted-foreground/50',
                      ),
                )}
              >
                {tab.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
