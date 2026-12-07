import { z } from 'zod';

import axiosInstance from '@/services/axios';

// ---------------------------------------------------------------------------
// types (mirror backend/split/serializers.py)
// ---------------------------------------------------------------------------

export interface GroupMember {
  id: number;
  user: number | null;
  name: string;
  display_name: string;
  is_ghost: boolean;
  status: 'ACTIVE' | 'LEFT';
  joined_at: string;
  left_at: string | null;
}

export interface ExpenseGroup {
  id: number;
  name: string;
  currency: string;
  created_by: number;
  created_at: string;
  archived_at: string | null;
  members: GroupMember[];
}

export type SplitMode = 'EQUAL' | 'EXACT' | 'ITEMIZED';

// the user-facing name of each split mode, in display order
export const MODES: { value: SplitMode; label: string }[] = [
  { value: 'EQUAL', label: 'Equally' },
  { value: 'EXACT', label: 'By shares' },
  { value: 'ITEMIZED', label: 'Itemized' },
];

export interface GroupExpenseItem {
  name: string;
  amount: string;
  participants: number[];
}

// one stored share row of an expense: the member's id and their
// amount; sorted by member id, Σ share == the expense's amount
export interface GroupExpenseShare {
  member: number;
  share: string;
}

export interface GroupExpense {
  id: number;
  group: number;
  amount: string;
  currency: string;
  date: string;
  description: string;
  category: string | null;
  payer: number; // GroupMember id
  split_mode: SplitMode;
  items: GroupExpenseItem[];
  shares: GroupExpenseShare[];
  // itemized receipt breakdown: part of amount, not on top of it; "0.00"
  // on other modes. Stored so the edit form can resend them
  tax: string;
  service: string;
  logged_by: number;
  created_at: string;
  updated_at: string;
}

// the write-only split payload of a group expense:
// - EQUAL: split among the participants by the backend
// - EXACT: the shares must sum to the amount to the cent
// - ITEMIZED: items + tax + service must sum to the amount; tax and
//   service are required (send "0.00" when the receipt shows none)
export type SplitPayload =
  | { mode: 'EQUAL'; participants: number[] }
  | { mode: 'EXACT'; shares: { member: number; amount: string }[] }
  | { mode: 'ITEMIZED'; 
      items: { 
        name: string; amount: string; participants: { 
          member: number; weight?: number }[] }[]; 
        tax: string; service: string };

export interface GroupExpenseWrite {
  amount: string;
  currency?: string;
  date: string;
  description: string;
  category?: string | null;
  payer: number;
  split: SplitPayload;
}

export interface Settlement {
  id: number;
  group: number;
  from_member: number;
  to_member: number;
  amount: string;
  currency: string;
  date: string;
  note: string;
  logged_by: number;
  created_at: string;
}

// one suggested payment that would settle the group (per currency)
export interface Transfer {
  from_member: number;
  to_member: number;
  currency: string;
  amount: string;
}

// one currency line of a member's net balance; amount is a decimal
// string, positive = owed to the member, negative = owed by them
export interface CurrencyBalance {
  currency: string;
  amount: string;
}

// one row of GET groups/<gid>/balances/: every member of the group
// (any status, ghosts included), sorted by member id; a member with no
// activity gets an empty balances list. Currencies are sorted by code,
// never combined
export interface MemberBalance {
  member: number;
  name: string;
  balances: CurrencyBalance[];
}

// ---------------------------------------------------------------------------
// schemas
// ---------------------------------------------------------------------------

export const createGroupSchema = z.object({
  name: z.string().min(1, 'Please enter a group name').max(100),
  currency: z.string().min(1, 'Please pick a default currency'),
});

export type CreateGroupForm = z.infer<typeof createGroupSchema>;

export const inviteMemberSchema = z.object({
  email: z.string().email('Please enter a valid email address'),
});

export type InviteMemberForm = z.infer<typeof inviteMemberSchema>;

export const addGhostMemberSchema = z.object({
  display_name: z.string().min(1, 'Please enter a display name').max(100),
});

export type AddGhostMemberForm = z.infer<typeof addGhostMemberSchema>;

// the amount may use a comma decimal ("18,50"): normalized to a dot
// string on submit, which is what the backend's Decimal expects
export const settleUpSchema = z.object({
  amount: z.string().min(1, 'Please enter an amount').refine(
    value => Number(value.replace(',', '.')) > 0,
    'Please enter an amount greater than 0',
  ),
  currency: z.string().min(1, 'Please pick a currency'),
});

export type SettleUpForm = z.infer<typeof settleUpSchema>;

// "18,50" -> "18.50"; leaves dot strings untouched
export function normalizeDecimal(value: string): string {
  return value.replace(',', '.');
}

// ---------------------------------------------------------------------------
// API functions
// ---------------------------------------------------------------------------

// Groups

