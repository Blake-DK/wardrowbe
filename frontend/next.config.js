const createNextIntlPlugin = require('next-intl/plugin');
const outfitRedirects = require('./outfit-redirects');

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  images: {
    unoptimized: true,
  },
  // Skip type checking during build (already done in CI); Next 16 no longer lints on build.
  typescript: {
    ignoreBuildErrors: true,
  },
  // /api/v1/* is proxied by app/api/v1/[...path]/route.ts rather than a rewrite here, because
  // rewrites() is serialized into routes-manifest.json at build time and so cannot honor a
  // runtime BACKEND_URL in the prebuilt image.
  // OAuth discovery for MCP clients lives at the site root, which the reverse proxy sends here;
  // the rewrite is to a route handler of this app, so it needs nothing from the environment.
  async redirects() {
    return outfitRedirects;
  },
  async rewrites() {
    return [
      { source: '/.well-known/oauth-authorization-server', destination: '/oauth-metadata/authorization-server' },
      { source: '/.well-known/oauth-authorization-server/:path*', destination: '/oauth-metadata/authorization-server' },
      { source: '/.well-known/oauth-protected-resource', destination: '/oauth-metadata/protected-resource' },
      { source: '/.well-known/oauth-protected-resource/:path*', destination: '/oauth-metadata/protected-resource' },
    ];
  },
};

const withNextIntl = createNextIntlPlugin();
module.exports = withNextIntl(nextConfig);
