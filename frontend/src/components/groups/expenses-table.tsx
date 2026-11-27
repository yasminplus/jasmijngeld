import { format, parse } from 'date-fns';
import { Pencil } from 'lucide-react';
import { Link } from '@tanstack/react-router';

import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from '@/components/ui/table';
import { useExpenseStatic } from '@/context/expense-static';
import { formatMoney } from '@/lib/money';
import {
  type ExpenseGroup, type GroupExpense, type GroupMember,
} from '@/services/groups';

interface GroupExpensesTableProps {
  expenses: GroupExpense[];
  members: ExpenseGroup['members'];
  /** GroupMember id of the viewing user, undefined when not a member */
  viewerMemberId?: number;
  /** member view: "+ Add expense" in the head and a per-row edit link;
   * omitted on read-only views (ghost page) */
  editable?: boolean;
  /** the group's id, needed for the action links when editable */
  groupId?: number;
}

// category dot color, same hsl rule as CategoryIcon
function useCategoryColor(category: string | null): string | undefined {
  const { categories } = useExpenseStatic();
  if (!category) return undefined;
  const found = categories.find(entry => entry.name === category);
  return found ? `hsl(${found.hue} 100% 55%)` : undefined;
}

function ExpenseRow({ expense, members, viewerMemberId, editable }: {
  expense: GroupExpense;
  members: GroupMember[];
  viewerMemberId?: number;
  editable?: boolean;
}) {
  const color = useCategoryColor(expense.category);
  const payer = members.find(member => member.id === expense.payer);
  // "your share": the viewer's row of the expense's stored shares;
  // a member who left (or pays nothing) has none and gets a dash
  const myShare = expense.shares.find(share => share.member === viewerMemberId);

  return (
    <TableRow className="hover:bg-transparent">
      <TableCell className="border-b border-border px-[18px] py-[11px] font-mono text-[12px] text-dim">
        {format(parse(expense.date, 'yyyy-MM-dd', new Date()), 'd MMM')}
      </TableCell>
      <TableCell className="border-b border-border px-[18px] py-[11px]">
        <span className="flex min-w-0 items-center gap-2">
          {color && (
            <span
              className="size-2 shrink-0 rounded-full"
              style={{ backgroundColor: color }}
            />
          )}
          <span className="truncate font-medium">{expense.description}</span>
        </span>
      </TableCell>
      <TableCell className="border-b border-border px-[18px] py-[11px] font-mono text-[12px] text-dim">
        {payer ? (payer.id === viewerMemberId ? 'You' : payer.name) : '—'}
      </TableCell>
      <TableCell className="border-b border-border px-[18px] py-[11px] text-right font-mono text-[12.5px]">
        {myShare
          ? formatMoney(myShare.share, expense.currency)
          : <span className="text-faint">—</span>}
      </TableCell>
      <TableCell className="border-b border-border px-[18px] py-[11px] text-right font-mono text-[12.5px]">
        {formatMoney(expense.amount, expense.currency)}
      </TableCell>
      {editable && (
        <TableCell className="border-b border-border px-[18px] py-[11px] text-right">
          <Link
            to="/groups/$groupId/expenses/$expId/edit"
            params={{ groupId: String(expense.group), expId: String(expense.id) }}
            title="Edit"
            aria-label={`Edit ${expense.description}`}
            className="inline-flex text-faint transition-colors hover:text-text"
          >
            <Pencil className="size-3.5" />
          </Link>
        </TableCell>
      )}
    </TableRow>
  );
}

// expenses table: Date / Description / Payer / Your share / Total,
// plus the member-only actions ("+ Add expense" in the head and a
// per-row edit link) when editable
export function GroupExpensesTable({ expenses, members, viewerMemberId, editable, groupId }: GroupExpensesTableProps) {
  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold tracking-[0.16em] uppercase text-dim">
          Expenses
        </span>
        <span className="flex items-baseline gap-3 font-mono text-[11px] text-faint">
          {editable && groupId !== undefined && (
            <Link
              to="/groups/$groupId/expenses/new"
              params={{ groupId: String(groupId) }}
              className="font-sans text-[12px] font-medium text-dim transition-colors hover:text-text"
            >
              + Add expense
            </Link>
          )}
          {expenses.length}
        </span>
      </div>

      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent border-b border-border">
            <TableHead className="h-auto px-[18px] py-[9px] text-[10.5px] font-semibold tracking-[0.14em] uppercase text-faint">Date</TableHead>
            <TableHead className="h-auto px-[18px] py-[9px] text-[10.5px] font-semibold tracking-[0.14em] uppercase text-faint">Description</TableHead>
            <TableHead className="h-auto px-[18px] py-[9px] text-[10.5px] font-semibold tracking-[0.14em] uppercase text-faint">Payer</TableHead>
            <TableHead className="h-auto px-[18px] py-[9px] text-right text-[10.5px] font-semibold tracking-[0.14em] uppercase text-faint">Your share</TableHead>
            <TableHead className="h-auto px-[18px] py-[9px] text-right text-[10.5px] font-semibold tracking-[0.14em] uppercase text-faint">Total</TableHead>
            {editable && <TableHead className="h-auto w-10 px-[18px] py-[9px]"><span className="sr-only">Actions</span></TableHead>}
          </TableRow>
        </TableHeader>
        <TableBody>
          {expenses.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={editable ? 6 : 5} className="border-0 px-[18px] py-[11px] text-[13px] text-faint">
                No expenses yet
              </TableCell>
            </TableRow>
          ) : (
            expenses.map(expense => (
              <ExpenseRow
                key={expense.id}
                expense={expense}
                members={members}
                viewerMemberId={viewerMemberId}
                editable={editable}
              />
            ))
          )}
        </TableBody>
      </Table>
    </section>
  );
}
