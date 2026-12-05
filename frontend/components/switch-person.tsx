'use client';

import { useEffect, useState } from 'react';
import { useSession } from 'next-auth/react';
import { useTranslations } from 'next-intl';
import { Check, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useAuth } from '@/lib/hooks/use-auth';
import { useFamily } from '@/lib/hooks/use-family';
import { actingAs, switchPerson } from '@/lib/act-as';

function useActingAs(): string | null {
  // Read after mount: the cookie is not known while rendering on the server.
  const [id, setId] = useState<string | null>(null);
  useEffect(() => setId(actingAs()), []);
  return id;
}

export function SwitchPerson() {
  const t = useTranslations('nav');
  const { user } = useAuth();
  const { data: session } = useSession();
  const { data: family } = useFamily();

  if (!family?.members || family.members.length < 2) return null;
  const ownEmail = session?.user?.email?.toLowerCase();

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={t('switchPerson')}>
          <Users className="h-5 w-5" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-48">
        <div className="px-2 py-1.5 text-sm font-semibold">{t('switchPerson')}</div>
        {family.members.map((member) => {
          const current = member.id === user?.id;
          const isMe = !!ownEmail && member.email.toLowerCase() === ownEmail;
          return (
            <DropdownMenuItem
              key={member.id}
              className="min-h-11 text-base"
              disabled={current}
              onSelect={() => switchPerson(isMe ? null : member.id)}
            >
              {current ? <Check className="mr-2 h-4 w-4" /> : <span className="mr-2 w-4" />}
              {member.display_name}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function ActingAsBanner() {
  const t = useTranslations('nav');
  const { user } = useAuth();
  const acting = useActingAs();

  if (!acting || !user || acting !== user.id) return null;
  return (
    <div className="flex items-center justify-between gap-3 bg-primary px-4 py-2 text-sm text-primary-foreground">
      <span className="font-medium">{t('actingAs', { name: user.display_name })}</span>
      <Button
        size="sm"
        variant="secondary"
        className="h-9 shrink-0"
        onClick={() => switchPerson(null)}
      >
        {t('switchBack')}
      </Button>
    </div>
  );
}
