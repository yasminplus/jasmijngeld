import { render, screen } from '@testing-library/react'

import { GroupExpensesTable } from '@/components/groups/expenses-table'
import { type GroupExpense, type GroupMember } from '@/services/groups'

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
})
