import { BalanceCard } from '@/components/groups/balance-card';
import { GroupExpensesTable } from '@/components/groups/expenses-table';
import { MembersCard } from '@/components/groups/members-card';
import { SuggestedCard } from '@/components/groups/suggested-card';
import { type CurrencyBalance } from '@/services/groups';
import {
  type GhostSnapshot,
  snapshotBalances,
} from '@/services/groups';

// the ghost's read-only window into one group: the same cards as the
// group detail page, fed from the public snapshot response, with no
// actions at all (no invite, no settle up, no leave, rows not clickable).
// viewer is the ghost's GroupMember id, so every "you" marker works
// exactly as for a logged-in member
export function GhostGroupView({ snapshot }: { snapshot: GhostSnapshot }) {
  const { group, expenses, transfers, viewer } = snapshot;
  const balancesByMember: Record<number, CurrencyBalance[]> = snapshotBalances(snapshot.balances);
  const viewerBalances = balancesByMember[viewer] ?? [];

  // currencies any member paid, owed or settled in, plus per-expense
  // currencies; only worth calling out when there is more than the default
  const currenciesInUse = new Set([
    ...Object.values(snapshot.balances).flatMap(byCurrency => Object.keys(byCurrency)),
    ...expenses.map(expense => expense.currency),
  ]);

  return (
    <div>
      <div className="mb-6">
        <h3 className="font-display text-2xl">{group.name}</h3>
        <div className="mt-[3px] font-mono text-[12px] text-faint">
          {group.members.length} members · default {group.currency}
          {currenciesInUse.size > 1 && ` · ${currenciesInUse.size} currencies in use`}
          {' · '}read-only
        </div>
      </div>

      <div className="grid grid-cols-[1fr_268px] items-start gap-5">
        <div className="flex flex-col gap-5">
          <BalanceCard balances={viewerBalances} />
          <GroupExpensesTable
            expenses={expenses}
            members={group.members}
            viewerMemberId={viewer}
          />
        </div>

        <div className="flex flex-col gap-5">
          <SuggestedCard
            group={group}
            transfers={transfers}
            viewerMemberId={viewer}
          />
          <MembersCard
            group={group}
            balancesByMember={balancesByMember}
            viewerMemberId={viewer}
          />
        </div>
      </div>
    </div>
  );
}
