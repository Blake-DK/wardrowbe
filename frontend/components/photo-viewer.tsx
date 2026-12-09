'use client';

import { useState } from 'react';
import { ExternalLink, ZoomIn, ZoomOut } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';

// A photo at full size over the whole screen. Tap it (or the button) to zoom in, then
// scroll or drag to look around; a phone can also pinch.
export function PhotoViewer({
  src,
  alt,
  open,
  onOpenChange,
}: {
  src: string;
  alt: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const t = useTranslations('wardrobe.itemDetail.photoViewer');
  const [zoomed, setZoomed] = useState(false);

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setZoomed(false);
        onOpenChange(next);
      }}
    >
      <DialogContent className="max-w-none w-screen h-[100dvh] p-0 gap-0 border-0 rounded-none sm:rounded-none bg-black flex flex-col">
        <DialogTitle className="sr-only">{alt}</DialogTitle>
        <div className="flex gap-2 p-2 pr-12">
          <Button size="sm" variant="secondary" onClick={() => setZoomed((z) => !z)}>
            {zoomed ? <ZoomOut className="h-4 w-4 mr-1.5" /> : <ZoomIn className="h-4 w-4 mr-1.5" />}
            {zoomed ? t('zoomOut') : t('zoomIn')}
          </Button>
          <Button size="sm" variant="secondary" asChild>
            <a href={src} target="_blank" rel="noopener noreferrer">
              <ExternalLink className="h-4 w-4 mr-1.5" />
              {t('openOriginal')}
            </a>
          </Button>
        </div>
        <div className="flex-1 min-h-0 overflow-auto">
          {/* A plain img: the full original, not a resized copy. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={src}
            alt={alt}
            onClick={() => setZoomed((z) => !z)}
            className={
              zoomed
                ? 'max-w-none w-[250%] sm:w-[200%] cursor-zoom-out'
                : 'w-full h-full object-contain cursor-zoom-in'
            }
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}
