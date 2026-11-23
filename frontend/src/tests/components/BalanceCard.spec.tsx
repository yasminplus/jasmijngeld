import { render, screen } from '@testing-library/react'

import { BalanceCard } from '@/components/groups/balance-card'
import { type CurrencyBalance } from '@/services/groups'

describe('BalanceCard', () => {
  it('renders an owed row with the positive sign and data color', () => {
    const balances: CurrencyBalance[] = [{ currency: 'EUR', amount: '42.10' }]
    render(<BalanceCard balances={balances} />)
    expect(screen.getByText('you are owed')).toBeInTheDocument()
    const row = screen.getByText('you are owed').closest('div')!
    expect(row.textContent).toMatch(/\+.*42/)
    expect(row.querySelector('.text-data')).not.toBeNull()
  })

  it('renders an owing row with the minus sign and destructive color', () => {
    const balances: CurrencyBalance[] = [{ currency: 'IDR', amount: '-90000.00' }]
    render(<BalanceCard balances={balances} />)
    expect(screen.getByText('you owe')).toBeInTheDocument()
    const row = screen.getByText('you owe').closest('div')!
    expect(row.textContent).toMatch(/−.*90/)
    expect(row.querySelector('.text-destructive')).not.toBeNull()
  })

  it('shows one row per currency, currencies never combined', () => {
    const balances: CurrencyBalance[] = [
      { currency: 'EUR', amount: '42.10' },
      { currency: 'IDR', amount: '-90000.00' },
    ]
    render(<BalanceCard balances={balances} />)
    expect(screen.getByText('EUR')).toBeInTheDocument()
    expect(screen.getByText('IDR')).toBeInTheDocument()
    expect(screen.getByText('2 currencies')).toBeInTheDocument()
  })

  it('shows the all-settled state when there are no balances', () => {
    render(<BalanceCard balances={[]} />)
    expect(screen.getByText(/all settled/i)).toBeInTheDocument()
    expect(screen.queryByText(/you (are owed|owe)/)).not.toBeInTheDocument()
  })

  it('skips zero entries instead of showing them as rows', () => {
    const balances: CurrencyBalance[] = [
      { currency: 'EUR', amount: '0.00' },
      { currency: 'USD', amount: '5.00' },
    ]
    render(<BalanceCard balances={balances} />)
    expect(screen.queryByText('EUR')).not.toBeInTheDocument()
    expect(screen.getByText('USD')).toBeInTheDocument()
  })
})
