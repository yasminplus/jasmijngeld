import { format, parse } from 'date-fns';
import { CalendarIcon, Loader2, Plus, ReceiptText, Scale, ScanLine, X } from 'lucide-react';
import { useEffect, useMemo, useState, type DragEvent, type FormEvent } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { toast } from 'sonner';

import { MemberAvatar } from '@/components/groups/avatar';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { useExpenseStatic } from '@/context/expense-static';
import { useGlobalDataContext } from '@/context/globaldata';
import { getCurrentUserId } from '@/lib/current-user';
import { formatMoney } from '@/lib/money';
import { centsToDecimal, distributeCents, toCents } from '@/lib/split';
import { cn } from '@/lib/utils';
import {
  type ExpenseGroup, type GroupExpense, type GroupExpenseWrite, type SplitMode,
  type SplitPayload,
  createGroupExpense, deleteReceipt, getReceiptUrl, normalizeDecimal, readReceipt,
  updateGroupExpense, uploadReceipt,
} from '@/services/groups';

interface GroupExpenseFormProps {
  group: ExpenseGroup;
  /** present on the edit route; absent when creating */
  expense?: GroupExpense;
}

// initials of a member name, same rule as MemberAvatar, for the item
// participant chips
function initialsOf(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(word => word[0])
    .join('')
    .toUpperCase();
}

// stored "0.00" starts as an empty field: the input already shows 0.00 as
// its placeholder, and the API cannot tell "no line" from a zero line
function initialAmount(value: string): string {
  return value === '0.00' ? '' : value;
}

function initialBreakdown(expense?: GroupExpense): { tax: string; service: string } {
  if (expense?.split_mode !== 'ITEMIZED') return { tax: '', service: '' };
  return {
    tax: initialAmount(expense.tax),
    service: initialAmount(expense.service),
  };
}

// one line item as the form holds it: the read shape with the
// participant ids as an editable list
interface ItemDraft {
  name: string;
  amount: string;
  participants: number[];
}

type ShareUnit = 'percent' | 'weights';

const MODES: { value: SplitMode; label: string }[] = [
  { value: 'EQUAL', label: 'Equally' },
  { value: 'EXACT', label: 'By shares' },
  { value: 'ITEMIZED', label: 'Itemized' },
];

function FieldLabel({ htmlFor, children }: { htmlFor?: string; children: React.ReactNode }) {
  return (
    <label
      htmlFor={htmlFor}
      className="mb-1.5 block text-[10.5px] font-semibold uppercase tracking-[0.14em] text-dim"
    >
      {children}
    </label>
  );
}

function CardHead({ title, sub, subClassName }: {
  title: string;
  sub?: string;
  subClassName?: string;
}) {
  return (
    <div className="flex items-baseline justify-between border-b border-border px-3.5 pb-[9px] pt-[13px]">
      <span className="text-[11px] font-semibold uppercase tracking-[0.16em] text-dim">
        {title}
      </span>
      {sub && (
        <span className={cn('font-mono text-[11px] text-faint', subClassName)}>{sub}</span>
      )}
    </div>
  );
}

function FieldError({ message }: { message?: string }) {
  if (!message) return null;
  return <p className="mt-1 font-mono text-[10.5px] text-destructive">{message}</p>;
}

// name cell of a preview row: "Yasmin you" / "Fem ghost" like the
// members card
function MemberName({ name, ghost }: { name: string; ghost?: boolean }) {
  return (
    <span className="min-w-0 truncate">
      <span className="font-medium">{name}</span>
      {ghost && <i className="ml-1.5 not-italic font-mono text-[11px] text-faint">ghost</i>}
    </span>
  );
}

/**
 * Create/edit form for one group expense. One form, three split modes
 * (Equally / By shares / Itemized); the live preview mirrors the
 * backend's cent rules (see lib/split.ts) so what you see is what a
 * save stores. Receipt upload works on the saved expense — on create
 * the picked file is stored right after the expense is created, and
 * scanning (AI prefill of the items) lives on the edit page.
 */
