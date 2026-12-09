'use client';

import { useRef } from 'react';
import Image from 'next/image';
import { Loader2, Trash2, Upload, User } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { useDescribeError } from '@/lib/errors';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import {
  useRemoveTryOnPhoto,
  useSetTryOnPhoto,
  useTryOnAvailable,
  useTryOnPhoto,
} from '@/lib/hooks/use-try-on';

export const TRY_ON_TIPS = ['fullBody', 'light', 'background', 'upright'] as const;

export function TryOnPhotoCard() {
  const available = useTryOnAvailable();
  if (!available) return null;
  return <TryOnPhotoCardBody />;
}

function TryOnPhotoCardBody() {
  const t = useTranslations('tryOn.photo');
  const describeError = useDescribeError();
  const { data: photo, isLoading } = useTryOnPhoto();
  const setPhoto = useSetTryOnPhoto();
  const removePhoto = useRemoveTryOnPhoto();
  const input = useRef<HTMLInputElement>(null);

  const choose = async (file: File | undefined) => {
    if (!file) return;
    try {
      await setPhoto.mutateAsync(file);
      toast.success(t('saved'));
    } catch (error) {
      toast.error(describeError(error, t('saveError')));
    } finally {
      if (input.current) input.current.value = '';
    }
  };

  const remove = async () => {
    try {
      await removePhoto.mutateAsync();
      toast.success(t('removed'));
    } catch (error) {
      toast.error(describeError(error, t('removeError')));
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <User className="h-5 w-5" />
          {t('title')}
        </CardTitle>
        <CardDescription>{t('description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-4 sm:flex-row">
          <div className="relative aspect-[3/4] w-32 shrink-0 overflow-hidden rounded-md border bg-muted">
            {isLoading ? (
              <Loader2 className="absolute inset-0 m-auto h-5 w-5 animate-spin text-muted-foreground" />
            ) : photo ? (
              <Image
                src={photo.medium_url || photo.image_url}
                alt={t('alt')}
                fill
                className="object-cover"
                sizes="128px"
                unoptimized
              />
            ) : (
              <User className="absolute inset-0 m-auto h-10 w-10 text-muted-foreground" />
            )}
          </div>
          <div className="space-y-2 text-sm">
            <p className="font-medium">{t('tipsTitle')}</p>
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              {TRY_ON_TIPS.map((tip) => (
                <li key={tip}>{t(`tips.${tip}`)}</li>
              ))}
            </ul>
            <p className="text-muted-foreground">{t('privacy')}</p>
          </div>
        </div>
        <input
          ref={input}
          type="file"
          accept={ACCEPTED_IMAGE_INPUT}
          className="hidden"
          aria-label={t('choose')}
          onChange={(e) => choose(e.target.files?.[0])}
        />
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => input.current?.click()} disabled={setPhoto.isPending}>
            {setPhoto.isPending ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Upload className="mr-2 h-4 w-4" />
            )}
            {photo ? t('change') : t('choose')}
          </Button>
          {photo && (
            <Button variant="outline" onClick={remove} disabled={removePhoto.isPending}>
              <Trash2 className="mr-2 h-4 w-4" />
              {t('remove')}
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
