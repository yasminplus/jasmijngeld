import { MemberAvatar } from '@/components/groups/avatar';
import { formatMoney, formatSignedMoney } from '@/lib/money';
import {
  type CurrencyBalance, type ExpenseGroup, type GroupMember,
} from '@/services/groups';

interface MembersCardProps {
  group: ExpenseGroup;
  /** per-currency balance rows keyed by member id, from the balances endpoint */
  balancesByMember: Record<number, CurrencyBalance[]>;
  /** GroupMember id of the viewing user, undefined when not a member */
  viewerMemberId?: number;
  onLeave: () => void;
}

// per-member balance lines, from the viewer's point of view like the
// mockup: a member who owes shows "owes €X" in green (money coming to
// you), a member you owe shows "−X" in red; "settled" when none
function MemberAmounts({ balances }: { balances: CurrencyBalance[] }) {
  const nonZero = balances.filter(balance => Number(balance.amount) !== 0);
  if (nonZero.length === 0) {
    return <span className="font-mono text-[11px] whitespace-nowrap text-faint">settled</span>;
  }
  return (
    <span className="flex flex-col items-end">
      {nonZero.map(balance => {
        const owesViewer = Number(balance.amount) < 0;
        return (
          <span
            key={balance.currency}
            className={`font-mono text-[11px] whitespace-nowrap ${
              owesViewer ? 'text-data' : 'text-destructive'
            }`}
          >
            {owesViewer
              ? `owes ${formatMoney(-Number(balance.amount), balance.currency)}`
              : formatSignedMoney(-Number(balance.amount), balance.currency)}
          </span>
        );
      })}
    </span>
  );
}

function MemberRow({ member, balances, viewerMemberId }: {
  member: GroupMember;
  balances: CurrencyBalance[];
  viewerMemberId?: number;
}) {
  const isViewer = member.id === viewerMemberId;
  return (
    <div className="flex items-center gap-2.5 border-b border-border px-4 py-2.5 last:border-b-0">
      <MemberAvatar name={member.name} ghost={member.is_ghost} />
      <div className="min-w-0">
        <div className="truncate text-[13px] font-medium">{member.name}</div>
        {(isViewer || member.is_ghost) && (
          <div className="font-mono text-[10.5px] text-faint">
            {isViewer ? 'you' : 'ghost'}
          </div>
        )}
      </div>
      <div className="ml-auto">
        <MemberAmounts balances={balances} />
      </div>
    </div>
  );
}

// members list with per-member balances and the leave button
export function MembersCard({ group, balancesByMember, viewerMemberId, onLeave }: MembersCardProps) {
  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold tracking-[0.16em] uppercase text-dim">
          Members
        </span>
        <span className="font-mono text-[11px] text-faint">{group.members.length}</span>
      </div>

      {group.members.map(member => (
        <MemberRow
          key={member.id}
          member={member}
          balances={balancesByMember[member.id] ?? []}
          viewerMemberId={viewerMemberId}
        />
      ))}

      <button
        type="button"
        onClick={onLeave}
        className="block w-full border-t border-border py-[11px] text-center text-[12.5px] font-medium text-destructive transition-colors hover:bg-card-2"
      >
        Leave group
      </button>
    </section>
  );
}
