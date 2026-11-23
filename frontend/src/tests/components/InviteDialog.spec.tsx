import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { InviteDialog } from '@/components/groups/invite-dialog'
import { type ExpenseGroup } from '@/services/groups'

const mockInviteMember = vi.hoisted(() => vi.fn().mockResolvedValue({ token: 't', expires_at: '' }))
const mockAddGhostMember = vi.hoisted(() => vi.fn().mockResolvedValue({
  id: 9, user: null, name: 'Mom', display_name: 'Mom',
  is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null,
}))

vi.mock('@/services/groups', async importOriginal => ({
  ...(await importOriginal<typeof import('@/services/groups')>()),
  inviteMember: mockInviteMember,
  addGhostMember: mockAddGhostMember,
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
    { id: 2, user: null, name: 'Fem', display_name: 'Fem', is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null },
  ],
}

function renderDialog(onChanged = vi.fn()) {
  render(
    <InviteDialog group={group} open onOpenChange={() => {}} onChanged={onChanged} />,
  )
  return onChanged
}

describe('InviteDialog', () => {
  beforeEach(() => {
    mockInviteMember.mockClear()
    mockAddGhostMember.mockClear()
  })

  it('shows the group name and member count', () => {
    renderDialog()
    expect(screen.getByText(/invite to bali trip/i)).toBeInTheDocument()
    expect(screen.getByText('2 members')).toBeInTheDocument()
  })

  it('rejects an invalid email without calling the API', async () => {
    const user = userEvent.setup()
    renderDialog()
    await user.type(screen.getByPlaceholderText('name@example.com'), 'not-an-email')
    await user.click(screen.getByRole('button', { name: /send invite/i }))
    expect(await screen.findByText(/please enter a valid email address/i)).toBeInTheDocument()
    expect(mockInviteMember).not.toHaveBeenCalled()
  })

  it('sends an email invite and notifies the parent', async () => {
    const onChanged = renderDialog()
    const user = userEvent.setup()
    await user.type(screen.getByPlaceholderText('name@example.com'), 'jules@gmail.com')
    await user.click(screen.getByRole('button', { name: /send invite/i }))
    await waitFor(() => expect(mockInviteMember).toHaveBeenCalledWith(1, 'jules@gmail.com'))
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('rejects an empty ghost name without calling the API', async () => {
    const user = userEvent.setup()
    renderDialog()
    await user.click(screen.getByRole('button', { name: /add ghost/i }))
    expect(await screen.findByText(/please enter a display name/i)).toBeInTheDocument()
    expect(mockAddGhostMember).not.toHaveBeenCalled()
  })

  it('adds a ghost member and notifies the parent', async () => {
    const onChanged = renderDialog()
    const user = userEvent.setup()
    await user.type(
      screen.getByPlaceholderText('Display name only — no email needed'),
      'Mom',
    )
    await user.click(screen.getByRole('button', { name: /add ghost/i }))
    await waitFor(() => expect(mockAddGhostMember).toHaveBeenCalledWith(1, 'Mom'))
    expect(onChanged).toHaveBeenCalledTimes(1)
  })
})
