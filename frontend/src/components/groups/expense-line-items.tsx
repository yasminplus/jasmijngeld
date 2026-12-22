import { MemberAvatar } from '@/components/groups/avatar';
import { formatMoney } from '@/lib/money';
import { centsToDecimal, toCents } from '@/lib/split';
import { cn } from '@/lib/utils';
import type { ExpenseGroup, GroupExpense, GroupMember } from '@/services/groups';

interface ExpenseLineItemsCardProps {
  group: ExpenseGroup;
  expense: GroupExpense;
}

interface ItemRowProps {
  name: string;
  amount: string;
  /** every member who takes part in the expense: one chip each, the same
   * chips in the same order on every row so they line up in columns */
  chipMembers: GroupMember[];
  /** member ids that take part in this item: their chips are "on" */
  itemParticipantIds: number[];
}

// one receipt line: name, amount and one chip per participant of the
// expense (gold border = this member shares the item)
function ItemRow({ name, amount, chipMembers, itemParticipantIds }: ItemRowProps) {
  return (
    <div className="items-center grid grid-cols-[1fr_130px_108px] gap-2 border-b border-border px-[18px] py-[11px] text-[13px] last:border-b-0 ">
      <span className="min-w-0 truncate">{name}</span>
      <span className="text-right font-mono text-[13px]">{amount}</span>
      <span className="flex flex-wrap justify-end gap-1">
        {chipMembers.map(member => {
          const isOn = itemParticipantIds.includes(member.id);
          return (
            // title: chips only show initials, so two members can look alike
            <span key={member.id} title={member.name} className="flex">
              <MemberAvatar
                name={member.name}
                ghost={member.is_ghost}
                className={cn(
                  'size-[22px] border-[1.5px] text-[9px]',
                  // a ghost keeps its dashed border, the others get an
                  // invisible one, so on and off chips have the same size
                  !member.is_ghost && 'border-transparent',
                  // off chips only fade: a dashed border means "ghost"
                  isOn ? 'border-gold text-text' : 'opacity-50',
                )}
              />
            </span>
          );
        })}
      </span>
    </div>
  );
}

// a row under the items without chips: tax or service
function SummaryRow({ label, amount}: {
  label: string;
  amount: string;
}) {
  return (
    <div
      className=
        "px-[18px] text-[12.5px] text-dim grid grid-cols-[1fr_130px_108px] items-center gap-2 border-b border-border py-[9px]"
    >
      <span>{label}</span>
      <span className="text-right font-mono text-[12px]">
        {amount}
      </span>
      <span className="text-[11.5px] text-faint text-right">by item share</span>
    </div>
  );
}

// its top border sits against the bottom border of the row above, so the
// line before the total is twice as thick as the others
function TotalRow({ total, breakdown }: {total: string; breakdown: string}) {
  return (
    <div className="flex justify-between border-t border-border py-3 px-[18px] text-[12.5px] text-dim">
      <span>Total <b className="font-mono font-medium text-text">{total}</b> </span>
      <span>{breakdown}</span>
    </div>
  )
}

// "Line items" of an itemized expense: one row per receipt line
export function ExpenseLineItems({ group, expense }: ExpenseLineItemsCardProps) {
  // everyone who shares at least one item, by member id so the chips
  // keep the same place on every row
  const participantIds = new Set(expense.items.flatMap(item => item.participants));
  const chipMembers = group.members
    .filter(member => participantIds.has(member.id))
    .sort((a, b) => a.id - b.id);
  const itemCents = expense.items.reduce(
    (sum, item) => sum + (toCents(item.amount) ?? 0), 0);
  const subtotal = centsToDecimal(itemCents);
  const breakdown = [
    `Items ${formatMoney(subtotal, expense.currency)}`,
    Number(expense.service) !== 0 && 'service',
    Number(expense.tax) !== 0 && 'tax'
  ].filter(Boolean).join(' + ');

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-dim">
          Line items
        </span>
        <span className="font-mono text-[11px] text-faint">{expense.items.length}</span>
      </div>
      {expense.items.map((item, index) => (
        // items have no id and the list never reorders, so the index is a safe key
        <ItemRow
          key={index}
          name={item.name}
          amount={formatMoney(item.amount, expense.currency)}
          chipMembers={chipMembers}
          itemParticipantIds={item.participants}
        />
      ))}
      {/* tax and service are part of the total, not on top of it; they
          arrive as strings ("0.00" when the receipt has none) */}
      {Number(expense.service) !== 0 && (
        <SummaryRow label="Service" amount={formatMoney(expense.service, expense.currency)} />
      )}
      {Number(expense.tax) !== 0 && (
        <SummaryRow label="Tax" amount={formatMoney(expense.tax, expense.currency)} />
      )}
      <TotalRow total={formatMoney(expense.amount, expense.currency)} breakdown={breakdown} />
    </section>
  );
}
