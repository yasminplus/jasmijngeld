import { Link } from '@tanstack/react-router';

import { AvatarStack } from '@/components/groups/avatar';
import { formatSignedMoney } from '@/lib/money';
import { type CurrencyBalance, type ExpenseGroup } from '@/services/groups';

interface GroupCardProps {
  group: ExpenseGroup;
  /** the signed balance rows for the viewing user, one per currency */
  viewerBalances?: CurrencyBalance[];
}

// one card in the groups overview grid
export function GroupCard({ group, viewerBalances }: GroupCardProps) {
  const balances = viewerBalances ?? [];
  const owed = balances.filter(balance => Number(balance.amount) > 0);
  const owing = balances.filter(balance => Number(balance.amount) < 0);
  const settled = balances.length === 0;

  return (
    <Link
      to="/groups/$groupId"
      params={{ groupId: String(group.id) }}
      className="block rounded-lg focus-visible:outline-2"
    >
      <div className="flex h-full flex-col gap-1 rounded-lg border border-border bg-card p-4 transition-colors hover:border-line-2 hover:bg-card-2">
        <div className="font-display text-xl leading-snug">{group.name}</div>
        <div className="font-mono text-[10.5px] text-faint">
          {group.members.length} members · {group.currency}
          {group.archived_at && ' · archived'}
        </div>

        {/* per-currency balance lines; currencies are never combined */}
        <div className="mt-2.5 flex flex-col gap-0.5 border-t border-border pt-2.5 font-mono text-[12.5px]">
          {settled ? (
            <span className="text-faint">
              0.00 <span className="font-sans text-[10.5px]">all settled</span>
            </span>
          ) : (
            <>
              {owed.map(balance => (
                <span key={balance.currency} className="text-data">
                  <span className="font-sans text-[10.5px] text-faint">You are owed</span>&nbsp;
                  {formatSignedMoney(balance.amount, balance.currency)}{' '}
                </span>
              ))}
              {owing.map(balance => (
                <span key={balance.currency} className="text-destructive">
                  <span className="font-sans text-[10.5px] text-faint">You owe</span>&nbsp;
                  {formatSignedMoney(balance.amount, balance.currency)}{' '}
                </span>
              ))}
            </>
          )}
        </div>

        <div className="mt-3 flex items-center justify-between">
          <AvatarStack
            names={group.members.map(member => member.name)}
            ghosts={group.members.map(member => member.is_ghost)}
          />
          {/* currencies with a non-zero balance; the transfer count
              would cost one settle-up call per group */}
          <span className="rounded border border-line-2 px-1 py-0.5 font-mono text-[10px] whitespace-nowrap text-faint">
            {settled ? 'settled' : `${balances.length} balance${balances.length > 1 ? 's' : ''}`}
          </span>
        </div>
      </div>
    </Link>
  );
}

// the dashed "create a group" cell that closes the grid
export function NewGroupCard({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex min-h-[150px] cursor-pointer flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-line-2 bg-transparent p-4 text-dim transition-colors hover:bg-well hover:text-foreground"
    >
      <span className="font-display text-2xl text-gold-accent">+</span>
      <span className="text-[13px] font-medium">Create a group</span>
      <span className="font-mono text-[10.5px] text-faint">name + default currency</span>
    </button>
  );
}
