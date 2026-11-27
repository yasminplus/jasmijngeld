import { useCallback, useEffect, useState } from 'react';
import { createFileRoute, Link, useNavigate } from '@tanstack/react-router';
import { toast } from 'sonner';

import { BalanceCard } from '@/components/groups/balance-card';
import { GroupExpensesTable } from '@/components/groups/expenses-table';
import { InviteDialog } from '@/components/groups/invite-dialog';
import { LeaveGroupDialog } from '@/components/groups/leave-group-dialog';
import { MembersCard } from '@/components/groups/members-card';
import { SettleUpDialog } from '@/components/groups/settle-up-dialog';
import { SuggestedCard } from '@/components/groups/suggested-card';
import { Button } from '@/components/ui/button';
import { getCurrentUserId } from '@/lib/current-user';
import {
  type CurrencyBalance,
  type ExpenseGroup,
  type GroupExpense,
  type MemberBalance,
  type Transfer,
  getGroup,
  getGroupBalances,
  getGroupExpenses,
  getSettleUp,
} from '@/services/groups';

export const Route = createFileRoute('/_dashboardLayout/groups/$groupId/')({
  component: GroupDetail,
});

function GroupDetail() {
  const { groupId } = Route.useParams();
  const navigate = useNavigate();

  const [group, setGroup] = useState<ExpenseGroup | null>(null);
  const [expenses, setExpenses] = useState<GroupExpense[]>([]);
  const [balances, setBalances] = useState<MemberBalance[]>([]);
  const [transfers, setTransfers] = useState<Transfer[]>([]);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [settleOpen, setSettleOpen] = useState(false);
  const [settleTransfer, setSettleTransfer] = useState<Transfer | null>(null);

  const fetchDetail = useCallback(() => {
    const id = Number(groupId);
    Promise.all([getGroup(id), getGroupExpenses(id), getGroupBalances(id), getSettleUp(id)])
      .then(([group, expenses, balances, transfers]) => {
        setGroup(group);
        setExpenses(expenses);
        setBalances(balances);
        setTransfers(transfers);
      })
      .catch(() => {
        setNotFound(true);
      })
      .finally(() => setLoading(false));
  }, [groupId]);

  useEffect(() => {
    fetchDetail();
  }, [fetchDetail]);

  if (loading) {
    return (
      <div className="flex flex-col gap-4">
        <div className="h-8 w-48 animate-pulse rounded-lg bg-card-2" />
        <div className="grid grid-cols-[1fr_268px] items-start gap-5">
          <div className="flex flex-col gap-5">
            <div className="h-32 animate-pulse rounded-lg bg-card-2" />
            <div className="h-64 animate-pulse rounded-lg bg-card-2" />
          </div>
          <div className="h-72 animate-pulse rounded-lg bg-card-2" />
        </div>
      </div>
    );
  }

  if (notFound || !group) {
    return (
      <div>
        <Link to="/groups" className="text-[12.5px] text-faint hover:text-dim">
          ← Groups
        </Link>
        <p className="mt-6 text-faint">Group not found.</p>
      </div>
    );
  }

  // balances rows are keyed by member id: the viewer's row is the one
  // whose GroupMember.user is the logged-in user
  const viewerMemberId = group.members
    .find(member => member.user === getCurrentUserId())?.id;
  const balancesByMember: Record<number, CurrencyBalance[]> = Object
    .fromEntries(balances.map(row => [row.member, row.balances]));
  const viewerBalances = viewerMemberId !== undefined
    ? balancesByMember[viewerMemberId] ?? []
    : [];

  // currencies any member paid, owed or settled in, plus per-expense
  // currencies; only worth calling out when there is more than the default
  const currenciesInUse = new Set([
    ...balances.flatMap(row => row.balances.map(balance => balance.currency)),
    ...expenses.map(expense => expense.currency),
  ]);

  const onLeft = () => {
    toast.success(`You left "${group.name}"`);
    navigate({ to: '/groups' });
  };

  const openSettleUp = (transfer: Transfer | null) => {
    setSettleTransfer(transfer);
    setSettleOpen(true);
  };

  // header button: the viewer's first suggestion, else the group's first
  const headerSuggestion = transfers.find(
    transfer => transfer.from_member === viewerMemberId
      || transfer.to_member === viewerMemberId,
  ) ?? transfers[0] ?? null;

  // from the blocked leave dialog: settle before leaving
  const goToSettleUp = () => {
    setLeaveOpen(false);
    openSettleUp(headerSuggestion);
  };

  return (
    <div>
      <Link to="/groups" className="text-[12.5px] text-faint hover:text-dim">
        ← Groups
      </Link>

      <div className="mt-1.5 mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h3 className="font-display text-2xl">{group.name}</h3>
          <div className="mt-[3px] font-mono text-[12px] text-faint">
            {group.members.length} members · default {group.currency}
            {currenciesInUse.size > 1 && ` · ${currenciesInUse.size} currencies in use`}
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setInviteOpen(true)}>
            Invite
          </Button>
          <Button onClick={() => openSettleUp(headerSuggestion)}>
            Settle up
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-[1fr_268px] items-start gap-5">
        <div className="flex flex-col gap-5">
          <BalanceCard balances={viewerBalances} />
          <GroupExpensesTable
            expenses={expenses}
            members={group.members}
            viewerMemberId={viewerMemberId}
            editable
            groupId={group.id}
          />
        </div>

        <div className="flex flex-col gap-5">
          <SuggestedCard
            group={group}
            transfers={transfers}
            viewerMemberId={viewerMemberId}
            onPick={openSettleUp}
          />
          <MembersCard
            group={group}
            balancesByMember={balancesByMember}
            viewerMemberId={viewerMemberId}
            onLeave={() => setLeaveOpen(true)}
          />
        </div>
      </div>

      <InviteDialog
        group={group}
        open={inviteOpen}
        onOpenChange={setInviteOpen}
        onChanged={fetchDetail}
      />
      <LeaveGroupDialog
        group={group}
        open={leaveOpen}
        onOpenChange={setLeaveOpen}
        onLeft={onLeft}
        onGoToSettleUp={goToSettleUp}
      />
      <SettleUpDialog
        group={group}
        transfer={settleTransfer}
        viewerMemberId={viewerMemberId}
        open={settleOpen}
        onOpenChange={setSettleOpen}
        onRecorded={fetchDetail}
      />
    </div>
  );
}
