import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { GroupExpenseForm } from '@/components/groups/group-expense-form'
import { formatMoney } from '@/lib/money'
import {
  type ExpenseGroup, type GroupExpense,
} from '@/services/groups'

const mockCreate = vi.hoisted(() => vi.fn())
const mockUpdate = vi.hoisted(() => vi.fn())
const mockUpload = vi.hoisted(() => vi.fn())
const mockRead = vi.hoisted(() => vi.fn())
const mockGetReceipt = vi.hoisted(() => vi.fn())
const mockDeleteReceipt = vi.hoisted(() => vi.fn())
const mockNavigate = vi.hoisted(() => vi.fn())

vi.mock('@/services/groups', async importOriginal => ({
  ...(await importOriginal<typeof import('@/services/groups')>()),
  createGroupExpense: mockCreate,
  updateGroupExpense: mockUpdate,
  uploadReceipt: mockUpload,
  readReceipt: mockRead,
  getReceiptUrl: mockGetReceipt,
  deleteReceipt: mockDeleteReceipt,
}))

vi.mock('@tanstack/react-router', async importOriginal => ({
  ...(await importOriginal<typeof import('@tanstack/react-router')>()),
  useNavigate: () => mockNavigate,
}))

vi.mock('@/context/globaldata', () => ({
  useGlobalDataContext: () => ({ enabledCurrencies: ['EUR', 'IDR'] }),
}))

vi.mock('@/context/expense-static', () => ({
  useExpenseStatic: () => ({
    categories: [{ id: 1, name: 'Food', icon: '', hue: 120 }],
  }),
}))

vi.mock('@/lib/current-user', () => ({
  getCurrentUserId: () => 11,
}))

const group: ExpenseGroup = {
  id: 7,
  name: 'Bali Trip',
  currency: 'EUR',
  created_by: 11,
  created_at: '',
  archived_at: null,
  members: [
    { id: 1, user: 11, name: 'Yasmin', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 2, user: 22, name: 'Mila', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 3, user: 33, name: 'Tomás', display_name: '', is_ghost: false, status: 'ACTIVE', joined_at: '', left_at: null },
    { id: 4, user: null, name: 'Fem', display_name: 'Fem', is_ghost: true, status: 'ACTIVE', joined_at: '', left_at: null },
  ],
}

function makeExpense(overrides: Partial<GroupExpense> = {}): GroupExpense {
  return {
    id: 5,
    group: 7,
    amount: '12.00',
    currency: 'EUR',
    date: '2026-11-20',
    description: 'Dinner at Warung',
    category: null,
    payer: 1,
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

function renderForm(props: Partial<Parameters<typeof GroupExpenseForm>[0]> = {}) {
  render(<GroupExpenseForm group={group} {...props} />)
}

beforeEach(() => {
  mockCreate.mockReset().mockResolvedValue({ id: 42 })
  mockUpdate.mockReset().mockResolvedValue(makeExpense())
  mockUpload.mockReset().mockResolvedValue(true)
  mockRead.mockReset()
  mockGetReceipt.mockReset().mockRejectedValue(new Error('no receipt'))
  mockDeleteReceipt.mockReset().mockResolvedValue(true)
  mockNavigate.mockReset()
})

async function fillRequiredFields(user: ReturnType<typeof userEvent.setup>, amount = '52,00') {
  await user.type(screen.getByLabelText('Amount'), amount)
  await user.type(screen.getByLabelText('Description'), 'Dinner at Warung')
}

describe('GroupExpenseForm — create, equal split', () => {
  it('starts with every active member participating and the viewer as payer', () => {
    renderForm()
    expect(screen.getByText('4 of 4')).toBeInTheDocument()
    for (const name of ['Yasmin', 'Mila', 'Tomás', 'Fem']) {
      const checkbox = screen.getByRole('checkbox', { name: new RegExp(name) })
      expect(checkbox).toBeChecked()
    }
    expect(screen.getByText(/÷ 4 =/)).toBeInTheDocument()
  })

  it('recomputes the preview when a participant is dropped', async () => {
    const user = userEvent.setup()
    renderForm()
    await user.type(screen.getByLabelText('Amount'), '90')
    await user.click(screen.getByRole('checkbox', { name: /Fem/ }))
    expect(screen.getByText('3 of 4')).toBeInTheDocument()
    expect(screen.getByText(/÷ 3 =/)).toBeInTheDocument()
    // 90.00 / 3 = 30.00 each, leftover rule gives the first member +0.01
    // when it does not divide evenly — here it divides, so no tag
    expect(screen.queryByText('+€0.01')).not.toBeInTheDocument()
  })

  it('sends an equal split payload with sorted participants and a dot amount', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user)
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    const [groupId, payload] = mockCreate.mock.calls[0]
    expect(groupId).toBe(7)
    // the comma amount is normalized to the backend's dot string
    expect(payload.amount).toBe('52.00')
    expect(payload.payer).toBe(1)
    expect(payload.split).toEqual({ mode: 'EQUAL', participants: [1, 2, 3, 4] })
    expect(mockNavigate).toHaveBeenCalledWith(
      expect.objectContaining({ to: '/groups/$groupId', params: { groupId: '7' } }),
    )
  })

  it('shows the leftover cent on the members the backend gives it to', async () => {
    const user = userEvent.setup()
    renderForm()
    await user.type(screen.getByLabelText('Amount'), '52,00')
    // 52.00 / 4 = 13.00 exactly; drop one member for a 52/3 remainder
    await user.click(screen.getByRole('checkbox', { name: /Fem/ }))
    const expected = formatMoney(0.01, 'EUR')
    expect(screen.getAllByText(`+${expected}`).length).toBeGreaterThan(0)
  })
})

