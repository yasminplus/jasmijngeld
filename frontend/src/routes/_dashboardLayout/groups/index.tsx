import { useCallback, useEffect, useState } from 'react';
import { createFileRoute, useRouterState } from '@tanstack/react-router';
import { Plus } from 'lucide-react';
import { toast } from 'sonner';

import { CreateGroupDialog } from '@/components/groups/create-group-dialog';
import { GroupCard, NewGroupCard } from '@/components/groups/group-card';
import { Button } from '@/components/ui/button';
import { getCurrentUserId } from '@/lib/current-user';
import {
  type CurrencyBalance,
  type ExpenseGroup,
  getGroupBalances,
  getGroups,
} from '@/services/groups';

export const Route = createFileRoute('/_dashboardLayout/groups/')({
  component: GroupsOverview,
});

function GroupsOverview() {
  const state = useRouterState({ select: s => s.location.state });
  const [groups, setGroups] = useState<ExpenseGroup[]>([]);
  const [balancesByGroup, setBalancesByGroup] = useState<Record<number, CurrencyBalance[]>>({});
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);

  const fetchGroups = useCallback(() => {
    getGroups()
      .then(async groups => {
        setGroups(groups);
        // balances rows are keyed by member id: match the row whose
        // GroupMember.user is the logged-in user
        const userId = getCurrentUserId();
        const entries = await Promise.all(groups.map(async group => {
          const myMember = group.members.find(member => member.user === userId);
          const rows = await getGroupBalances(group.id).catch(() => []);
          const mine = rows.find(row => myMember !== undefined && row.member === myMember.id);
          return [group.id, mine?.balances ?? []] as const;
        }));
        setBalancesByGroup(Object.fromEntries(entries));
      })
      .catch(() => toast.error('Could not load your groups.'))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (state.message) toast.success(state.message);
  }, [state]);

  useEffect(() => {
    fetchGroups();
  }, [fetchGroups]);

  return (
    <div>
      <Button className="mb-4" onClick={() => setDialogOpen(true)}>
        <Plus />New group
      </Button>

      {loading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(236px,1fr))] gap-4">
          {[0, 1, 2, 3].map(index => (
            <div key={index} className="min-h-[150px] animate-pulse rounded-lg bg-card-2" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(236px,1fr))] gap-4">
          {groups.map(group => (
            <GroupCard key={group.id} group={group} viewerBalances={balancesByGroup[group.id]} />
          ))}
          <NewGroupCard onClick={() => setDialogOpen(true)} />
        </div>
      )}

      <CreateGroupDialog open={dialogOpen} onOpenChange={setDialogOpen} onCreated={fetchGroups} />
    </div>
  );
}
