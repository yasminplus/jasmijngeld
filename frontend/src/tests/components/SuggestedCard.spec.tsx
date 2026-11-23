import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { SuggestedCard } from '@/components/groups/suggested-card'
import { type ExpenseGroup, type Transfer } from '@/services/groups'

const group: ExpenseGroup = {
  id: 1,
  name: 'Bali Trip',
  currency: 'EUR',
  created_by: 11,
  created_at: '',
  archived_at: null,
  members: [
    { id: 1, user: 11, name: 'Yasmin', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 2, user: 22, name: 'Mila', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 3, user: null, name: 'Fem', display_name: 'Fem', is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null },
  ],
}

const transfers: Transfer[] = [
  { from_member: 2, to_member: 1, currency: 'EUR', amount: '42.10' },
  { from_member: 1, to_member: 2, currency: 'IDR', amount: '90000.00' },
]

describe('SuggestedCard', () => {
  it('renders one row per transfer with payer → receiver naming', () => {
    render(
      <SuggestedCard group={group} transfers={transfers} viewerMemberId={1} onPick={() => {}} />,
    )
    expect(screen.getByText('Mila → you')).toBeInTheDocument()
    expect(screen.getByText('you → Mila')).toBeInTheDocument()
    expect(screen.getByText('2 payments clear all')).toBeInTheDocument()
  })

  it('names other members when the transfer does not involve the viewer', () => {
    const other: Transfer[] = [{ from_member: 2, to_member: 3, currency: 'EUR', amount: '10.00' }]
    render(
      <SuggestedCard group={group} transfers={other} viewerMemberId={1} onPick={() => {}} />,
    )
    expect(screen.getByText('Mila → Fem')).toBeInTheDocument()
  })

  it('colors viewer rows by direction and leaves other rows neutral', () => {
    render(
      <SuggestedCard group={group} transfers={transfers} viewerMemberId={1} onPick={() => {}} />,
    )
    // money coming to the viewer → green
    const incoming = screen.getByText(/42[.,]10/).closest('span')!
    expect(incoming.className).toContain('text-data')
    // money leaving the viewer → red
    const outgoing = screen.getByText(/90[.,]?000/).closest('span')!
    expect(outgoing.className).toContain('text-destructive')
    // a transfer that ignores the viewer → neutral
    const other: Transfer[] = [{ from_member: 2, to_member: 3, currency: 'EUR', amount: '10.00' }]
    const { unmount } = render(
      <SuggestedCard group={group} transfers={other} viewerMemberId={1} onPick={() => {}} />,
    )
    const neutral = screen.getByText(/10[.,]00/).closest('span')!
    expect(neutral.className).toContain('text-dim')
    unmount()
  })

  it('shows the all-settled state when there are no suggestions', () => {
    render(<SuggestedCard group={group} transfers={[]} viewerMemberId={1} onPick={() => {}} />)
    expect(screen.getByText('all settled')).toBeInTheDocument()
    expect(screen.queryByText(/payments clear all/)).not.toBeInTheDocument()
  })

  it('picks a suggestion when its row is clicked', async () => {
    const onPick = vi.fn()
    const user = userEvent.setup()
    render(
      <SuggestedCard group={group} transfers={transfers} viewerMemberId={1} onPick={onPick} />,
    )
    await user.click(screen.getByText('Mila → you'))
    expect(onPick).toHaveBeenCalledWith(transfers[0])
  })

  it('uses the dashed avatar for a ghost payer', () => {
    const ghostPays: Transfer[] = [{ from_member: 3, to_member: 1, currency: 'EUR', amount: '5.00' }]
    render(
      <SuggestedCard group={group} transfers={ghostPays} viewerMemberId={1} onPick={() => {}} />,
    )
    const row = screen.getByText('Fem → you').closest('button')!
    expect(row.querySelector('.border-dashed')).not.toBeNull()
  })
})
