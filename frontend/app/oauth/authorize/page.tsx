'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useRouter, useSearchParams } from 'next/navigation';
import { useSession } from 'next-auth/react';
import { useTranslations } from 'next-intl';
import { Loader2, PlugZap } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { api } from '@/lib/api';
import { useDescribeError } from '@/lib/errors';
import { queryKeys } from '@/lib/hooks/query-keys';
import { applySessionToken, useSetTokenIfAvailable } from '@/lib/hooks/use-session-token';

const PARAMS = [
  'client_id',
  'redirect_uri',
  'response_type',
  'code_challenge',
  'code_challenge_method',
  'state',
  'scope',
  'resource',
] as const;

interface ClientInfo {
  client_name: string;
  redirect_host: string;
}

// An app (claude.ai, Home Assistant, ...) asks to use this wardrobe through MCP. Allowing it
// gives the app an API key, listed and revocable under API keys in Settings.
function AuthorizeContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { data: session, status } = useSession();
  const t = useTranslations('auth.oauth');
  const describeError = useDescribeError();
  const [error, setError] = useState<string | null>(null);
  useSetTokenIfAvailable();
  const [sending, setSending] = useState(false);

  const request = useMemo(() => {
    const body: Record<string, string> = {};
    for (const name of PARAMS) {
      const value = searchParams.get(name);
      if (value !== null) body[name] = value;
    }
    return body;
  }, [searchParams]);

  useEffect(() => {
    if (status === 'unauthenticated') {
      const here = `/oauth/authorize?${searchParams.toString()}`;
      router.replace(`/login?callbackUrl=${encodeURIComponent(here)}`);
    }
  }, [status, router, searchParams]);

  const check = useQuery({
    queryKey: queryKeys.oauthCheck(request),
    queryFn: () => api.post<ClientInfo>('/oauth/authorize/check', request),
    enabled: status === 'authenticated' && !!session?.accessToken,
    retry: false,
  });
  const client = check.data;
  const shownError = error ?? (check.error ? describeError(check.error, t('invalid')) : null);

  const decide = async (decision: 'allow' | 'deny') => {
    setSending(true);
    try {
      applySessionToken(session);
      const { redirect_to } = await api.post<{ redirect_to: string }>('/oauth/authorize', {
        ...request,
        decision,
      });
      window.location.assign(redirect_to);
    } catch (e) {
      setError(describeError(e, t('invalid')));
      setSending(false);
    }
  };

  if (shownError) {
    return (
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle>{t('title')}</CardTitle>
          <CardDescription className="text-destructive">{shownError}</CardDescription>
        </CardHeader>
      </Card>
    );
  }

  if (!client) {
    return <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />;
  }

  return (
    <Card className="w-full max-w-md">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <PlugZap className="h-5 w-5" />
          {t('title')}
        </CardTitle>
        <CardDescription>{t('question', { app: client.client_name })}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm">{t('access')}</p>
        <p className="text-sm text-muted-foreground">
          {t('returnsTo', { host: client.redirect_host })}
        </p>
        <p className="text-sm text-muted-foreground">{t('revoke')}</p>
        <div className="flex gap-2">
          <Button disabled={sending} onClick={() => decide('allow')}>
            {sending && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            {t('allow')}
          </Button>
          <Button variant="outline" disabled={sending} onClick={() => decide('deny')}>
            {t('deny')}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export default function OAuthAuthorizePage() {
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Suspense fallback={<Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />}>
        <AuthorizeContent />
      </Suspense>
    </div>
  );
}
