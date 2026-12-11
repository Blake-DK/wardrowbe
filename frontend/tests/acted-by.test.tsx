import React from 'react'
import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ActedBy, answerKind } from '@/components/acted-by'
import { SwitchPerson } from '@/components/switch-person'

vi.mock('next-intl', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string, params?: { name?: string }) =>
    params?.name ? `${key}:${params.name}` : key,
}))

const state = vi.hoisted(() => ({
  sessionEmail: 'sam@example.com',
  family: {
    members: [
      { id: 'sam-id', display_name: 'Sam', email: 'sam@example.com', life_stage: 'adult' },
      { id: 'kit-id', display_name: 'Kit', email: 'kit@example.com', life_stage: 'child' },
    ],
  },
}))

vi.mock('@/lib/hooks/use-family', () => ({ useFamily: () => ({ data: state.family }) }))
vi.mock('@/lib/hooks/use-auth', () => ({ useAuth: () => ({ user: { id: 'sam-id' } }) }))
vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { email: state.sessionEmail } }, status: 'authenticated' }),
}))

describe('ActedBy', () => {
  it('names the family member who really did it', () => {
    render(<ActedBy id="sam-id" kind="accepted" />)

    expect(screen.getByText('accepted:Sam')).toBeInTheDocument()
  })

  it('shows nothing when the owner did it themself', () => {
    const { container } = render(<ActedBy id={null} kind="feedback" />)

    expect(container).toBeEmptyDOMElement()
  })

  it('says someone else for a person no longer in the family', () => {
    render(<ActedBy id="gone-id" kind="logged" />)

    expect(screen.getByText('logged:someone')).toBeInTheDocument()
  })

  it('picks the wording from the answer', () => {
    expect(['accepted', 'rejected', 'skipped', 'expired'].map(answerKind)).toEqual([
      'accepted',
      'rejected',
      'skipped',
      'answered',
    ])
  })
})

describe('SwitchPerson for a child', () => {
  beforeEach(() => {
    state.sessionEmail = 'sam@example.com'
  })

  it('is offered to an adult', () => {
    render(<SwitchPerson />)

    expect(screen.getByRole('button', { name: 'switchPerson' })).toBeInTheDocument()
  })

  it('is hidden from a child', () => {
    state.sessionEmail = 'kit@example.com'
    const { container } = render(<SwitchPerson />)

    expect(container).toBeEmptyDOMElement()
  })
})
