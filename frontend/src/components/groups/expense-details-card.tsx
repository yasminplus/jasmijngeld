import type { ReactNode } from 'react';

import { formatMoney } from '@/lib/money';
import { type ExpenseGroup, type GroupExpense, MODES } from '@/services/groups';

interface ExpenseDetailsCardProps {
  group: ExpenseGroup;
  expense: GroupExpense;
}

// "16 Nov 2026"; one formatter shared by both helpers below
const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

// "2026-11-16" -> "16 Nov 2026". Split the text so the date does not
// move because of time zones (new Date("2026-11-16") reads it as UTC)
function formatISODate(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  // month in JS starts at 0, so subtract 1
  return dateFormat.format(new Date(year, month - 1, day));
}

// full timestamp from the backend -> date in the viewer's time zone
function formatISOTimestamp(isoTimestamp: string): string {
  return dateFormat.format(new Date(isoTimestamp));
}

// one key/value row of the card; the last row has no bottom border
function DetailRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-3 border-b border-border px-[18px] py-[9px] text-[12.5px] last:border-b-0">
      <span className="text-dim">{label}</span>
      <span className="text-right font-mono text-[12px]">{children}</span>
    </div>
  );
}

// "Details" card of the expense detail page: amount, date, category,
// payer, split method, who added it and when it was last edited
export function ExpenseDetailsCard({ group, expense }: ExpenseDetailsCardProps) {
  const payer = group.members.find(member => member.id === expense.payer);
  const loggedBy = group.members.find(member => member.user === expense.logged_by);
  // Date.parse turns the ISO string into milliseconds
  const diffMs = Date.parse(expense.updated_at) - Date.parse(expense.created_at);
  // gaps under 1 minute count as "not edited" (a receipt upload right
  // after creating the expense also touches updated_at)
  const edited = diffMs > 60000;

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-dim">
          Details
        </span>
      </div>
      <DetailRow label="Amount">
        {formatMoney(expense.amount, expense.currency)}
      </DetailRow>
      <DetailRow label="Date">{formatISODate(expense.date)}</DetailRow>
      <DetailRow label="Category">{expense.category ?? '—'}</DetailRow>
      <DetailRow label="Paid by">{payer?.name ?? '—'}</DetailRow>
      <DetailRow label="Split method">
        {MODES.find(mode => mode.value === expense.split_mode)?.label ?? expense.split_mode}
      </DetailRow>
      <DetailRow label="Added">
        {formatISOTimestamp(expense.created_at)}
        {loggedBy ? ` by ${loggedBy.name}` : ''}
      </DetailRow>
      <DetailRow label="Edited">
        {edited ? formatISOTimestamp(expense.updated_at) : 'never'}
      </DetailRow>
    </section>
  );
}
