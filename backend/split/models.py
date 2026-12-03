from decimal import Decimal
from django.conf import settings
from django.db import models
from django.db.models import F, Q
from uuid import uuid4

from expenses.models import ExpenseCategory
from users.models import User


def receipt_upload_path(instance, filename):
    """
    receipts/group_<id>/expense_<id>/<uuid>.<ext> for an expense receipt:
    everything but the (serializer-validated) extension is minted
    server-side; the client filename never reaches disk.
    """
    ext = filename.rsplit('.', 1)[-1].lower()
    return f'receipts/group_{instance.group_id}/expense_{instance.id}/{uuid4()}.{ext}'


class ExpenseGroup(models.Model):
    name = models.CharField(max_length=100)
    currency = models.CharField(max_length=3, choices=settings.CURRENCIES)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="created_groups")
    created_at = models.DateTimeField(auto_now_add=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.name


class GroupMember(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        LEFT = 'LEFT', 'Left'

    group = models.ForeignKey(ExpenseGroup, on_delete=models.PROTECT, related_name="members")
    # null user = ghost (no account, view-only via token)
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.RESTRICT, related_name="group_memberships")
    display_name = models.CharField(max_length=100, blank=True)  # required for ghosts
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    view_token_hash = models.CharField(max_length=128, unique=True, null=True, blank=True)  # ghost-only
    view_token_created_at = models.DateTimeField(null=True, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['group', 'user'],
                condition=Q(user__isnull=False),
                name='unique_group_user'),
            models.UniqueConstraint(
                fields=['group', 'display_name'],
                condition=Q(user__isnull=True),
                name='unique_group_ghost_display_name'),
            models.CheckConstraint(
                check=Q(user__isnull=False) | ~Q(display_name=''),
                name='member_user_or_display_name'),
        ]

    @property
    def is_ghost(self):
        return self.user_id is None

    def __str__(self):
        return self.display_name or str(self.user)


class GroupExpense(models.Model):
    class SplitMode(models.TextChoices):
        EQUAL = 'EQUAL', 'Equal'
        EXACT = 'EXACT', 'Exact'
        ITEMIZED = 'ITEMIZED', 'Itemized'

    group = models.ForeignKey(ExpenseGroup, on_delete=models.PROTECT, related_name="expenses")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, choices=settings.CURRENCIES)  # defaults to group currency
    date = models.DateField()
    description = models.TextField(max_length=100)
    category = models.ForeignKey(ExpenseCategory, null=True, blank=True, on_delete=models.PROTECT)
    payer = models.ForeignKey(GroupMember, on_delete=models.PROTECT, related_name="paid_expenses")
    # how the shares were derived; stored because edit semantics depend on it
    # (an amount-only PATCH re-splits equally, but must 400 on an exact split)
    split_mode = models.CharField(max_length=10, choices=SplitMode.choices,
                                  default=SplitMode.EQUAL)
    # itemized receipt breakdown; part of amount, not on top of it. Stored so
    # reads can show the receipt and edits can resend it; 0 on other modes
    tax = models.DecimalField(max_digits=14, decimal_places=2,
                              default=Decimal('0.00'))
    service = models.DecimalField(max_digits=14, decimal_places=2,
                                  default=Decimal('0.00'))
    # one receipt image per expense (jpg/jpeg/png/webp, 8 MB cap, enforced
    # by the upload serializer); kept on soft delete and on mode switches
    receipt = models.FileField(null=True, blank=True, upload_to=receipt_upload_path)
    logged_by = models.ForeignKey(User, on_delete=models.RESTRICT, related_name="logged_group_expenses")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if not self.currency:
            self.currency = self.group.currency
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.amount} {self.currency} on {self.date}'


class GroupExpenseShare(models.Model):
    # derived rows, regenerated whenever the expense is edited
    expense = models.ForeignKey(GroupExpense, on_delete=models.CASCADE, related_name="shares")
    member = models.ForeignKey(GroupMember, on_delete=models.PROTECT, related_name="shares")
    share = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ['member_id']
        constraints = [
            models.UniqueConstraint(fields=['expense', 'member'], name='unique_expense_member_share'),
        ]

    def __str__(self):
        return f'{self.member}: {self.share}'


class GroupExpenseItem(models.Model):
    """
    one receipt line on an itemized expense:
    - each item is split equally among its participants (an individual
      item is just an item with a single participant)
    - items are never the source of truth for balances; the compute
      pipeline derives GroupExpenseShare rows from items + tax/service,
      and shares regenerate on edit like every other mode
    """
    expense = models.ForeignKey(GroupExpense, on_delete=models.CASCADE, related_name="items")
    name = models.TextField(max_length=100)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    participants = models.ManyToManyField(GroupMember, related_name="item_participations")

    class Meta:
        ordering = ['id']  # receipt lines read back in entry order
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0),
                name='item_amount_positive'),
        ]

    def __str__(self):
        return f'{self.name}: {self.amount}'


class Settlement(models.Model):
    """
    a recorded payment between two members of one group:
    from_member actually paid to_member this amount in this currency.

    balances-wise it's two terms under the same per-currency grouping
    as expenses: from_member +amount (paying reduces what they owe),
    to_member -amount (receiving reduces what they're owed).
    currency is required. A settlement must state which currency it
    settles, and cross-currency settlement is out of scope by plan.
    """
    group = models.ForeignKey(ExpenseGroup, on_delete=models.PROTECT, related_name="settlements")
    from_member = models.ForeignKey(
        GroupMember, on_delete=models.PROTECT, related_name="sent_settlements")
    to_member = models.ForeignKey(
        GroupMember, on_delete=models.PROTECT, related_name="received_settlements")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, choices=settings.CURRENCIES)
    date = models.DateField()
    note = models.TextField(max_length=100, blank=True)
    logged_by = models.ForeignKey(User, on_delete=models.RESTRICT, related_name="logged_settlements")
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # paying yourself is a no-op, not a settlement
            models.CheckConstraint(
                check=~Q(from_member=F('to_member')), name='settlement_members_differ'),
            models.CheckConstraint(check=Q(amount__gt=0), 
                name='settlement_amount_positive'),
        ]

    def __str__(self):
        return f'{self.from_member} -> {self.to_member}: {self.amount} {self.currency}'


class GroupInvite(models.Model):
    """
    an invitation to join one group as a real member.

    The link is the whole credential: no email binding on accept —
    whoever holds a pending, unexpired token and passes the auth
    gates joins. Single-use: accepted_at set means consumed;
    rotation leaves at most one working token per pending invite.
    """
    group = models.ForeignKey(ExpenseGroup, on_delete=models.PROTECT, related_name="invites")
    email = models.EmailField()  # delivery address for the mail, nothing more
    token_hash = models.CharField(max_length=128, unique=True)
    invited_by = models.ForeignKey(User, on_delete=models.RESTRICT, related_name="sent_invites")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # one row to rotate per (group, email): re-inviting a pending
            # email reuses it; a new row only fits after the previous
            # was accepted
            models.UniqueConstraint(
                fields=['group', 'email'],
                condition=Q(accepted_at__isnull=True),
                name='unique_group_email_pending'),
        ]

    @property
    def is_pending(self):
        return self.accepted_at is None

    def __str__(self):
        return f'{self.group}: {self.email}'
