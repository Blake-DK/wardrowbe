import { NextRequest, NextResponse } from 'next/server';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const KINDS = new Set(['authorization-server', 'protected-resource']);

function backendUrl(): string {
  const url =
    process.env.BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://backend:8000';
  return url.replace(/\/+$/, '');
}

// OAuth discovery documents for MCP clients, reached through the /.well-known rewrites in
// next.config.js. The backend writes them, from its APP_URL.
export async function GET(_request: NextRequest, { params }: { params: Promise<{ kind: string }> }) {
  const { kind } = await params;
  if (!KINDS.has(kind)) return NextResponse.json({ detail: 'Not Found' }, { status: 404 });
  let upstream: Response;
  try {
    upstream = await fetch(`${backendUrl()}/api/v1/oauth/metadata/${kind}`, { cache: 'no-store' });
  } catch {
    return NextResponse.json({ detail: 'Backend unreachable' }, { status: 502 });
  }
  return new NextResponse(upstream.body, {
    status: upstream.status,
    headers: {
      'content-type': 'application/json',
      // Browser-based MCP clients read these from another origin.
      'access-control-allow-origin': '*',
    },
  });
}
