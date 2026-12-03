import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'

import { GroupExpensesTable } from '@/components/groups/expenses-table'
import { type GroupExpense, type GroupMember } from '@/services/groups'

// the table renders router links for the member actions; tests run
// outside a router, so render links as plain anchors
vi.mock('@tanstack/react-router', () => ({
  Link: (props: { children?: ReactNode } & Record<string, unknown>) => {
    const { children, ...rest } = props
    return <a {...rest}>{children}</a>
  },
}))

const mockCategories = [
  { name: 'Food', hue: 120 },
  { name: 'Transport', hue: 200 },
]

vi.mock('@/context/expense-static', () => ({
  useExpenseStatic: () => ({ categories: mockCategories }),
}))

const members: GroupMember[] = [
  { id: 1, user: 11, name: 'Yasmin', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
  { id: 2, user: 22, name: 'Mila', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
  { id: 3, user: null, name: 'Fem', display_name: 'Fem', is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null },
]

function makeExpense(overrides: Partial<GroupExpense>): GroupExpense {
  return {
    id: 1,
    group: 1,
    amount: '320.00',
    currency: 'EUR',
    date: '2026-11-18',
    description: 'Villa deposit',
    category: null,
    payer: 2,
    split_mode: 'EQUAL',
    items: [],
    shares: [],
    tax: '0.00',
    service: '0.00',
    logged_by: 11,
    created_at: '',
    updated_at: '',
    ...overrides,
  }
}

describe('GroupExpensesTable', () => {
  it('renders the header columns', () => {
    render(<GroupExpensesTable expenses={[]} members={members} viewerMemberId={1} />)
    expect(screen.getByText('Date')).toBeInTheDocument()
    expect(screen.getByText('Description')).toBeInTheDocument()
    expect(screen.getByText('Payer')).toBeInTheDocument()
    expect(screen.getByText('Your share')).toBeInTheDocument()
    expect(screen.getByText('Total')).toBeInTheDocument()
  })

  it('renders an empty state when the group has no expenses', () => {
    render(<GroupExpensesTable expenses={[]} members={members} viewerMemberId={1} />)
    expect(screen.getByText('No expenses yet')).toBeInTheDocument()
  })

  it("shows the viewer's payer as You and their share from the shares rows", () => {
    const expenses = [
      makeExpense({
        payer: 1,
        shares: [
          { member: 1, share: '80.00' },
          { member: 2, share: '240.00' },
        ],
      }),
    ]
    render(<GroupExpensesTable expenses={expenses} members={members} viewerMemberId={1} />)
    expect(screen.getByText('You')).toBeInTheDocument()
    expect(screen.getByText('Villa deposit')).toBeInTheDocument()
    expect(screen.getByText('18 Nov')).toBeInTheDocument()
    // the total and the viewer's share are both rendered
    expect(screen.getAllByText(/320/).length).toBeGreaterThan(0)
    expect(screen.getByText(/80/)).toBeInTheDocument()
  })

  it('shows another member by name and a dash when the viewer has no share', () => {
    const expenses = [
      makeExpense({
        payer: 2,
        shares: [{ member: 2, share: '320.00' }],
      }),
    ]
    render(<GroupExpensesTable expenses={expenses} members={members} viewerMemberId={1} />)
    expect(screen.getByText('Mila')).toBeInTheDocument()
    expect(screen.queryByText('You')).not.toBeInTheDocument()
    expect(screen.getByText('—')).toBeInTheDocument()
  })

  it('shows a dash when the viewer is not a member at all', () => {
    const expenses = [makeExpense({ shares: [{ member: 1, share: '80.00' }] })]
    render(<GroupExpensesTable expenses={expenses} members={members} viewerMemberId={undefined} />)
    expect(screen.getByText('—')).toBeInTheDocument()
  })

  it('shows the member count in the card head', () => {
    const expenses = [makeExpense({}), makeExpense({ id: 2, description: 'Taxi' })]
    render(<GroupExpensesTable expenses={expenses} members={members} viewerMemberId={1} />)
    expect(screen.getByText('2')).toBeInTheDocument()
  })

  it('shows the add-expense link and per-row edit links only when editable', () => {
    const expenses = [makeExpense({}), makeExpense({ id: 2, description: 'Taxi' })]
    render(
      <GroupExpensesTable
        expenses={expenses}
        members={members}
        viewerMemberId={1}
        editable
        groupId={7}
      />,
    )
    expect(screen.getByText('+ Add expense')).toBeInTheDocument()
    expect(screen.getByLabelText('Edit Villa deposit')).toBeInTheDocument()
    expect(screen.getByLabelText('Edit Taxi')).toBeInTheDocument()
  })

  it('stays read-only without the editable flag (ghost view)', () => {
    const expenses = [makeExpense({})]
    render(<GroupExpensesTable expenses={expenses} members={members} viewerMemberId={1} />)
    expect(screen.queryByText('+ Add expense')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Edit Villa deposit')).not.toBeInTheDocument()
  })
})
