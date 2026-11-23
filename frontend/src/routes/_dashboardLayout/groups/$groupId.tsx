import { useEffect, useState } from 'react';
import { createFileRoute } from '@tanstack/react-router';

import { type ExpenseGroup, getGroup } from '@/services/groups';

export const Route = createFileRoute('/_dashboardLayout/groups/$groupId')({
  component: GroupDetail,
});

// placeholder. the balance card, expenses table and members card
// arrive with the next phase
function GroupDetail() {
  const { groupId } = Route.useParams();
  const [group, setGroup] = useState<ExpenseGroup | null>(null);

  useEffect(() => {
    getGroup(Number(groupId)).then(setGroup).catch(() => setGroup(null));
  }, [groupId]);

  if (!group) return null;

  return (
    <div>
      <h3 className="font-display text-2xl">{group.name}</h3>
      <div className="mt-1 font-mono text-xs text-faint">
        {group.members.length} members · default {group.currency}
      </div>
    </div>
  );
}
