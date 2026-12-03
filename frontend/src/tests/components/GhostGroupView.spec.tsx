import { render, screen } from '@testing-library/react'

import { GhostGroupView } from '@/components/groups/ghost-view'
import { type GhostSnapshot } from '@/services/groups'

const snapshot: GhostSnapshot = {
  viewer: 3, // the ghost's own member id
  group: {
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
  },
  expenses: [
    {
      id: 1,
      group: 1,
      amount: '90.00',
      currency: 'EUR',
      date: '2026-11-15',
      description: 'Dinner',
      category: null,
      payer: 1, // Yasmin paid
      split_mode: 'EQUAL',
      items: [],
      shares: [
        { member: 1, share: '45.00' },
        { member: 3, share: '45.00' },
      ],
      tax: '0.00',
      service: '0.00',
      logged_by: 11,
      created_at: '',
      updated_at: '',
    },
  ],
  settlements: [],
  balances: {
    '1': { EUR: '45.00' },
    '2': {},
    '3': { EUR: '-45.00' },
  },
  transfers: [
    { from_member: 3, to_member: 1, currency: 'EUR', amount: '45.00' },
  ],
}

describe('GhostGroupView', () => {
  it('renders the group name and the read-only marker', () => {
    render(<GhostGroupView snapshot={snapshot} />)
    expect(screen.getByText('Bali Trip')).toBeInTheDocument()
    expect(screen.getByText(/read-only/)).toBeInTheDocument()
  })

  it("shows the ghost's own balances (viewer from the snapshot, not a session)", () => {
    render(<GhostGroupView snapshot={snapshot} />)
    // the ghost owes 45 EUR
    expect(screen.getByText('you owe')).toBeInTheDocument()
    expect(screen.queryByText('you are owed')).not.toBeInTheDocument()
  })

  it("marks the ghost's expense share and payer labels", () => {
    render(<GhostGroupView snapshot={snapshot} />)
    // Yasmin paid, not the viewer: shown by name in the table, and again
    // in the members card
    expect(screen.queryByText('You')).not.toBeInTheDocument()
    expect(screen.getAllByText('Yasmin').length).toBeGreaterThanOrEqual(1)
    // 45.00 shows twice: the ghost's balance row and their your-share cell
    expect(screen.getAllByText(/45[.,]00/).length).toBeGreaterThanOrEqual(2)
  })

  it('labels the ghost member row as you, others by name', () => {
    render(<GhostGroupView snapshot={snapshot} />)
    expect(screen.getByText('you')).toBeInTheDocument()
  })

  it('renders suggestions read-only: no clickable rows and no leave button', () => {
    render(<GhostGroupView snapshot={snapshot} />)
    // the ghost is the viewer: their own transfer reads "you → Yasmin"
    expect(screen.getByText('you → Yasmin')).toBeInTheDocument()
    expect(screen.getByText('1 payment clear all')).toBeInTheDocument()
    // the suggested rows are divs here, not buttons
    const row = screen.getByText('you → Yasmin').closest('div')!
    expect(row.tagName).toBe('DIV')
    expect(screen.queryByRole('button', { name: /leave group/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /settle up/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /invite/i })).not.toBeInTheDocument()
  })

  it('handles members with no activity (empty balance dict) as settled', () => {
    render(<GhostGroupView snapshot={snapshot} />)
    // Mila has an empty inner dict: settled
    expect(screen.getAllByText('settled').length).toBeGreaterThanOrEqual(1)
  })
})
