'use client';

import { useState } from 'react';
import Image from 'next/image';
import { useTranslations } from 'next-intl';

function pointIn(e: React.MouseEvent<HTMLElement>) {
  const box = e.currentTarget.getBoundingClientRect();
  return {
    x: Math.min(100, Math.max(0, ((e.clientX - box.left) / box.width) * 100)),
    y: Math.min(100, Math.max(0, ((e.clientY - box.top) / box.height) * 100)),
  };
}

// A photo that zooms in place, as in the item window: a tap zooms in on that spot, moving the
// pointer pans, a tap zooms out. Fills its parent, which must be positioned and clip overflow.
export function ZoomableImage({
  src,
  alt,
  sizes,
  zoomedSizes = '300vw',
  scale = 3,
  className = 'object-contain',
}: {
  src: string;
  alt: string;
  sizes: string;
  zoomedSizes?: string;
  scale?: number;
  className?: string;
}) {
  const t = useTranslations('wardrobe.itemDetail.photoZoom');
  // Where the photo is zoomed in, as percentages of its box; null when not zoomed.
  const [zoomAt, setZoomAt] = useState<{ x: number; y: number } | null>(null);
  return (
    <>
      <Image
        src={src}
        alt={alt}
        fill
        className={`${className} transition-transform duration-200`}
        // A larger copy while zoomed, so details stay sharp.
        sizes={zoomAt ? zoomedSizes : sizes}
        style={
          zoomAt
            ? { transform: `scale(${scale})`, transformOrigin: `${zoomAt.x}% ${zoomAt.y}%` }
            : undefined
        }
      />
      <button
        type="button"
        className={`absolute inset-0 ${zoomAt ? 'cursor-zoom-out touch-none' : 'cursor-zoom-in'}`}
        onClick={(e) => setZoomAt((z) => (z ? null : pointIn(e)))}
        onPointerMove={(e) => zoomAt && setZoomAt(pointIn(e))}
        aria-label={zoomAt ? t('out') : t('in')}
        aria-pressed={!!zoomAt}
      />
    </>
  );
}
