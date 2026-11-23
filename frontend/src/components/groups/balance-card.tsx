import { formatSignedMoney } from '@/lib/money';
import { type CurrencyBalance } from '@/services/groups';

interface BalanceCardProps {
  /** the signed balance rows for the viewing user, one per currency */
  balances: CurrencyBalance[];
}

// "Your balance" card: one row per currency, never combined.
// positive = you are owed (text-data), negative = you owe (text-destructive)
export function BalanceCard({ balances }: BalanceCardProps) {
  // zero entries can exist (paid and owed the same amount): skip them
  const nonZero = balances.filter(balance => Number(balance.amount) !== 0);

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold tracking-[0.16em] uppercase text-dim">
          Your balance
        </span>
        {nonZero.length > 0 && (
          <span className="font-mono text-[11px] text-faint">
            {nonZero.length} {nonZero.length === 1 ? 'currency' : 'currencies'}
          </span>
        )}
      </div>

      {nonZero.length === 0 ? (
        <div className="flex items-center gap-3 px-[18px] py-3">
          <span className="font-mono text-[14.5px] text-faint">
            0.00 <span className="font-sans text-[12.5px]">all settled</span>
          </span>
        </div>
      ) : (
        nonZero.map(balance => {
          const owed = Number(balance.amount) > 0;
          return (
            <div
              key={balance.currency}
              className="flex items-center gap-3 border-b border-border px-[18px] py-3 last:border-b-0"
            >
              <span className="w-[34px] shrink-0 font-mono text-[11px] text-faint">
                {balance.currency}
              </span>
              <span className="text-[12.5px] text-dim">
                {owed ? 'you are owed' : 'you owe'}
              </span>
              <span
                className={`ml-auto font-mono text-[14.5px] ${owed ? 'text-data' : 'text-destructive'}`}
              >
                {formatSignedMoney(balance.amount, balance.currency)}
              </span>
            </div>
          );
        })
      )}
    </section>
  );
}
