import { AxiosError } from 'axios'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { LeaveGroupDialog } from '@/components/groups/leave-group-dialog'
import { type ExpenseGroup } from '@/services/groups'

const mockLeaveGroup = vi.hoisted(() => vi.fn())

vi.mock('@/services/groups', async importOriginal => ({
  ...(await importOriginal<typeof import('@/services/groups')>()),
  leaveGroup: mockLeaveGroup,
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
  ],
}

function makeAxiosError(status: number, data: unknown) {
  const error = new AxiosError('request failed')
  error.response = { status, data } as AxiosError['response']
  return error
}

describe('LeaveGroupDialog', () => {
  beforeEach(() => {
    mockLeaveGroup.mockReset()
  })

  it('starts as a plain confirmation', () => {
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} />)
    expect(screen.getByText(/leave bali trip\?/i)).toBeInTheDocument()
    expect(screen.getByText(/lose access/i)).toBeInTheDocument()
    expect(screen.queryByText(/outstanding balance/i)).not.toBeInTheDocument()
  })

  it('leaves and calls onLeft on success', async () => {
    const onLeft = vi.fn()
    mockLeaveGroup.mockResolvedValue(true)
    const user = userEvent.setup()
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} onLeft={onLeft} />)
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    expect(mockLeaveGroup).toHaveBeenCalledWith(1)
    await waitFor(() => expect(onLeft).toHaveBeenCalledTimes(1))
  })

  it('switches to the blocked state with the balances from the 400 response', async () => {
    mockLeaveGroup.mockRejectedValue(makeAxiosError(400, {
      detail: 'cannot leave with an outstanding balance',
      balances: { EUR: '18.50', IDR: '-90000.00' },
    }))
    const user = userEvent.setup()
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: /leave group/i }))

    expect(await screen.findByText(/can't leave while balances are outstanding/i)).toBeInTheDocument()
    expect(screen.getAllByText('outstanding balance')).toHaveLength(2)
    expect(screen.getByText('EUR')).toBeInTheDocument()
    expect(screen.getByText('IDR')).toBeInTheDocument()
    // balances are per currency and never convert
    expect(screen.getByText(/never convert/i)).toBeInTheDocument()
  })

  it('disables the leave button while blocked', async () => {
    mockLeaveGroup.mockRejectedValue(makeAxiosError(400, {
      detail: 'cannot leave with an outstanding balance',
      balances: { EUR: '18.50' },
    }))
    const user = userEvent.setup()
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    const leaveButton = await screen.findByRole('button', { name: /^leave group$/i })
    expect(leaveButton).toBeDisabled()
    expect(mockLeaveGroup).toHaveBeenCalledTimes(1)
  })

  it('links to settle up from the blocked state when asked to', async () => {
    const onGoToSettleUp = vi.fn()
    mockLeaveGroup.mockRejectedValue(makeAxiosError(400, {
      detail: 'cannot leave with an outstanding balance',
      balances: { EUR: '18.50' },
    }))
    const user = userEvent.setup()
    render(
      <LeaveGroupDialog
        group={group}
        open
        onOpenChange={() => {}}
        onGoToSettleUp={onGoToSettleUp}
      />,
    )
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    const link = await screen.findByRole('button', { name: /go to settle up/i })
    await user.click(link)
    expect(onGoToSettleUp).toHaveBeenCalledTimes(1)
  })

  it('shows no settle-up link when the blocked state has no handler', async () => {
    mockLeaveGroup.mockRejectedValue(makeAxiosError(400, {
      detail: 'cannot leave with an outstanding balance',
      balances: { EUR: '18.50' },
    }))
    const user = userEvent.setup()
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    await screen.findByText(/can't leave while balances are outstanding/i)
    expect(screen.queryByText(/go to settle up/i)).not.toBeInTheDocument()
  })

  it('shows a generic error toast on non-400 failures and stays open', async () => {
    mockLeaveGroup.mockRejectedValue(makeAxiosError(500, { detail: 'boom' }))
    const user = userEvent.setup()
    render(<LeaveGroupDialog group={group} open onOpenChange={() => {}} />)
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    // still the confirmation view, no blocked rows
    await waitFor(() => expect(mockLeaveGroup).toHaveBeenCalledTimes(1))
    expect(screen.queryByText(/outstanding balance/i)).not.toBeInTheDocument()
    expect(screen.getByText(/lose access/i)).toBeInTheDocument()
  })

  it("resets to the confirmation when closed and reopened", async () => {
    mockLeaveGroup.mockRejectedValue(makeAxiosError(400, {
      detail: 'cannot leave with an outstanding balance',
      balances: { EUR: '18.50' },
    }))
    const onOpenChange = vi.fn()
    const user = userEvent.setup()
    const { rerender } = render(
      <LeaveGroupDialog group={group} open onOpenChange={onOpenChange} />,
    )
    await user.click(screen.getByRole('button', { name: /leave group/i }))
    await screen.findByText(/can't leave while balances are outstanding/i)

    // close: onOpenChange(false) is the dialog's signal, reopening starts fresh
    rerender(<LeaveGroupDialog group={group} open={false} onOpenChange={onOpenChange} />)
    rerender(<LeaveGroupDialog group={group} open onOpenChange={onOpenChange} />)
    expect(screen.queryByText(/outstanding balance/i)).not.toBeInTheDocument()
    expect(screen.getByText(/lose access/i)).toBeInTheDocument()
  })
})