export function getGroups(): Promise<ExpenseGroup[]> {
  return axiosInstance.get(`/api/split/groups/`)
    .then(response => {
      const res = response['data'];
      return res.results ?? res;
    })
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function getGroup(id: number): Promise<ExpenseGroup> {
  return axiosInstance.get(`/api/split/groups/${id}`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function createGroup(data: CreateGroupForm): Promise<ExpenseGroup> {
  return axiosInstance.post(`/api/split/groups/`, data)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// Expenses

export function getGroupExpenses(groupId: number): Promise<GroupExpense[]> {
  return axiosInstance.get(`/api/split/groups/${groupId}/expenses/`)
    .then(response => {
      const res = response['data'];
      return res.results ?? res;
    })
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function getGroupExpense(groupId: number, id: number): Promise<GroupExpense> {
  return axiosInstance.get(`/api/split/groups/${groupId}/expenses/${id}`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function createGroupExpense(groupId: number, data: GroupExpenseWrite): Promise<GroupExpense> {
  return axiosInstance.post(`/api/split/groups/${groupId}/expenses/`, data)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function updateGroupExpense(groupId: number, id: number, data: Partial<GroupExpenseWrite>): Promise<GroupExpense> {
  return axiosInstance.patch(`/api/split/groups/${groupId}/expenses/${id}`, data)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function deleteGroupExpense(groupId: number, id: number): Promise<boolean> {
  return axiosInstance.delete(`/api/split/groups/${groupId}/expenses/${id}`)
    .then(response => response.status === 204)
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// Balances & settlements

// every member's net balance, per currency, one row per member
export function getGroupBalances(groupId: number): Promise<MemberBalance[]> {
  return axiosInstance.get(`/api/split/groups/${groupId}/balances/`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// suggested payments that zero the group, greedy largest-first,
// currencies settled independently; [] when already settled.
// amounts are what to pay, never balance deltas
export function getSettleUp(groupId: number): Promise<Transfer[]> {
  return axiosInstance.get(`/api/split/groups/${groupId}/settle-up/`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function getSettlements(groupId: number): Promise<Settlement[]> {
  return axiosInstance.get(`/api/split/groups/${groupId}/settlements/`)
    .then(response => {
      const res = response['data'];
      return res.results ?? res;
    })
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function createSettlement(groupId: number, data: {
  from_member: number;
  to_member: number;
  amount: string;
  currency: string;
  date: string;
  note?: string;
}): Promise<Settlement> {
  return axiosInstance.post(`/api/split/groups/${groupId}/settlements/`, data)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// Receipt image

// upload a receipt image for an expense (jpg/jpeg/png/webp, max 8 MB)
export function uploadReceipt(groupId: number, expenseId: number, file: File): Promise<boolean> {
  const form = new FormData();
  form.append('file', file);
  return axiosInstance.post(`/api/split/groups/${groupId}/expenses/${expenseId}/receipt`, form)
    .then(response => response.status === 201)
    .catch(error => {
      console.error(error);
      throw error;
    });
}

export function deleteReceipt(groupId: number, expenseId: number): Promise<boolean> {
  return axiosInstance.delete(`/api/split/groups/${groupId}/expenses/${expenseId}/receipt`)
    .then(response => response.status === 204)
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// fetch the receipt image as a blob URL for <img src>
export async function getReceiptUrl(groupId: number, expenseId: number): Promise<string> {
  const response = await axiosInstance.get(
    `/api/split/groups/${groupId}/expenses/${expenseId}/receipt`,
    { responseType: 'blob' },
  );
  return URL.createObjectURL(response['data']);
}

// read the stored receipt with the vision model; returns the itemized
// prefill {items, tax, service, total}. Nothing is saved
export function readReceipt(groupId: number, expenseId: number): Promise<{
  items: { name: string; amount: string }[];
  tax: string | null;
  service: string | null;
  total: string;
}> {
  return axiosInstance.post(`/api/split/groups/${groupId}/expenses/${expenseId}/receipt/read`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// Ghost member & invite member/leave

export function addGhostMember(groupId: number, displayName: string): Promise<GroupMember> {
  return axiosInstance.post(`/api/split/groups/${groupId}/members/`, { display_name: displayName })
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// TODO(backend): no list endpoint yet, pending invites cannot be shown.
export function inviteMember(groupId: number, email: string): Promise<{ token: string; expires_at: string }> {
  return axiosInstance.post(`/api/split/groups/${groupId}/invites/`, { email })
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}
// POST groups/<gid>/leave/ 
// if any per-currency balance is non zero will be  blocked with 
// a 400 carrying {detail, balances}.
// the caller reads those balances off error.response.data
export function leaveGroup(groupId: number): Promise<boolean> {
  return axiosInstance.post(`/api/split/groups/${groupId}/leave/`)
    .then(response => response.status === 204)
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// POST invites/<token>/accept
// 404 unknown token, 410 used or expired;
// success returns {group: <id>} for the redirect
export function acceptInvite(token: string): Promise<{ group: number }> {
  return axiosInstance.post(`/api/split/invites/${token}/accept/`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// ---------------------------------------------------------------------------
// Ghost view snapshot (public, token is the credential)
// ---------------------------------------------------------------------------

// GET /split/view/<token>/: the whole group, read-only. 
// viewer is the ghost's GroupMember id, so the UI can mark "you" 
// without a session.
// balances here is group_balances() raw, i.e. a dict with the shape:
// {member_id: {currency: amount}}, different from the named rows 
// for the logged-in members.
// a member with no activity still has a key, with an empty dict
export interface GhostSnapshot {
  viewer: number;
  group: ExpenseGroup;
  expenses: GroupExpense[];
  settlements: Settlement[];
  balances: Record<string, Record<string, string>>;
  transfers: Transfer[];
}

export function getGhostView(token: string): Promise<GhostSnapshot> {
  return axiosInstance.get(`/api/split/view/${token}/`)
    .then(response => response['data'])
    .catch(error => {
      console.error(error);
      throw error;
    });
}

// snapshot balances dict -> the balancesByMember shape the group
// detail components take (CurrencyBalance[] keyed by member id)
export function snapshotBalances(
  balances: GhostSnapshot['balances'],
): Record<number, CurrencyBalance[]> {
  return Object.fromEntries(
    Object.entries(balances).map(([memberId, byCurrency]) => [
      Number(memberId),
      Object.entries(byCurrency).map(([currency, amount]) => ({ currency, amount })),
    ]),
  );
}
