import axios from 'axios';
import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter,
  DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { formatSignedMoney } from '@/lib/money';
import { type CurrencyBalance, type ExpenseGroup, leaveGroup } from '@/services/groups';

interface LeaveGroupDialogProps {
  group: ExpenseGroup;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** called after a successful leave; the caller navigates away */
  onLeft?: () => void;
  /** shown in the blocked state: close this dialog and open settle up */
  onGoToSettleUp?: () => void;
}

// Leave group: first a plain confirmation. If the backend blocks the
// leave with a 400 carrying the outstanding per-currency balances,
// the dialog switches to the blocked state showing exactly those
// balances — settle first, balances are per currency and never convert.
export function LeaveGroupDialog({ group, open, onOpenChange, onLeft, onGoToSettleUp }: LeaveGroupDialogProps) {
  const [blocked, setBlocked] = useState<CurrencyBalance[] | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const onLeave = () => {
    setSubmitting(true);
    leaveGroup(group.id)
      .then(ok => {
        if (ok) onLeft?.();
      })
      .catch(error => {
        // 400 carries {detail, balances: {currency: amount}}
        const blockedBalances = axios.isAxiosError(error) && error.response?.status === 400
          ? Object.entries(error.response.data?.balances ?? {})
              .map(([currency, amount]) => ({ currency, amount: String(amount) }))
          : [];
        if (blockedBalances.length > 0) {
          setBlocked(blockedBalances);
        } else {
          console.error(error);
          toast.error('Could not leave the group. Please try again.');
        }
      })
      .finally(() => setSubmitting(false));
  };

  // reopening always starts from the confirmation, however it was closed
  useEffect(() => {
    if (!open) setBlocked(null);
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">
            Leave {group.name}?
          </DialogTitle>
          <DialogDescription>
            {blocked
              ? "You can't leave while balances are outstanding."
              : "You will lose access to this group's balances and history."}
          </DialogDescription>
        </DialogHeader>

        {blocked && (
          <>
            {blocked.map(balance => (
              <div
                key={balance.currency}
                className="flex items-center gap-3 border-b border-border py-2.5 last:border-b-0"
              >
                <span className="w-[34px] shrink-0 font-mono text-[11px] text-faint">
                  {balance.currency}
                </span>
                <span className="text-[12.5px] text-dim">outstanding balance</span>
                <span
                  className={`ml-auto font-mono text-[14px] ${
                    Number(balance.amount) > 0 ? 'text-data' : 'text-destructive'
                  }`}
                >
                  {formatSignedMoney(balance.amount, balance.currency)}
                </span>
              </div>
            ))}
            <p className="font-mono text-[10.5px] text-faint">
              Settle these first — balances are per currency and never convert.
            </p>
            {onGoToSettleUp && (
              <button
                type="button"
                onClick={onGoToSettleUp}
                className="text-center text-[12.5px] font-medium text-gold-accent hover:underline"
              >
                → Go to settle up
              </button>
            )}
          </>
        )}

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Stay in group
          </Button>
          <Button
            type="button"
            onClick={onLeave}
            disabled={submitting || blocked !== null}
          >
            Leave group
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
