import { MemberAvatar } from '@/components/groups/avatar';
import { getCurrentUserId } from '@/lib/current-user';
import { formatMoney } from '@/lib/money';
import type { ExpenseGroup, GroupExpense } from '@/services/groups';

interface ExpenseSharesCardProps {
  group: ExpenseGroup;
  expense: GroupExpense;
}

interface SharesRowProps {
  memberName: string;
  isMemberGhost: boolean;
  amount: string;
  isPayer?: boolean;
  isUser?: boolean;
}

// one member of the "Who owes what" card: avatar, name with the
// "you" / "payer" tags, and the amount on the right
function SharesRow({ memberName, isMemberGhost, amount, isPayer = false, isUser = false }: SharesRowProps) {
  return (
    <div className="flex items-center gap-2.5 border-b border-border px-[18px] py-[11px] text-[13px] last:border-b-0">
      <MemberAvatar name={memberName} ghost={isMemberGhost} />
      <span className="min-w-0 truncate">
        {memberName}
        {isUser && (
          <span className="ml-2 font-mono text-[10.5px] text-faint">you</span>
        )}
        {isPayer && (
          <span className="ml-2 font-mono text-[10.5px] text-faint">payer</span>
        )}
      </span>
      <span className="ml-auto font-mono text-[13px]">{amount}</span>
    </div>
  );
}

// "Who owes what": one row per stored share of the expense
export function ExpenseSharesCard({ group, expense }: ExpenseSharesCardProps) {
  // only look for the viewer when there is a logged-in user, otherwise
  // `null === null` would match a ghost member (its user is null)
  const userId = getCurrentUserId();
  const viewerMemberId = userId !== null
    ? group.members.find(member => member.user === userId)?.id
    : undefined;

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-dim">
          Who owes what
        </span>
        <span className="font-mono text-[11px] text-faint">
          {expense.shares.length} of {group.members.length} participate
        </span>
      </div>
      {expense.shares.map(share => {
        const member = group.members.find(entry => entry.id === share.member);

        return (
          <SharesRow
            key={share.member}
            // a member that is not found should not happen: show the id
            // so the row and its amount stay visible
            memberName={member?.name ?? `#${share.member}`}
            isMemberGhost={member?.is_ghost ?? false}
            amount={formatMoney(share.share, expense.currency)}
            isUser={share.member === viewerMemberId}
            isPayer={share.member === expense.payer}
          />
        );
      })}
    </section>
  );
}