export function GroupExpenseForm({ group, expense }: GroupExpenseFormProps) {
  const navigate = useNavigate();
  const { enabledCurrencies } = useGlobalDataContext();
  const { categories } = useExpenseStatic();

  // only active members can appear in any split payload: the backend
  // validates every member reference (participants, shares, items,
  // payer) against the active members of the group
  const activeMembers = useMemo(
    () => group.members
      .filter(member => member.status === 'ACTIVE')
      .sort((a, b) => a.id - b.id),
    [group.members],
  );
  const memberName = (memberId: number): string =>
    group.members.find(member => member.id === memberId)?.name ?? `#${memberId}`;
  const viewerMemberId = group.members
    .find(member => member.user === getCurrentUserId())?.id;

  // members who left but hold shares/items of the stored expense:
  // the new split can no longer include them, saving re-splits among
  // the current members
  const departedMembers = useMemo(() => {
    if (!expense) return [];
    return group.members.filter(member =>
      member.status === 'LEFT'
      && (expense.shares.some(share => share.member === member.id)
        || expense.items.some(item => item.participants.includes(member.id)))
    );
  }, [expense, group.members]);
  // a stored payer who left: the PATCH omits payer (only active
  // members are accepted) unless another member is picked
  const payerLeft = Boolean(
    expense
    && !activeMembers.some(member => member.id === expense.payer),
  );

  const [amount, setAmount] = useState(expense?.amount ?? '');
  const [currency, setCurrency] = useState(expense?.currency ?? group.currency);
  const [date, setDate] = useState(expense?.date ?? format(new Date(), 'yyyy-MM-dd'));
  const [stringDate, setStringDate] = useState(
    format(parse(expense?.date ?? format(new Date(), 'yyyy-MM-dd'), 'yyyy-MM-dd', new Date()), 'dd/MM/yyyy'),
  );
  const [description, setDescription] = useState(expense?.description ?? '');
  const [category, setCategory] = useState<string | null>(expense?.category ?? null);
  const [payer, setPayer] = useState<number | null>(
    expense?.payer ?? viewerMemberId ?? activeMembers[0]?.id ?? null,
  );

  const [mode, setMode] = useState<SplitMode>(expense?.split_mode ?? 'EQUAL');
  // seed the checklist from the stored split: equal/exact from the
  // share rows, itemized from the union of the item participants
  const [participants, setParticipants] = useState<number[]>(() => {
    if (!expense) return activeMembers.map(member => member.id);
    return expense.split_mode === 'ITEMIZED'
      ? [...new Set(expense.items.flatMap(item => item.participants))]
        .filter(id => activeMembers.some(member => member.id === id))
      : expense.shares.map(share => share.member)
        .filter(id => activeMembers.some(member => member.id === id));
  });
  // EXACT opens in weights mode seeded with the stored share amounts:
  // weights normalize to exactly those amounts, so Σ always matches
  const [unit, setUnit] = useState<ShareUnit>(expense?.split_mode === 'EXACT' ? 'weights' : 'percent');
  const [shareInputs, setShareInputs] = useState<Record<number, string>>(() => {
    if (expense?.split_mode !== 'EXACT') return {};
    return Object.fromEntries(
      expense.shares
        .filter(share => activeMembers.some(member => member.id === share.member))
        .map(share => [share.member, share.share]),
    );
  });
  const [items, setItems] = useState<ItemDraft[]>(() =>
    expense
      ? expense.items.map(item => ({
        name: item.name,
        amount: item.amount,
        participants: item.participants
          .filter(id => activeMembers.some(member => member.id === id)),
      }))
      : [],
  );
  const [tax, setTax] = useState(() => initialBreakdown(expense).tax);
  const [service, setService] = useState(() => initialBreakdown(expense).service);

  // receipt state: scanned totals for the match indicator, a picked
  // file waiting for the create save, and whether a receipt is stored
  // (edit only — receipts exist only on stored itemized expenses)
  const [receiptTotal, setReceiptTotal] = useState<number | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [receiptStored, setReceiptStored] = useState(false);
  const [saving, setSaving] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [dateOpen, setDateOpen] = useState(false);
  const [dateError, setDateError] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});

  // probe for a stored receipt once (404 = none): the blob url is only
  // used to test existence and is revoked when the form unmounts
  useEffect(() => {
    if (!expense || expense.split_mode !== 'ITEMIZED') return;
    let url: string | null = null;
    getReceiptUrl(group.id, expense.id)
      .then(receiptUrl => {
        url = receiptUrl;
        setReceiptStored(true);
      })
      .catch(() => {});
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [expense, group.id]);

  // itemized: the amount is derived, Σ items + tax + service
  const itemsTotal = useMemo(
    () => items.reduce((total, item) => total + (toCents(item.amount) ?? 0), 0),
    [items],
  );
  const taxCents = useMemo(() => toCents(tax) ?? 0, [tax]);
  const serviceCents = useMemo(() => toCents(service) ?? 0, [service]);
  const grandTotal = itemsTotal + taxCents + serviceCents;

  useEffect(() => {
    if (mode === 'ITEMIZED') setAmount(centsToDecimal(grandTotal));
  }, [mode, grandTotal]);

  // the expense amount in cents; null while the typed value is not a
  // valid decimal (submit is blocked, previews show 0)
  const totalCents = mode === 'ITEMIZED' ? grandTotal : toCents(amount);

  // equal preview, mirroring the backend: participants sorted by id,
  // leftover cents one each to the first members in that order
  const equalShares = useMemo(() => {
    const ids = [...participants].sort((a, b) => a - b);
    const amounts = distributeCents(totalCents ?? 0, ids.map(() => 1));
    return ids.map((member, index) => ({ member, cents: amounts[index] }));
  }, [participants, totalCents]);
  const equalEach = equalShares.length > 0
    ? Math.floor((totalCents ?? 0) / equalShares.length)
    : 0;

  // by-shares preview: percents (2 decimals, must sum to 100) or
  // weights (any positive numbers, normalized automatically) — both
  // end up as exact cent amounts via the same distribution rule
  const weightOf = (memberId: number): number => {
    const raw = shareInputs[memberId] ?? '';
    if (unit === 'percent') return (toCents(raw) ?? 0) / 100;
    const value = Number(normalizeDecimal(raw));
    return Number.isFinite(value) && value > 0 ? value : 0;
  };
  const exactShares = useMemo(() => {
    const ids = [...participants].sort((a, b) => a - b);
    const amounts = distributeCents(totalCents ?? 0, ids.map(weightOf));
    return ids.map((member, index) => ({ member, cents: amounts[index] }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [participants, shareInputs, unit, totalCents]);
  const percentSum = useMemo(
    () => participants.reduce((sum, id) => sum + (toCents(shareInputs[id] ?? '') ?? 0), 0),
    [participants, shareInputs],
  );
  const percentOk = percentSum === 10000; // percents are stored ×100
  const weightsSum = useMemo(
    () => participants.reduce((sum, id) => sum + weightOf(id), 0),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [participants, shareInputs],
  );

  // -----------------------------------------------------------------
  // handlers
  // -----------------------------------------------------------------

  const toggleParticipant = (memberId: number) => {
    setParticipants(current =>
      current.includes(memberId)
        ? current.filter(id => id !== memberId)
        : [...current, memberId],
    );
    // no longer sharing: drop the member from every item
    setItems(current => current.map(item => ({
      ...item,
      participants: item.participants.filter(id => id !== memberId),
    })));
    setErrors(current => ({ ...current, participants: '', split: '' }));
  };

  const switchMode = (next: SplitMode) => {
    setMode(next);
    setErrors(current => ({ ...current, amount: '', split: '', items: '' }));
  };

  const setItem = (index: number, changes: Partial<ItemDraft>) => {
    setItems(current => current.map((item, i) => i === index ? { ...item, ...changes } : item));
    setReceiptTotal(null);
  };

  const addItem = () => {
    setItems(current => [...current, {
      name: '',
      amount: '',
      participants: [...participants].sort((a, b) => a - b),
    }]);
  };

  const removeItem = (index: number) => {
    setItems(current => current.filter((_, i) => i !== index));
    setReceiptTotal(null);
  };

  const toggleItemParticipant = (index: number, memberId: number) => {
    setItems(current => current.map((item, i) => i === index ? {
      ...item,
      participants: item.participants.includes(memberId)
        ? item.participants.filter(id => id !== memberId)
        : [...item.participants, memberId],
    } : item));
    setReceiptTotal(null);
  };

  const onDateStringChange = (value: string) => {
    setStringDate(value);
    const parsed = parse(value, 'dd/MM/yyyy', new Date());
    if (Number.isNaN(parsed.getTime())) {
      setDateError('Invalid date');
    } else {
      setDateError('');
      setDate(format(parsed, 'yyyy-MM-dd'));
    }
  };

  // jpg/jpeg/png/webp, 8 MB — the backend enforces this too
  const acceptReceiptFile = (file: File | undefined): boolean => {
    if (!file) return false;
    if (!/image\/(jpeg|png|webp)/.test(file.type)) {
      toast.error('Receipts must be jpg, png or webp');
      return false;
    }
    if (file.size > 8 * 1024 * 1024) {
      toast.error('Receipts can be at most 8 MB');
      return false;
    }
    return true;
  };

  const onFilePicked = (file: File | undefined) => {
    if (!file || !acceptReceiptFile(file)) return;
    if (expense) {
      // the expense exists: store right away, scanning unlocks below
      uploadReceipt(group.id, expense.id, file)
        .then(() => {
          setReceiptStored(true);
          toast.success('Receipt stored');
        })
        .catch(() => toast.error('Could not store the receipt. Please try again.'));
    } else {
      setPendingFile(file);
    }
  };

  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    onFilePicked(event.dataTransfer.files[0]);
  };

  const onRemoveReceipt = () => {
    if (expense) {
      deleteReceipt(group.id, expense.id)
        .then(() => {
          setReceiptStored(false);
          setReceiptTotal(null);
          toast.success('Receipt removed');
        })
        .catch(() => toast.error('Could not remove the receipt. Please try again.'));
    } else {
      setPendingFile(null);
    }
  };

  // read the stored receipt with the vision model and prefill the
  // items — nothing is saved, submitting the prefill is a normal
  // itemized save. Overwriting typed items asks first, like the
  // personal expense form does for text parsing
  const onScan = () => {
    if (!expense) return;
    const apply = () => {
      setScanning(true);
      readReceipt(group.id, expense.id)
        .then(prefill => {
          setItems(prefill.items.map(item => ({
            name: item.name,
            amount: normalizeDecimal(item.amount),
            participants: [...participants].sort((a, b) => a - b),
          })));
          setTax(prefill.tax ?? '');
          setService(prefill.service ?? '');
          setReceiptTotal(toCents(normalizeDecimal(prefill.total)));
          toast.success('Receipt scanned — check the items, then save');
        })
        .catch(() => toast.error('Could not scan the receipt. Please try again.'))
        .finally(() => setScanning(false));
    };
    const hasTypedItems = items.some(
      item => item.name.trim() !== '' || item.amount.trim() !== '',
    );
    if (hasTypedItems) {
      toast('Scanning overwrites the items you typed.', {
        action: <Button onClick={apply}>Overwrite</Button>,
      });
    } else {
      apply();
    }
  };

  // -----------------------------------------------------------------
  // validation & payload
  // -----------------------------------------------------------------

  function validate(): boolean {
    const next: Record<string, string> = {};
    if (totalCents === null || totalCents <= 0) {
      next.amount = 'Please enter an amount greater than 0';
    }
    if (description.trim() === '') {
      next.description = 'Please enter a description';
    } else if (description.length > 100) {
      next.description = 'Keep the description under 100 characters';
    }
    if (payer === null) {
      next.payer = 'Please pick who paid';
    }
    if (mode !== 'ITEMIZED' && participants.length === 0) {
      next.participants = 'Pick at least one participant';
    }
    if (mode === 'EXACT') {
      if (unit === 'percent' && !percentOk) {
        next.split = 'Percentages must add up to 100%';
      } else if (unit === 'weights' && weightsSum <= 0) {
        next.split = 'Please enter the shares';
      } else if (exactShares.some(row => row.cents <= 0)) {
        next.split = 'Every participant must get at least 0.01';
      }
    }
    if (mode === 'ITEMIZED') {
      if (items.length === 0) {
        next.items = 'Add at least one item';
      } else {
        const bad = items.findIndex(
          item => item.name.trim() === ''
            || (toCents(item.amount) ?? 0) <= 0
            || item.participants.length === 0,
        );
        if (bad !== -1) {
          next.items = `Check item ${bad + 1}: a name, an amount and at least one participant are needed`;
        }
      }
      if ((tax.trim() !== '' && toCents(tax) === null)
        || (service.trim() !== '' && toCents(service) === null)) {
        next.items = 'Tax and service must be numbers like 3.75';
      }
    }
    setErrors(next);
    return Object.keys(next).length === 0;
  }

  function buildSplit(): SplitPayload {
    if (mode === 'EQUAL') {
      return { mode: 'EQUAL', participants: [...participants].sort((a, b) => a - b) };
    }
    if (mode === 'EXACT') {
      return {
        mode: 'EXACT',
        shares: exactShares.map(row => ({
          member: row.member,
          amount: centsToDecimal(row.cents),
        })),
      };
    }
    return {
      mode: 'ITEMIZED',
      items: items.map(item => ({
        name: item.name.trim(),
        amount: centsToDecimal(toCents(item.amount) ?? 0),
        participants: [...item.participants].sort((a, b) => a - b)
          .map(member => ({ member })),
      })),
      // required by the backend even when the receipt has no such line;
      // taxCents/serviceCents are `toCents(...) ?? 0`, so always finite
      tax: centsToDecimal(taxCents),
      service: centsToDecimal(serviceCents),
    };
  }

  const onSave = (event: FormEvent) => {
    event.preventDefault();
    if (!validate() || totalCents === null || payer === null) return;
    setSaving(true);
    const payload: GroupExpenseWrite = {
      amount: centsToDecimal(totalCents),
      currency,
      date,
      description: description.trim(),
      category: category ?? null,
      payer,
      split: buildSplit(),
    };
    const request = expense
      // a payer who has since left cannot be sent again (only active
      // members pass validation): omit it, the stored payer stays
      ? updateGroupExpense(group.id, expense.id,
        payerLeft && payer === expense.payer ? { ...payload, payer: undefined } : payload)
      : createGroupExpense(group.id, payload);
    request
      .then(saved => {
        if (!expense && pendingFile) {
          // receipt upload needs a saved expense: store it now, then leave
          return uploadReceipt(group.id, saved.id, pendingFile)
            .then(() => toast.success('Expense added — receipt stored'))
            .catch(() => toast.error(
              'Expense added, but the receipt could not be stored. You can attach it on the edit page.',
            ));
        }
        toast.success(expense ? 'Expense updated' : 'Expense added');
        return undefined;
      })
      .then(() => {
        navigate({ to: '/groups/$groupId', params: { groupId: String(group.id) } });
      })
      .catch(() => toast.error('Could not save the expense. Please try again.'))
      .finally(() => setSaving(false));
  };

  const onCancel = () => {
    navigate({ to: '/groups/$groupId', params: { groupId: String(group.id) } });
  };

  // -----------------------------------------------------------------
  // render
  // -----------------------------------------------------------------

  const payerOptions = payerLeft && expense
    ? [...activeMembers, group.members.find(member => member.id === expense.payer)!]
    : activeMembers;

  return (
    <form onSubmit={onSave} noValidate>
      <div className="overflow-hidden rounded-lg border border-border bg-card">
        <div className="grid grid-cols-[1fr_296px] items-start gap-5 p-[18px]">
          {/* main column */}
          <div className="flex flex-col gap-3.5">
            <div className="grid grid-cols-2 gap-3.5">
              <div>
                <FieldLabel htmlFor="gexp-amount">Amount</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    id="gexp-amount"
                    value={mode === 'ITEMIZED' ? centsToDecimal(grandTotal) : amount}
                    onChange={event => setAmount(event.target.value)}
                    disabled={mode === 'ITEMIZED'}
                    placeholder="0.00"
                    className="font-mono text-[20px]"
                    aria-label="Amount"
                  />
                  <Select value={currency} onValueChange={setCurrency}>
                    <SelectTrigger className="w-[86px] shrink-0 font-mono text-[12.5px]">
                      <SelectValue placeholder="CUR" />
                    </SelectTrigger>
                    <SelectContent>
                      {enabledCurrencies.map(option => (
                        <SelectItem key={option} value={option}>{option}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                {mode === 'ITEMIZED'
                  ? <p className="mt-1 font-mono text-[10px] text-faint">auto — sum of items, tax and service</p>
                  : <FieldError message={errors.amount} />}
              </div>
              <div>
                <FieldLabel htmlFor="gexp-date">Date</FieldLabel>
                <Popover open={dateOpen} onOpenChange={setDateOpen}>
                  <div className="relative">
                    <Input
                      id="gexp-date"
                      value={stringDate}
                      onChange={event => onDateStringChange(event.target.value)}
                      aria-label="Date"
                    />
                    <PopoverTrigger asChild>
                      <Button
                        type="button"
                        variant="outline"
                        className="absolute right-0 top-1/2 -translate-y-1/2 rounded-l-none"
                      >
                        <CalendarIcon className="size-4" />
                      </Button>
                    </PopoverTrigger>
                  </div>
                  <PopoverContent className="w-auto p-0">
                    <Calendar
                      mode="single"
                      weekStartsOn={1}
                      selected={parse(stringDate, 'dd/MM/yyyy', new Date())}
                      onDayClick={selected => {
                        if (!selected) return;
                        setDate(format(selected, 'yyyy-MM-dd'));
                        setStringDate(format(selected, 'dd/MM/yyyy'));
                        setDateError('');
                        setDateOpen(false);
                      }}
                      defaultMonth={parse(date, 'yyyy-MM-dd', new Date())}
                    />
                  </PopoverContent>
                </Popover>
                {dateError !== '' && <FieldError message={dateError} />}
              </div>
            </div>

            <div>
              <FieldLabel htmlFor="gexp-description">Description</FieldLabel>
              <Input
                id="gexp-description"
                value={description}
                onChange={event => setDescription(event.target.value)}
                maxLength={100}
                placeholder="What was this for?"
              />
              <FieldError message={errors.description} />
            </div>

            <div className="grid grid-cols-2 gap-3.5">
              <div>
                <FieldLabel>Category</FieldLabel>
                <Select
                  value={category ?? '__none'}
                  onValueChange={value => setCategory(value === '__none' ? null : value)}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="No category" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none">No category</SelectItem>
                    {categories.map(cat => (
                      <SelectItem key={cat.name} value={cat.name}>
                        <span className="flex items-center gap-2">
                          <span
                            className="size-2 shrink-0 rounded-full"
                            style={{ backgroundColor: `hsl(${cat.hue} 100% 55%)` }}
                          />
                          {cat.name}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <FieldLabel>Paid by</FieldLabel>
                <Select
                  value={payer !== null ? String(payer) : ''}
                  onValueChange={value => setPayer(Number(value))}
                >
                  <SelectTrigger aria-label="Paid by">
                    <SelectValue placeholder="Who paid?" />
                  </SelectTrigger>
                  <SelectContent>
                    {payerOptions.map(member => (
                      <SelectItem key={member.id} value={String(member.id)}>
                        {member.id === viewerMemberId ? 'You' : member.name}
                        {member.status === 'LEFT' ? ' (left)' : ''}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FieldError message={errors.payer} />
              </div>
            </div>
          </div>

          {/* side column */}
          <div className="flex flex-col gap-3.5">
            <section className="overflow-hidden rounded-lg border border-border bg-card">
              <CardHead
                title="Participants"
                sub={`${participants.length} of ${activeMembers.length}`}
              />
              {activeMembers.map(member => (
                <label
                  key={member.id}
                  className="flex cursor-pointer items-center gap-2.5 border-b border-border px-3.5 py-2 text-[13px] last:border-b-0"
                >
                  <input
                    type="checkbox"
                    className="size-4 accent-gold"
                    checked={participants.includes(member.id)}
                    onChange={() => toggleParticipant(member.id)}
                  />
                  <MemberAvatar name={member.name} ghost={member.is_ghost} className="size-[26px] text-[9px]" />
                  <MemberName name={member.name} ghost={member.is_ghost} />
                  {member.id === viewerMemberId && (
                    <i className="not-italic font-mono text-[11px] text-faint">you</i>
                  )}
                </label>
              ))}
              {departedMembers.length > 0 && (
                <div className="border-t border-border bg-well px-3.5 py-2 font-mono text-[10.5px] text-faint">
                  {departedMembers.map(member => member.name).join(', ')}
                  {' '}left the group — saving re-splits among current members
                </div>
              )}
              {errors.participants && (
                <div className="border-t border-border bg-well px-3.5 py-2">
                  <FieldError message={errors.participants} />
                </div>
              )}
            </section>

            {mode !== 'ITEMIZED' && (
              <section className="overflow-hidden rounded-lg border border-border bg-card">
                <CardHead
                  title={mode === 'EXACT' ? 'Split — by shares' : 'Split'}
                  sub={mode === 'EXACT'
                    ? (unit === 'percent' ? `Σ ${percentSum / 100}%` : `Σ weights ${weightsSum}`)
                    : undefined}
                  subClassName={cn(
                    mode === 'EXACT' && unit === 'percent' && (percentOk ? 'text-data' : 'text-destructive'),
                  )}
                />
                <div className="mx-3.5 mt-3 flex gap-[3px] rounded-lg border border-border bg-well p-[3px]">
                  {MODES.map(entry => (
                    <button
                      key={entry.value}
                      type="button"
                      onClick={() => switchMode(entry.value)}
                      className={cn(
                        'flex-1 rounded-md py-1.5 text-[11.5px] font-semibold text-dim transition-colors',
                        mode === entry.value && 'bg-card-2 text-text',
                      )}
                    >
                      {entry.label}
                    </button>
                  ))}
                </div>

                {mode === 'EQUAL' && (
                  <>
                    <div className="px-3.5 pt-3 pb-1.5 text-[12.5px] text-dim">
                      {formatMoney((totalCents ?? 0) / 100, currency)} ÷ {equalShares.length} ={' '}
                      <b className="font-mono">{formatMoney(equalEach / 100, currency)}</b> each
                    </div>
                    {equalShares.map(row => (
                      <div
                        key={row.member}
                        className="flex items-center gap-2.5 border-b border-border px-3.5 py-2 text-[13px] last:border-b-0"
                      >
                        <MemberAvatar name={memberName(row.member)} className="size-6 text-[9px]" />
                        <MemberName name={memberName(row.member)} />
                        <span className="ml-auto font-mono text-[12.5px]">
                          {formatMoney(row.cents / 100, currency)}
                        </span>
                        {row.cents > equalEach && (
                          <span className="whitespace-nowrap rounded border border-line-2 px-1 py-px font-mono text-[10px] text-faint">
                            +{formatMoney((row.cents - equalEach) / 100, currency)}
                          </span>
                        )}
                      </div>
                    ))}
                  </>
                )}

                {mode === 'EXACT' && (
                  <>
                    {exactShares.map(row => (
                      <div
                        key={row.member}
                        className="flex items-center gap-2.5 border-b border-border px-3.5 py-2 text-[13px]"
                      >
                        <MemberAvatar name={memberName(row.member)} className="size-6 text-[9px]" />
                        <MemberName name={memberName(row.member)} />
                        <Input
                          value={shareInputs[row.member] ?? ''}
                          onChange={event => setShareInputs(current => ({
                            ...current,
                            [row.member]: event.target.value,
                          }))}
                          placeholder={unit === 'percent' ? '%' : 'w'}
                          inputMode="decimal"
                          aria-label={`Share for ${memberName(row.member)}`}
                          className="ml-auto h-7 w-[64px] rounded-md border-line-2 bg-well px-2 text-right font-mono text-[12.5px]"
                        />
                        <span className="w-[72px] text-right font-mono text-[12.5px]">
                          {formatMoney(row.cents / 100, currency)}
                        </span>
                      </div>
                    ))}
                    <div className="flex items-center justify-between px-3.5 py-2.5 font-mono text-[10.5px] text-faint">
                      <button
                        type="button"
                        onClick={() => setUnit(current => current === 'percent' ? 'weights' : 'percent')}
                        className="flex items-center gap-1 rounded border border-line-2 px-1 py-px text-faint transition-colors hover:text-dim"
                      >
                        <Scale className="size-3" />
                        switch to {unit === 'percent' ? 'weights' : 'percent'}
                      </button>
                      <span>
                        {unit === 'percent'
                          ? 'percentages must add up to 100%'
                          : 'weights normalize automatically'}
                      </span>
                    </div>
                  </>
                )}

                {expense?.split_mode === 'ITEMIZED' && (
                  <div className="border-t border-border bg-well px-3.5 py-2">
                    <FieldError message="Saving in this mode removes the stored items and receipt." />
                  </div>
                )}
                {errors.split && (
                  <div className="border-t border-border bg-well px-3.5 py-2">
                    <FieldError message={errors.split} />
                  </div>
                )}
              </section>
            )}

            {mode === 'ITEMIZED' && (
              <>
                <section className="overflow-hidden rounded-lg border border-border bg-card">
                  <CardHead
                    title="Receipt"
                    sub={receiptStored ? '✓ stored' : undefined}
                    subClassName={receiptStored ? 'text-data' : undefined}
                  />
                  {(receiptStored || pendingFile) && (
                    <div className="mx-3.5 mt-3 flex items-center gap-2 rounded-lg border border-border bg-well px-2.5 py-2 font-mono text-[11px] text-dim">
                      <ReceiptText className="size-3.5 shrink-0" />
                      <span className="truncate">
                        {pendingFile ? pendingFile.name : 'receipt image'}
                      </span>
                      {pendingFile && (
                        <span className="shrink-0 text-faint">
                          · {Math.max(1, Math.ceil(pendingFile.size / 1024))} KB
                        </span>
                      )}
                      <span className={cn('ml-auto shrink-0', receiptStored ? 'text-data' : 'text-faint')}>
                        {receiptStored ? 'stored' : 'after saving'}
                      </span>
                      <button
                        type="button"
                        onClick={onRemoveReceipt}
                        title="Remove receipt"
                        className="shrink-0 text-faint transition-colors hover:text-destructive"
                      >
                        <X className="size-3.5" />
                      </button>
                    </div>
                  )}
                  <label
                    className="mx-3.5 my-3 block cursor-pointer rounded-[10px] border-[1.5px] border-dashed border-line-2 bg-well px-2.5 py-4 text-center text-[12px] text-faint"
                    onDrop={onDrop}
                    onDragOver={event => event.preventDefault()}
                  >
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      className="hidden"
                      onChange={event => {
                        onFilePicked(event.target.files?.[0]);
                        event.target.value = '';
                      }}
                    />
                    <b className="block font-medium text-dim">Drop a receipt here</b>
                    or browse — jpg, png, webp · max 8 MB
                  </label>
                  {expense && (
                    <div className="flex gap-2 px-3.5 pb-3.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="flex-1"
                        disabled={!receiptStored || scanning}
                        onClick={onScan}
                      >
                        {scanning
                          ? <Loader2 className="size-4 animate-spin" />
                          : <ScanLine className="size-4" />}
                        Scan receipt
                      </Button>
                    </div>
                  )}
                  {!expense && (
                    <p className="px-3.5 pb-3.5 font-mono text-[10.5px] text-faint">
                      The receipt is stored when you save. Scan it on the edit page to prefill the items.
                    </p>
                  )}
                </section>

                <section className="overflow-hidden rounded-lg border border-border bg-card">
                  <CardHead title="Line items" sub={String(items.length)} />
                  {items.map((item, index) => (
                    <div
                      key={index}
                      className="grid grid-cols-[1fr_84px_auto] items-center gap-2 border-b border-border px-3.5 py-2"
                    >
                      <Input
                        value={item.name}
                        onChange={event => setItem(index, { name: event.target.value })}
                        placeholder="Item"
                        aria-label={`Item ${index + 1} name`}
                        className="h-auto w-full border-0 bg-transparent px-0 text-[13px] shadow-none focus-visible:ring-0"
                      />
                      <Input
                        value={item.amount}
                        onChange={event => setItem(index, { amount: event.target.value })}
                        placeholder="0.00"
                        inputMode="decimal"
                        aria-label={`Item ${index + 1} amount`}
                        className="h-auto w-full border-0 bg-transparent px-0 text-right font-mono text-[12.5px] shadow-none focus-visible:ring-0"
                      />
                      <div className="flex items-center gap-1.5">
                        <div className="flex max-w-[168px] flex-wrap justify-end gap-1">
                          {[...participants].sort((a, b) => a - b).map(memberId => {
                            const on = item.participants.includes(memberId);
                            return (
                              <button
                                key={memberId}
                                type="button"
                                title={memberName(memberId)}
                                aria-pressed={on}
                                aria-label={`${memberName(memberId)} on item ${index + 1}`}
                                onClick={() => toggleItemParticipant(index, memberId)}
                                className={cn(
                                  'flex size-[22px] items-center justify-center rounded-full text-[9px] font-semibold transition-colors',
                                  on
                                    ? 'border border-gold bg-card-2 text-text'
                                    : 'border border-dashed border-line-2 text-faint opacity-45',
                                )}
                              >
                                {initialsOf(memberName(memberId))}
                              </button>
                            );
                          })}
                        </div>
                        <button
                          type="button"
                          onClick={() => removeItem(index)}
                          title="Remove item"
                          aria-label={`Remove item ${index + 1}`}
                          className="text-faint transition-colors hover:text-destructive"
                        >
                          <X className="size-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={addItem}
                    className="mx-3.5 my-2.5 block w-[calc(100%-28px)] rounded-lg border border-dashed border-line-2 py-[7px] text-[12px] font-medium text-dim transition-colors hover:border-gold hover:text-text"
                  >
                    <span className="flex items-center justify-center gap-1">
                      <Plus className="size-3.5" /> Add item
                    </span>
                  </button>
                  <div className="grid grid-cols-2 gap-2 border-t border-border px-3.5 py-2.5">
                    <div>
                      <FieldLabel htmlFor="gexp-tax">Tax</FieldLabel>
                      <Input
                        id="gexp-tax"
                        value={tax}
                        onChange={event => { setTax(event.target.value); setReceiptTotal(null); }}
                        placeholder="0.00"
                        inputMode="decimal"
                        aria-label="Tax"
                        className="h-7 font-mono text-[12.5px]"
                      />
                    </div>
                    <div>
                      <FieldLabel htmlFor="gexp-service">Service</FieldLabel>
                      <Input
                        id="gexp-service"
                        value={service}
                        onChange={event => { setService(event.target.value); setReceiptTotal(null); }}
                        placeholder="0.00"
                        inputMode="decimal"
                        aria-label="Service"
                        className="h-7 font-mono text-[12.5px]"
                      />
                    </div>
                  </div>
                  <div className="flex items-center justify-between border-t border-border px-3.5 py-[11px] text-[12.5px] text-dim">
                    <span>
                      Total{' '}
                      <b className="ml-1 font-mono text-text">
                        {formatMoney(grandTotal / 100, currency)}
                      </b>
                    </span>
                    {receiptTotal !== null && (
                      <span className="font-mono text-[10.5px]">
                        {receiptTotal === grandTotal
                          ? <span className="text-data">receipt ✓ matches</span>
                          : <span className="text-destructive">receipt ✗ {formatMoney(receiptTotal / 100, currency)}</span>}
                      </span>
                    )}
                  </div>
                  {errors.items && (
                    <div className="border-t border-border bg-well px-3.5 py-2">
                      <FieldError message={errors.items} />
                    </div>
                  )}
                </section>
              </>
            )}
          </div>
        </div>

        <div className="flex justify-end gap-2 border-t border-border px-[18px] py-[14px]">
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="submit" disabled={saving}>
            {saving && <Loader2 className="animate-spin" />}
            Save expense
          </Button>
        </div>
      </div>
    </form>
  );
}
