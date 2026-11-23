import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { SettleUpDialog } from '@/components/groups/settle-up-dialog'
import { type ExpenseGroup, type Transfer } from '@/services/groups'

const mockCreateSettlement = vi.hoisted(() => vi.fn().mockResolvedValue({ id: 1 }))

vi.mock('@/services/groups', async importOriginal => ({
  ...(await importOriginal<typeof import('@/services/groups')>()),
  createSettlement: mockCreateSettlement,
}))

vi.mock('@/context/globaldata', () => ({
  useGlobalDataContext: () => ({ enabledCurrencies: ['EUR', 'IDR'] }),
}))

const group: ExpenseGroup = {
  id: 1,
  name: 'Bali Trip',
  currency: 'EUR',
  created_by: 11,
  created_at: '',
  archived_at: null,
  members: [
    { id: 1, user: 11, name: 'Yasmin', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 2, user: 22, name: 'Tomás', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 3, user: null, name: 'Fem', display_name: 'Fem', is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null },
  ],
}

const transfer: Transfer = { from_member: 2, to_member: 1, currency: 'EUR', amount: '18.50' }

function renderDialog(overrides: Partial<Parameters<typeof SettleUpDialog>[0]> = {}) {
  const onRecorded = vi.fn()
  const onOpenChange = vi.fn()
  render(
    <SettleUpDialog
      group={group}
      transfer={transfer}
      viewerMemberId={1}
      open
      onOpenChange={onOpenChange}
      onRecorded={onRecorded}
      {...overrides}
    />,
  )
  return { onRecorded, onOpenChange }
}

describe('SettleUpDialog', () => {
  beforeEach(() => {
    mockCreateSettlement.mockClear()
  })

  it('shows who pays whom, with the viewer marked as receiver', () => {
    renderDialog()
    expect(screen.getByText('Settle up')).toBeInTheDocument()
    expect(screen.getByText('Tomás')).toBeInTheDocument()
    expect(screen.getByText('pays')).toBeInTheDocument()
    expect(screen.getByText(/receives/)).toBeInTheDocument()
    expect(screen.getByText('receives · you')).toBeInTheDocument()
    expect(screen.getByText(/owes you/)).toBeInTheDocument()
    expect(screen.getByText(/records a payment, not an expense/i)).toBeInTheDocument()
  })

  it('prefills the amount with the suggestion', () => {
    renderDialog()
    expect(screen.getByLabelText(/amount/i)).toHaveValue('18.50')
  })

  it('marks the viewer as payer without the "owes you" label', () => {
    const viewerPays: Transfer = { from_member: 1, to_member: 2, currency: 'IDR', amount: '90000.00' }
    renderDialog({ transfer: viewerPays })
    expect(screen.queryByText(/owes you/)).not.toBeInTheDocument()
    expect(screen.getByText(/90[.,]?000/)).toBeInTheDocument()
  })

  it('rejects an empty amount without calling the API', async () => {
    const user = userEvent.setup()
    renderDialog()
    const amount = screen.getByLabelText(/amount/i)
    await user.clear(amount)
    await user.click(screen.getByRole('button', { name: /record payment/i }))
    expect(await screen.findByText(/please enter an amount/i)).toBeInTheDocument()
    expect(mockCreateSettlement).not.toHaveBeenCalled()
  })

  it('records the settlement and notifies the parent', async () => {
    const { onRecorded, onOpenChange } = renderDialog()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /record payment/i }))
    await waitFor(() => expect(mockCreateSettlement).toHaveBeenCalledTimes(1))
    const [groupId, payload] = mockCreateSettlement.mock.calls[0]
    expect(groupId).toBe(1)
    expect(payload.from_member).toBe(2)
    expect(payload.to_member).toBe(1)
    // comma decimals are normalized to the dot string the backend expects
    expect(payload.amount).toBe('18.50')
    expect(payload.currency).toBe('EUR')
    expect(payload.date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(onRecorded).toHaveBeenCalledTimes(1)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('normalizes a comma amount before sending', async () => {
    const user = userEvent.setup()
    renderDialog()
    const amount = screen.getByLabelText(/amount/i)
    await user.clear(amount)
    await user.type(amount, '19,90')
    await user.click(screen.getByRole('button', { name: /record payment/i }))
    await waitFor(() => expect(mockCreateSettlement).toHaveBeenCalledTimes(1))
    expect(mockCreateSettlement.mock.calls[0][1].amount).toBe('19.90')
  })

  it('shows the all-settled state without a form when no transfer is picked', () => {
    renderDialog({ transfer: null })
    expect(screen.getByText(/everyone is settled up/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /record payment/i })).not.toBeInTheDocument()
    // only the footer Close button, no Cancel
    expect(screen.queryByRole('button', { name: /cancel/i })).not.toBeInTheDocument()
  })

  it('stays open with an error toast when the API fails', async () => {
    mockCreateSettlement.mockRejectedValue(new Error('boom'))
    const user = userEvent.setup()
    renderDialog()
    await user.click(screen.getByRole('button', { name: /record payment/i }))
    await waitFor(() => expect(mockCreateSettlement).toHaveBeenCalledTimes(1))
    // the dialog content is still there
    expect(screen.getByText(/records a payment, not an expense/i)).toBeInTheDocument()
  })
})