describe('GroupExpenseForm — by shares (EXACT)', () => {
  async function switchToShares(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'By shares' }))
  }

  it('blocks the save while the percentages do not sum to 100', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, '320,00')
    await switchToShares(user)
    await user.type(screen.getByLabelText('Share for Yasmin'), '40')
    await user.type(screen.getByLabelText('Share for Mila'), '30')
    await user.type(screen.getByLabelText('Share for Tomás'), '20')
    expect(screen.getByText('Σ 90%')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    expect(await screen.findAllByText(/percentages must add up to 100%/i)).toBeTruthy()
    expect(mockCreate).not.toHaveBeenCalled()
  })

  it('sends exact cent shares that sum to the amount', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, '320,00')
    await switchToShares(user)
    await user.type(screen.getByLabelText('Share for Yasmin'), '40')
    await user.type(screen.getByLabelText('Share for Mila'), '30')
    await user.type(screen.getByLabelText('Share for Tomás'), '20')
    await user.type(screen.getByLabelText('Share for Fem'), '10')
    expect(screen.getByText('Σ 100%')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate.mock.calls[0][1].split).toEqual({
      mode: 'EXACT',
      shares: [
        { member: 1, amount: '128.00' },
        { member: 2, amount: '96.00' },
        { member: 3, amount: '64.00' },
        { member: 4, amount: '32.00' },
      ],
    })
  })

  it('seeds an exact edit as weights that reproduce the stored shares', async () => {
    const user = userEvent.setup()
    const expense = makeExpense({
      amount: '12.00',
      split_mode: 'EXACT',
      shares: [
        { member: 1, share: '8.00' },
        { member: 2, share: '4.00' },
      ],
    })
    renderForm({ expense })
    // stored share amounts become weights; Σ weights 12
    expect(screen.getByLabelText('Share for Yasmin')).toHaveValue('8.00')
    expect(screen.getByLabelText('Share for Mila')).toHaveValue('4.00')
    expect(screen.getByText('Σ weights 12')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][2].split).toEqual({
      mode: 'EXACT',
      shares: [
        { member: 1, amount: '8.00' },
        { member: 2, amount: '4.00' },
      ],
    })
  })
})

describe('GroupExpenseForm — itemized', () => {
  async function switchToItemized(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'Itemized' }))
    await user.click(screen.getByRole('button', { name: /add item/i }))
  }

  it('derives the amount from the items and disables the input', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, 'ignored')
    await switchToItemized(user)
    const amount = screen.getByLabelText('Amount')
    expect(amount).toBeDisabled()
    await user.type(screen.getByLabelText('Item 1 name'), 'Room deposit')
    await user.type(screen.getByLabelText('Item 1 amount'), '180,00')
    expect(amount).toHaveValue('180.00')
    expect(screen.getByText(/auto — sum of items/i)).toBeInTheDocument()
  })

  it('sends items with per-item participants and the required tax and service', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, 'ignored')
    await switchToItemized(user)
    await user.type(screen.getByLabelText('Item 1 name'), 'Room deposit')
    await user.type(screen.getByLabelText('Item 1 amount'), '180,00')
    // Mila did not join this item
    await user.click(screen.getByRole('button', { name: 'Mila on item 1' }))
    await user.type(screen.getByLabelText('Tax'), '3,75')
    await user.type(screen.getByLabelText('Service'), '1,50')
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    const payload = mockCreate.mock.calls[0][1]
    // amount is the derived total: 180.00 + 3.75 + 1.50
    expect(payload.amount).toBe('185.25')
    expect(payload.split).toEqual({
      mode: 'ITEMIZED',
      items: [
        {
          name: 'Room deposit',
          amount: '180.00',
          participants: [{ member: 1 }, { member: 3 }, { member: 4 }],
        },
      ],
      tax: '3.75',
      service: '1.50',
    })
  })

  it('sends 0.00 when tax and service are left empty', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, 'ignored')
    await switchToItemized(user)
    await user.type(screen.getByLabelText('Item 1 name'), 'Room deposit')
    await user.type(screen.getByLabelText('Item 1 amount'), '180,00')
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    const split = mockCreate.mock.calls[0][1].split
    expect(split).toMatchObject({ tax: '0.00', service: '0.00' })
  })

  it('seeds tax and service from the stored expense on edit', async () => {
    const user = userEvent.setup()
    const expense = makeExpense({
      amount: '185.25',
      split_mode: 'ITEMIZED',
      tax: '3.75',
      service: '1.50',
      items: [{
        name: 'Room deposit',
        amount: '180.00',
        participants: [1, 2, 3, 4],
      }],
    })
    renderForm({ expense })
    expect(screen.getByLabelText('Tax')).toHaveValue('3.75')
    expect(screen.getByLabelText('Service')).toHaveValue('1.50')
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    const split = mockUpdate.mock.calls[0][2].split
    expect(split).toMatchObject({ tax: '3.75', service: '1.50' })
  })

  it('shows stored 0.00 tax and service as empty fields', () => {
    const expense = makeExpense({
      amount: '180.00',
      split_mode: 'ITEMIZED',
      tax: '0.00',
      service: '0.00',
      items: [{
        name: 'Room deposit',
        amount: '180.00',
        participants: [1, 2, 3, 4],
      }],
    })
    renderForm({ expense })
    expect(screen.getByLabelText('Tax')).toHaveValue('')
    expect(screen.getByLabelText('Service')).toHaveValue('')
  })

  it('blocks the save when an item misses name, amount or participants', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillRequiredFields(user, 'ignored')
    await switchToItemized(user)
    // only a name: no amount yet
    await user.type(screen.getByLabelText('Item 1 name'), 'Room deposit')
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    expect(await screen.findByText(/check item 1/i)).toBeInTheDocument()
    expect(mockCreate).not.toHaveBeenCalled()
  })
})

