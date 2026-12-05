import React from 'react'
import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ActingAsBanner } from '@/components/switch-person'
import { ACT_AS_COOKIE, actingAs, switchPerson } from '@/lib/act-as'

vi.mock('@/lib/hooks/use-auth', () => ({
  useAuth: () => ({ user: { id: 'amy-id', display_name: 'Amy' } }),
}))
vi.mock('@/lib/hooks/use-family', () => ({ useFamily: () => ({ data: null }) }))

function clearCookie() {
  document.cookie = `${ACT_AS_COOKIE}=;path=/;max-age=0`
}

describe('switch person', () => {
  const originalLocation = window.location
  const assign = vi.fn()

  beforeEach(() => {
    clearCookie()
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, protocol: 'http:', assign },
    })
  })

  afterEach(() => {
    clearCookie()
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
  })

  it('stores the chosen member and reloads the dashboard', () => {
    switchPerson('amy-id')

    expect(actingAs()).toBe('amy-id')
    expect(assign).toHaveBeenCalledWith('/dashboard')
  })

  it('shows who you are using and switches back', () => {
    switchPerson('amy-id')
    render(<ActingAsBanner />)

    expect(screen.getByText('actingAs')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'switchBack' }))

    expect(actingAs()).toBeNull()
  })

  it('shows nothing when you are yourself', () => {
    const { container } = render(<ActingAsBanner />)

    expect(container).toBeEmptyDOMElement()
  })
})
