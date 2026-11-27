import { useEffect, useState } from 'react';
import { createFileRoute, Link } from '@tanstack/react-router';

import { GroupExpenseForm } from '@/components/groups/group-expense-form';
import { type ExpenseGroup, getGroup } from '@/services/groups';

export const Route = createFileRoute('/_dashboardLayout/groups/$groupId/expenses/new')({
  component: AddGroupExpense,
});

function AddGroupExpense() {
  const { groupId } = Route.useParams();
  const [group, setGroup] = useState<ExpenseGroup | null>(null);
  const [notFound, setNotFound] = useState(false);

  useEffect(() => {
    getGroup(Number(groupId))
      .then(setGroup)
      .catch(() => setNotFound(true));
  }, [groupId]);

  if (notFound) {
    return (
      <div>
        <Link to="/groups" className="text-[12.5px] text-faint hover:text-dim">
          ← Groups
        </Link>
        <p className="mt-6 text-faint">Group not found.</p>
      </div>
    );
  }

  if (!group) {
    return (
      <div className="flex flex-col gap-4">
        <div className="h-8 w-48 animate-pulse rounded-lg bg-card-2" />
        <div className="h-96 animate-pulse rounded-lg bg-card-2" />
      </div>
    );
  }

  return (
    <div>
      <Link
        to="/groups/$groupId"
        params={{ groupId }}
        className="text-[12.5px] text-faint hover:text-dim"
      >
        ← {group.name}
      </Link>
      <div className="mt-1.5 mb-6">
        <h3 className="font-display text-2xl">Add expense</h3>
        <div className="mt-[3px] font-mono text-[12px] text-faint">
          {group.name} · default {group.currency}
        </div>
      </div>
      <GroupExpenseForm group={group} />
    </div>
  );
}
