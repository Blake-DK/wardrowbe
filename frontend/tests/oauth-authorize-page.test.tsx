import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NextIntlClientProvider } from 'next-intl'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OAuthAuthorizePage from '@/app/oauth/authorize/page'

vi.unmock('next-intl')
vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { accessToken: 'token' }, status: 'authenticated' }),
}))

const QUERY =
  'client_id=abc&redirect_uri=https%3A%2F%2Fclaude.ai%2Fcb&response_type=code&code_challenge=x&state=s1'
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(QUERY),
}))

const catalog = (namespace: string) =>
  JSON.parse(readFileSync(resolve(__dirname, '..', 'messages', 'en', `${namespace}.json`), 'utf8'))
const messages = { auth: catalog('auth'), errors: catalog('errors') }

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        <OAuthAuthorizePage />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  )
}

describe('OAuthAuthorizePage', () => {
  const assign = vi.fn()

  beforeEach(() => {
    vi.mocked(global.fetch).mockReset()
    assign.mockReset()
    Object.defineProperty(window, 'location', { value: { ...window.location, assign }, writable: true })
  })

  it('names the app and sends the browser back with the code once allowed', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/oauth/authorize/check'))
        return new Response(JSON.stringify({ client_name: 'Claude', redirect_host: 'claude.ai' }))
      if (url.endsWith('/oauth/authorize')) {
        expect(JSON.parse(String(init?.body))).toMatchObject({ client_id: 'abc', state: 's1', decision: 'allow' })
        return new Response(JSON.stringify({ redirect_to: 'https://claude.ai/cb?code=c&state=s1' }))
      }
      return new Response('{}', { status: 404 })
    })

    renderPage()

    expect(await screen.findByText('Claude wants to use your wardrobe.')).toBeInTheDocument()
    expect(screen.getByText("You'll go back to claude.ai.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://claude.ai/cb?code=c&state=s1'))
  })

  it('shows an error and no buttons for a request the server refuses', async () => {
    vi.mocked(global.fetch).mockResolvedValue(
      new Response(JSON.stringify({ detail: 'x', error_code: 'OAUTH_INVALID_CLIENT' }), { status: 400 }),
    )

    renderPage()

    await waitFor(() => expect(screen.queryByRole('button', { name: 'Allow' })).not.toBeInTheDocument())
    expect(
      await screen.findByText(messages.errors.OAUTH_INVALID_CLIENT ?? messages.auth.oauth.invalid),
    ).toBeInTheDocument()
  })
})
