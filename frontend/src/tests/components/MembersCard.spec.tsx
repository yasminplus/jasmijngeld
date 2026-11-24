import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { MembersCard } from '@/components/groups/members-card'
import { type CurrencyBalance, type ExpenseGroup } from '@/services/groups'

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

const balancesByMember: Record<number, CurrencyBalance[]> = {
  1: [],
  2: [{ currency: 'EUR', amount: '-18.50' }],
  3: [{ currency: 'IDR', amount: '90000.00' }],
}

describe('MembersCard', () => {
  it('renders every member with the member count', () => {
    render(
      <MembersCard
        group={group}
        balancesByMember={balancesByMember}
        viewerMemberId={1}
        onLeave={() => {}}
      />,
    )
    expect(screen.getByText('Yasmin')).toBeInTheDocument()
    expect(screen.getByText('Mila')).toBeInTheDocument()
    expect(screen.getByText('Fem')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
  })

  it('labels the viewer as you and ghosts as ghost', () => {
    render(
      <MembersCard
        group={group}
        balancesByMember={balancesByMember}
        viewerMemberId={1}
        onLeave={() => {}}
      />,
    )
    expect(screen.getByText('you')).toBeInTheDocument()
    expect(screen.getByText('ghost')).toBeInTheDocument()
  })

  it('shows settled for members without a balance', () => {
    render(
      <MembersCard
        group={group}
        balancesByMember={balancesByMember}
        viewerMemberId={1}
        onLeave={() => {}}
      />,
    )
    expect(screen.getByText('settled')).toBeInTheDocument()
  })

  it('shows an owed member in sage with a plus and an owing member in plum with a minus', () => {
    render(
      <MembersCard
        group={group}
        balancesByMember={balancesByMember}
        viewerMemberId={1}
        onLeave={() => {}}
      />,
    )
    // Fem's balance is +90.000: she is owed → sage, with a plus
    const owedLine = screen.getByText(/90[.,]?000/).closest('span')!
    expect(owedLine.className).toContain('text-data')
    expect(owedLine.textContent).toMatch(/^\+/)
    // Mila's balance is −18.50: she owes → plum, with a minus
    const owesLine = screen.getByText(/18[.,]50/).closest('span')!
    expect(owesLine.className).toContain('text-destructive')
    expect(owesLine.textContent).toMatch(/^−/)
  })

  it('calls onLeave when the leave button is clicked', async () => {
    const onLeave = vi.fn()
    const user = userEvent.setup()
    render(
      <MembersCard
        group={group}
        balancesByMember={balancesByMember}
        viewerMemberId={1}
        onLeave={onLeave}
      />,
    )
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    expect(onLeave).toHaveBeenCalledTimes(1)
  })
})
