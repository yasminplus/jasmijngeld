import { ChevronRight } from 'lucide-react';

import { MemberAvatar } from '@/components/groups/avatar';
import { formatMoney } from '@/lib/money';
import {
  type ExpenseGroup, type Transfer,
} from '@/services/groups';

interface SuggestedCardProps {
  group: ExpenseGroup;
  /** suggested payments that zero the group, from the settle-up endpoint */
  transfers: Transfer[];
  /** GroupMember id of the viewing user, undefined when not a member */
  viewerMemberId?: number;
  /** a suggestion row was clicked; omit for a read-only view */
  onPick?: (transfer: Transfer) => void;
}

// "Suggested" card: the minimal set of payments that clears the group.
// one row per transfer, viewer rows colored by direction:
// green when money comes to you, red when it leaves you.
// without onPick (ghost view) rows render read-only, without chevrons
export function SuggestedCard({ group, transfers, viewerMemberId, onPick }: SuggestedCardProps) {
  const memberName = (memberId: number): string =>
    group.members.find(member => member.id === memberId)?.name ?? `#${memberId}`;

  const row = (transfer: Transfer, key: string) => {
    const involvesViewer = transfer.from_member === viewerMemberId
      || transfer.to_member === viewerMemberId;
    const toViewer = transfer.to_member === viewerMemberId;
    const content = (
      <>
        <MemberAvatar
          name={memberName(transfer.from_member)}
          ghost={group.members.find(member => member.id === transfer.from_member)?.is_ghost}
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[12.5px] font-medium">
            {transfer.from_member === viewerMemberId
              ? 'you'
              : memberName(transfer.from_member)}
            {' → '}
            {toViewer ? 'you' : memberName(transfer.to_member)}
          </span>
        </span>
        <span
          className={`font-mono text-[12px] whitespace-nowrap ${
            !involvesViewer
              ? 'text-dim'
              : toViewer
                ? 'text-data'
                : 'text-destructive'
          }`}
        >
          {formatMoney(transfer.amount, transfer.currency)}
        </span>
        {onPick && <ChevronRight className="size-[13px] shrink-0 text-faint" aria-hidden />}
      </>
    );
    const rowClass =
      'flex w-full items-center gap-2.5 border-b border-border px-4 py-[11px] text-left last:border-b-0';
    if (!onPick) {
      return (
        <div key={key} className={rowClass}>
          {content}
        </div>
      );
    }
    return (
      <button
        key={key}
        type="button"
        onClick={() => onPick(transfer)}
        className={`${rowClass} cursor-pointer transition-colors hover:bg-card-2`}
      >
        {content}
      </button>
    );
  };

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold tracking-[0.16em] uppercase text-dim">
          Suggested
        </span>
        <span className="font-mono text-[11px] text-faint">
          {transfers.length > 0
            ? `${transfers.length} ${transfers.length === 1 ? 'payment' : 'payments'} clear all`
            : ''}
        </span>
      </div>

      {transfers.length === 0 ? (
        <div className="flex items-center gap-3 px-4 py-[11px]">
          <span className="font-mono text-[12px] text-faint">all settled</span>
        </div>
      ) : (
        transfers.map(transfer =>
          row(
            transfer,
            `${transfer.from_member}-${transfer.to_member}-${transfer.currency}-${transfers.indexOf(transfer)}`,
          ),
        )
      )}
    </section>
  );
}
