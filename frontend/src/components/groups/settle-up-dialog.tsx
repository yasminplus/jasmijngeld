import { zodResolver } from '@hookform/resolvers/zod';
import { useEffect, useState } from 'react';
import { useForm } from 'react-hook-form';
import { format } from 'date-fns';
import { toast } from 'sonner';

import { InputField } from '@/components/form/input-field';
import { MemberAvatar } from '@/components/groups/avatar';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter,
  DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from '@/components/ui/form';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { useGlobalDataContext } from '@/context/globaldata';
import { formatMoney } from '@/lib/money';
import {
  type ExpenseGroup, type Transfer,
  createSettlement,
  normalizeDecimal,
  settleUpSchema,
  type SettleUpForm,
} from '@/services/groups';

interface SettleUpDialogProps {
  group: ExpenseGroup;
  /** the picked suggestion; null opens the dialog in the all-settled state */
  transfer: Transfer | null;
  /** GroupMember id of the viewing user, undefined when not a member */
  viewerMemberId?: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** called after a settlement was recorded, so the page can refetch */
  onRecorded?: () => void;
}

// Settle up: records a payment (a settlement), never an expense.
// opened from a picked suggestion, the amount and currency come
// prefilled but stay editable; a settlement is per currency and never
// converts, so other currency balances stay untouched
export function SettleUpDialog({ group, transfer, viewerMemberId, open, onOpenChange, onRecorded }: SettleUpDialogProps) {
  const { enabledCurrencies } = useGlobalDataContext();
  const [submitting, setSubmitting] = useState(false);

  const memberName = (memberId: number): string =>
    group.members.find(member => member.id === memberId)?.name ?? `#${memberId}`;

  const form = useForm<SettleUpForm>({
    resolver: zodResolver(settleUpSchema),
    defaultValues: {
      amount: transfer?.amount ?? '',
      currency: transfer?.currency ?? group.currency,
    },
  });

  // a newly picked suggestion resets the form while the dialog opens
  useEffect(() => {
    if (open) {
      form.reset({
        amount: transfer?.amount ?? '',
        currency: transfer?.currency ?? group.currency,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, transfer]);

  const onRecord = (values: SettleUpForm) => {
    if (!transfer) return;
    setSubmitting(true);
    createSettlement(group.id, {
      from_member: transfer.from_member,
      to_member: transfer.to_member,
      amount: normalizeDecimal(values.amount),
      currency: values.currency,
      // the mockup has no date field: a payment is recorded today
      date: format(new Date(), 'yyyy-MM-dd'),
    })
      .then(() => {
        toast.success(`Payment recorded — ${memberName(transfer.from_member)} → ${memberName(transfer.to_member)}`);
        onOpenChange(false);
        onRecorded?.();
      })
      .catch(error => {
        console.error(error);
        toast.error('Could not record the payment. Please try again.');
      })
      .finally(() => setSubmitting(false));
  };

  const fromName = transfer ? memberName(transfer.from_member) : '';
  const toName = transfer ? memberName(transfer.to_member) : '';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">Settle up</DialogTitle>
          <DialogDescription>
            {transfer
              ? `${group.name} · records a payment, not an expense`
              : 'Everyone is settled up in this group.'}
          </DialogDescription>
        </DialogHeader>

        {transfer && (
          <Form {...form}>
            <form onSubmit={form.handleSubmit(onRecord)} noValidate className="grid gap-4">
              {/* who pays whom, straight from the suggestion */}
              <div className="grid gap-2">
                <div className="flex items-center gap-2.5 rounded-lg border border-border bg-well px-3 py-2.5">
                  <MemberAvatar name={fromName} />
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium">{fromName}</div>
                    <div className="font-mono text-[10.5px] text-faint">pays</div>
                  </div>
                  <span
                    className={`ml-auto font-mono text-[12px] whitespace-nowrap ${
                      transfer.to_member === viewerMemberId
                        ? 'text-data'
                        : transfer.from_member === viewerMemberId
                          ? 'text-destructive'
                          : 'text-dim'
                    }`}
                  >
                    {transfer.to_member === viewerMemberId
                      ? `owes you ${formatMoney(transfer.amount, transfer.currency)}`
                      : formatMoney(transfer.amount, transfer.currency)}
                  </span>
                </div>
                <div className="flex items-center gap-2.5 rounded-lg border border-border bg-well px-3 py-2.5">
                  <MemberAvatar name={toName} />
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium">{toName}</div>
                    <div className="font-mono text-[10.5px] text-faint">
                      receives{transfer.to_member === viewerMemberId ? ' · you' : ''}
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex items-start gap-2">
                <div className="flex-1">
                  <InputField
                    name="amount"
                    control={form.control}
                    label="Amount"
                    required
                    placeholder="0.00"
                    className="font-mono text-lg"
                  />
                </div>
                <FormField
                  control={form.control}
                  name="currency"
                  render={({ field }) => (
                    <FormItem className="w-[86px]">
                      {/* no label, like the mockup: alignment with Amount */}
                      <FormLabel>&nbsp;</FormLabel>
                      <FormControl>
                        <Select value={field.value} onValueChange={field.onChange}>
                          <SelectTrigger className="w-[86px] font-mono text-[12.5px]">
                            <SelectValue placeholder="CUR" />
                          </SelectTrigger>
                          <SelectContent>
                            {enabledCurrencies.map(currency => (
                              <SelectItem key={currency} value={currency}>
                                {currency}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>

              <p className="font-mono text-[10.5px] text-faint">
                Payments are per currency — balances are never converted.
              </p>

              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                  Cancel
                </Button>
                <Button type="submit" disabled={submitting}>
                  Record payment
                </Button>
              </DialogFooter>
            </form>
          </Form>
        )}

        {!transfer && (
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Close
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
