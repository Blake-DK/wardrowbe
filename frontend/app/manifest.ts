import type { MetadataRoute } from 'next';

// Installed from "Add to Home Screen", the app opens on its own, without the browser around it.
// The scope is the whole site, so links inside the app stay inside it.
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: '/',
    name: 'Wardrowbe',
    short_name: 'Wardrowbe',
    description: 'AI-powered wardrobe management and outfit recommendations',
    start_url: '/dashboard',
    scope: '/',
    display: 'standalone',
    background_color: '#ffffff',
    theme_color: '#ffffff',
    icons: [
      { src: '/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: '/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    ],
  };
}