describe('GroupExpenseForm — receipts', () => {
  it('stores a picked receipt right after the create save', async () => {
    const user = userEvent.setup()
    const file = new File(['receipt'], 'receipt-villa.jpg', { type: 'image/jpeg' })
    renderForm()
    await fillRequiredFields(user, '252,50')
    await user.click(screen.getByRole('button', { name: 'Itemized' }))
    await user.click(screen.getByRole('button', { name: /add item/i }))
    await user.type(screen.getByLabelText('Item 1 name'), 'Room deposit')
    await user.type(screen.getByLabelText('Item 1 amount'), '252,50')
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    await user.upload(input, file)
    expect(screen.getByText('receipt-villa.jpg')).toBeInTheDocument()
    expect(screen.getByText(/after saving/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockUpload).toHaveBeenCalledTimes(1))
    expect(mockUpload).toHaveBeenCalledWith(7, 42, file)
  })

  it('rejects a file the backend would refuse', async () => {
    mockGetReceipt.mockResolvedValue('blob:receipt')
    const user = userEvent.setup()
    const file = new File(['receipt'], 'receipt.pdf', { type: 'application/pdf' })
    renderForm({ expense: makeExpense({ split_mode: 'ITEMIZED' }) })
    const input = await waitFor(() => {
      const el = document.querySelector('input[type="file"]') as HTMLInputElement
      expect(el).toBeInTheDocument()
      return el
    })
    await user.upload(input, file)
    expect(mockUpload).not.toHaveBeenCalled()
  })

  it('scans the stored receipt and prefills the items', async () => {
    mockGetReceipt.mockResolvedValue('blob:receipt')
    mockRead.mockResolvedValue({
      items: [{ name: 'Room deposit', amount: '180.00' }],
      tax: null,
      service: null,
      total: '180.00',
    })
    const user = userEvent.setup()
    renderForm({ expense: makeExpense({ split_mode: 'ITEMIZED' }) })
    const scan = await waitFor(() => {
      const button = screen.getByRole('button', { name: /scan receipt/i })
      expect(button).toBeEnabled()
      return button
    })
    await user.click(scan)
    expect(await screen.findByDisplayValue('Room deposit')).toBeInTheDocument()
    expect(screen.getByLabelText('Item 1 amount')).toHaveValue('180.00')
    // scanned total matches the derived total
    expect(screen.getByText(/receipt ✓ matches/i)).toBeInTheDocument()
  })
})

describe('GroupExpenseForm — validation and departed members', () => {
  it('blocks the save without a description and shows the error', async () => {
    const user = userEvent.setup()
    renderForm()
    await user.type(screen.getByLabelText('Amount'), '52,00')
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    expect(await screen.findByText(/please enter a description/i)).toBeInTheDocument()
    expect(mockCreate).not.toHaveBeenCalled()
  })

  it('excludes members who left from the new split and says so', async () => {
    const user = userEvent.setup()
    const groupWithLeft: ExpenseGroup = {
      ...group,
      members: [...group.members, {
        id: 5, user: null, name: 'Ravi', display_name: 'Ravi', is_ghost: true,
        status: 'LEFT', joined_at: '', left_at: '2026-11-01',
      }],
    }
    const expense = makeExpense({
      amount: '30.00',
      shares: [
        { member: 1, share: '10.00' },
        { member: 2, share: '10.00' },
        { member: 5, share: '10.00' },
      ],
    })
    render(<GroupExpenseForm group={groupWithLeft} expense={expense} />)
    expect(screen.getByText(/Ravi left the group — saving re-splits among current members/i))
      .toBeInTheDocument()
    // only the current members are checked and only they are sent
    expect(screen.getByText('2 of 4')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /save expense/i }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][2].split).toEqual({
      mode: 'EQUAL',
      participants: [1, 2],
    })
  })
})
