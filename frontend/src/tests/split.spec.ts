import { centsToDecimal, distributeCents, toCents } from '@/lib/split'

describe('toCents', () => {
  it('parses dot and comma decimals into integer cents', () => {
    expect(toCents('18.50')).toBe(1850)
    expect(toCents('18,50')).toBe(1850)
    expect(toCents('18.5')).toBe(1850)
    expect(toCents('0.01')).toBe(1)
    expect(toCents(' 9,00 ')).toBe(900)
  })

  it('rejects values the backend Decimal would refuse', () => {
    expect(toCents('')).toBeNull()
    expect(toCents('abc')).toBeNull()
    expect(toCents('18.505')).toBeNull()
    expect(toCents('-5')).toBeNull()
  })
})

describe('centsToDecimal', () => {
  it('renders the dot string the backend expects', () => {
    expect(centsToDecimal(1850)).toBe('18.50')
    expect(centsToDecimal(5)).toBe('0.05')
    expect(centsToDecimal(0)).toBe('0.00')
    expect(centsToDecimal(-1)).toBe('-0.01')
  })
})

describe('distributeCents', () => {
  it('gives leftover cents to the earliest entries on ties (equal split)', () => {
    // the backend sorts members by id, so index order is member order
    expect(distributeCents(100, [1, 1, 1])).toEqual([34, 33, 33])
    expect(distributeCents(1, [1, 1, 1])).toEqual([1, 0, 0])
  })

  it('splits proportionally and still lands on the exact total', () => {
    expect(distributeCents(10000, [40, 30, 30])).toEqual([4000, 3000, 3000])
    // 2/3 vs 1/3 of 1000: largest remainder breaks the tie for the first
    expect(distributeCents(1000, [2, 1])).toEqual([667, 333])
    expect(distributeCents(1000, [8, 4])).toEqual([667, 333])
  })

  it('weights of zero get nothing', () => {
    expect(distributeCents(100, [0, 1])).toEqual([0, 100])
    expect(distributeCents(100, [0, 0])).toEqual([0, 0])
  })

  it('always sums to the total', () => {
    const cases: [number, number[]][] = [
      [52000, [1, 1, 1]],
      [1001, [3, 2, 1]],
      [7, [1, 1, 1, 1, 1, 1]],
      [12345, [17, 3.5, 0.5]],
    ]
    for (const [total, weights] of cases) {
      const shares = distributeCents(total, weights)
      expect(shares.reduce((sum, share) => sum + share, 0)).toBe(total)
    }
  })
})
