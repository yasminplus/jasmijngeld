import { format, parse } from 'date-fns';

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
}

// category dot color, same hsl rule as CategoryIcon
function useCategoryColor(category: string | null): string | undefined {
  const { categories } = useExpenseStatic();
  if (!category) return undefined;
  const found = categories.find(entry => entry.name === category);
  return found ? `hsl(${found.hue} 100% 55%)` : undefined;
}

function ExpenseRow({ expense, members, viewerMemberId }: {
  expense: GroupExpense;
  members: GroupMember[];
  viewerMemberId?: number;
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
    </TableRow>
  );
}

// read-only expenses table: Date / Description / Payer / Your share / Total.
// row actions (edit, delete) arrive with the Phase 3/4 routes
export function GroupExpensesTable({ expenses, members, viewerMemberId }: GroupExpensesTableProps) {
  return (
    <section className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-[18px] pt-[14px] pb-[10px]">
        <span className="text-[11px] font-semibold tracking-[0.16em] uppercase text-dim">
          Expenses
        </span>
        <span className="font-mono text-[11px] text-faint">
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
          </TableRow>
        </TableHeader>
        <TableBody>
          {expenses.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={5} className="border-0 px-[18px] py-[11px] text-[13px] text-faint">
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
              />
            ))
          )}
        </TableBody>
      </Table>
    </section>
  );
}
