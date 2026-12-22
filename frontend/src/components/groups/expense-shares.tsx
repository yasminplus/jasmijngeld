import { MemberAvatar } from '@/components/groups/avatar';
import { getCurrentUserId } from '@/lib/current-user';
import { formatMoney } from '@/lib/money';
import { centsToDecimal, distributeCents, toCents } from '@/lib/split';
import { cn } from '@/lib/utils';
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
  itemsAmount?: string;
}

// one member of the "Shares" card: avatar, name with the "you" / "paid"
// tags, their part of the items (itemized only), and the amount on the right
function SharesRow({ memberName, isMemberGhost, amount, isPayer = false, isUser = false, itemsAmount}: SharesRowProps) {
  return (
    <div className="flex items-center gap-2.5 border-b border-border px-[18px] py-[11px] text-[13px] last:border-b-0">
      <MemberAvatar name={memberName} ghost={isMemberGhost} />
      <span className="min-w-0 truncate">
        {memberName}
        {isUser && (
          <span className="ml-2 font-mono text-[10.5px] text-faint">you</span>
        )}
        {isPayer && (
          <span className="ml-2 font-mono text-[10.5px] text-faint">paid</span>
        )}
      </span>
      {itemsAmount && (
        <span className="ml-auto font-mono text-[11.5px] text-faint">items {itemsAmount}</span>
      )}
      <span className={cn("font-mono text-[13px] min-w-[110px] text-right", !itemsAmount && "ml-auto")}>{amount}</span>
    </div>
  );
}

// "Shares": one row per stored share of the expense
export function ExpenseSharesCard({ group, expense }: ExpenseSharesCardProps) {
  // only look for the viewer when there is a logged-in user, otherwise
  // `null === null` would match a ghost member (its user is null)
  const userId = getCurrentUserId();
  const viewerMemberId = userId !== null
    ? group.members.find(member => member.user === userId)?.id
    : undefined;
  // <member id, their share of the items, in cents>
  const itemCents: Record<number, number> = {};
  for (const item of expense.items) {
    // sorted by id: leftover cents go to the same people as in the backend
    const ids = [...item.participants].sort((a, b) => a - b);
    const parts = distributeCents(toCents(item.amount) ?? 0, ids.map(() => 1));
    ids.forEach((id, i) => {
      itemCents[id] = (itemCents[id] ?? 0) + parts[i];
    });
  }
  const payer = group.members.find(member => member.id === expense.payer);
  // what the viewer owes: undefined when they paid or have no share
  const owedShare = expense.payer !== viewerMemberId
    ? expense.shares.find(share => share.member === viewerMemberId)
    : undefined;

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-dim">
          Shares
        </span>
        <span className="font-mono text-[11px] text-faint">
          {expense.shares.length} of {group.members.length} members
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
            itemsAmount={share.member in itemCents ? centsToDecimal(itemCents[share.member]) : undefined}
          />
        );
      })}
      {owedShare && (
        <div className="flex items-center justify-between px-[18px] py-3 text-[13px] bg-destructive/7">
          <span>You owe {payer?.name ?? `#${expense.payer}`} for this expense</span>
          <span className="font-mono text-[14px] text-destructive">
            {formatMoney(owedShare.share, expense.currency)}
          </span>
        </div>
      )}
      {/* only itemized expenses can have service or tax ("0.00" on others) */}
      {(Number(expense.service) !== 0 || Number(expense.tax) !== 0) && (
        <p className="px-[18px] pt-2.5 pb-3.5 text-[12px] text-faint">
          Service and tax are split in proportion to each person's items.
        </p>
      )}
    </section>
  );
}
