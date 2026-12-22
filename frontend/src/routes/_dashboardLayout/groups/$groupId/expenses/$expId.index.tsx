import { ExpenseDetailsCard } from '@/components/groups/expense-details-card'
import { ExpenseLineItems } from '@/components/groups/expense-line-items';
import { ExpenseSharesCard } from '@/components/groups/expense-shares';
import { getGroup, getGroupExpense, type ExpenseGroup, type GroupExpense } from '@/services/groups'
import { createFileRoute, Link } from '@tanstack/react-router'
import { AxiosError } from 'axios';

interface ViewLoaderData {
  group: ExpenseGroup;
  expense: GroupExpense;
}
export const Route = createFileRoute(
  '/_dashboardLayout/groups/$groupId/expenses/$expId/',
)({
  component: ViewGroupExpense,
  loader: async ({ params }) => {
    try {
      const [group, expense] = await Promise.all([
        getGroup(Number(params.groupId)),
        getGroupExpense(Number(params.groupId), Number(params.expId)),
      ]);
      const data: ViewLoaderData = { group, expense };
      return data;
    } catch (error) {
      if (error instanceof AxiosError) {
        // return a consistent shape so Route.useLoaderData() can be typed/checked
        return { status: error.response?.status ?? 500, message: error.message };
      }
      // re-throw unexpected errors so the router can handle them
      throw error;
    }
  }
})

function ViewGroupExpense() {
  const { groupId } = Route.useParams();
  const loaderData = Route.useLoaderData();

  if ('status' in loaderData) {
    return (
      <div>
        <Link
          to="/groups/$groupId"
          params={{ groupId }}
          className="text-[12.5px] text-faint hover:text-dim"
        >
          ← Groups
        </Link>
        <p className="mt-6 text-faint">Expense not found.</p>
      </div>
    )
  }

  const { group, expense } = loaderData;

  return (
    <div className='grid grid-cols-[1fr_300px] items-start gap-5'>
      {/* left column: line items (itemized only), then who owes what */}
      <div className='flex flex-col gap-5'>
        {expense.split_mode === 'ITEMIZED' 
          && <ExpenseLineItems group={group} expense={expense} />}
        <ExpenseSharesCard group={group} expense={expense} />
      </div>
      {/* right column (300px): receipt (later), then details */}
      <div className='flex flex-col gap-5'>
        <ExpenseDetailsCard group={group} expense={expense} />
      </div>
    </div>
  )
}
