import { zodResolver } from '@hookform/resolvers/zod';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';

import { InputField } from '@/components/form/input-field';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from '@/components/ui/form';
import { useGlobalDataContext } from '@/context/globaldata';
import {
  createGroup,
  createGroupSchema,
  type CreateGroupForm,
  type ExpenseGroup,
} from '@/services/groups';
import { cn } from '@/lib/utils';

const CURRENCY_SYMBOLS: Record<string, string> = { EUR: '€', USD: '$', GBP: '£', IDR: 'Rp' };

interface CreateGroupDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated?: (group: ExpenseGroup) => void;
}

// Create a group: name + default currency grid.
// the default only preselects on new expenses. 
// any currency can still be used per expense
export function CreateGroupDialog({ open, onOpenChange, onCreated }: CreateGroupDialogProps) {
  const { enabledCurrencies, defaultCurrency } = useGlobalDataContext();
  const [submitting, setSubmitting] = useState(false);
  const form = useForm<CreateGroupForm>({
    resolver: zodResolver(createGroupSchema),
    defaultValues: { name: '', currency: defaultCurrency || '' },
  });
  const currency = form.watch('currency');

  const onSubmit = (values: CreateGroupForm) => {
    setSubmitting(true);
    createGroup(values)
      .then(group => {
        onOpenChange(false);
        form.reset({ name: '', currency: defaultCurrency || '' });
        toast.success(`Group "${group.name}" has been created`);
        onCreated?.(group);
      })
      .catch(() => toast.error('Could not create the group. Please try again.'))
      .finally(() => setSubmitting(false));
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-normal">Create a group</DialogTitle>
          <DialogDescription>
            Balances are tracked per currency, no conversion.
          </DialogDescription>
        </DialogHeader>

        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4">
            <InputField
              name="name"
              control={form.control}
              label="Group name"
              required
              placeholder="e.g. Bali Trip"
            />

            <FormField
              control={form.control}
              name="currency"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    Default currency<span className="text-destructive"> *</span>
                  </FormLabel>
                  <FormControl>
                    <div className="grid grid-cols-4 gap-2">
                      {enabledCurrencies.map(cur => (
                        <button
                          key={cur}
                          type="button"
                          onClick={() => field.onChange(cur)}
                          className={cn(
                            'cursor-pointer rounded-lg border bg-well py-2 text-center font-mono text-xs transition-colors',
                            currency === cur
                              ? 'border-gold-accent text-foreground'
                              : 'border-border text-dim hover:text-foreground',
                          )}
                        >
                          {cur} {CURRENCY_SYMBOLS[cur] ?? ''}
                        </button>
                      ))}
                    </div>
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={submitting}>
                Create group
              </Button>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
