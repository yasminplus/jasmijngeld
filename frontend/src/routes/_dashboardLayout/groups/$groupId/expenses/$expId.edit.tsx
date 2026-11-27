import { createFileRoute, Link, useNavigate } from '@tanstack/react-router';
import { AxiosError } from 'axios';

import { GroupExpenseForm } from '@/components/groups/group-expense-form';
import { type ExpenseGroup, type GroupExpense, getGroup, getGroupExpense } from '@/services/groups';

interface EditLoaderData {
  group: ExpenseGroup;
  expense: GroupExpense;
}

export const Route = createFileRoute(
  '/_dashboardLayout/groups/$groupId/expenses/$expId/edit'
)({
  component: EditGroupExpense,
  loader: async ({ params }) => {
    try {
      const [group, expense] = await Promise.all([
        getGroup(Number(params.groupId)),
        getGroupExpense(Number(params.groupId), Number(params.expId)),
      ]);
      const data: EditLoaderData = { group, expense };
      return data;
    } catch (error) {
      if (error instanceof AxiosError) {
        // return a consistent shape so Route.useLoaderData() can be typed/checked
        return { status: error.response?.status ?? 500, message: error.message };
      }
      // re-throw unexpected errors so the router can handle them
      throw error;
    }
  },
});

function EditGroupExpense() {
  const { groupId } = Route.useParams();
  const navigate = useNavigate();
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
    );
  }

  const { group, expense } = loaderData;

  return (
    <div>
      <button
        type="button"
        onClick={() => navigate({ to: '/groups/$groupId', params: { groupId } })}
        className="text-[12.5px] text-faint hover:text-dim"
      >
        ← {group.name}
      </button>
      <div className="mt-1.5 mb-6">
        <h3 className="font-display text-2xl">Edit expense</h3>
        <div className="mt-[3px] font-mono text-[12px] text-faint">
          {group.name} · {expense.split_mode.toLowerCase()} split
        </div>
      </div>
      <GroupExpenseForm group={group} expense={expense} />
    </div>
  );
}
