import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { JoinedSchedules, ScheduleMembersPicker } from '@/components/notifications/schedule-members'

const family = {
  members: [
    { id: 'me', display_name: 'Rowan' },
    { id: 'kid', display_name: 'Owly' },
    { id: 'partner', display_name: 'Kane' },
  ],
}
vi.mock('@/lib/hooks/use-family', () => ({
  useFamily: () => ({ data: family }),
  useCurrentFamilyMember: () => ({ member: family.members[0], isPending: false, isError: false }),
}))
const leave = vi.hoisted(() => ({ mutateAsync: vi.fn(), isPending: false }))
vi.mock('@/lib/hooks/use-notifications', () => ({
  useJoinedSchedules: () => ({
    data: [
      {
        id: 's1',
        user_id: 'partner',
        owner_name: 'Kane',
        day_of_week: 5,
        notification_time: '08:00',
        occasion: 'casual',
        enabled: true,
        notify_day_before: false,
        created_at: '',
        updated_at: '',
      },
    ],
  }),
  useLeaveSchedule: () => leave,
}))
vi.mock('@/lib/hooks/use-translated-constants', () => ({ useOccasionLabel: () => (o: string) => o }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

beforeEach(() => vi.clearAllMocks())

describe('ScheduleMembersPicker', () => {
  it('offers every other family member and adds the one ticked', () => {
    const onChange = vi.fn()
    render(<ScheduleMembersPicker idPrefix="p" value={['partner']} onChange={onChange} />)

    expect(screen.queryByLabelText('Rowan')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Kane')).toBeChecked()
    fireEvent.click(screen.getByLabelText('Owly'))
    expect(onChange).toHaveBeenCalledWith(['partner', 'kid'])
  })
})

describe('JoinedSchedules', () => {
  it('lists the schedules you are in and takes you off one', async () => {
    render(<JoinedSchedules />)

    expect(screen.getByText('schedule.joined.whose')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /schedule.joined.takeMeOff/ }))
    expect(leave.mutateAsync).toHaveBeenCalledWith('s1')
  })
})
