from django.conf import settings
from django.db import models
from django.db.models import Q

from expenses.models import ExpenseCategory
from users.models import User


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
    group = models.ForeignKey(ExpenseGroup, on_delete=models.PROTECT, related_name="expenses")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, choices=settings.CURRENCIES)  # defaults to group currency
    date = models.DateField()
    description = models.TextField(max_length=100)
    category = models.ForeignKey(ExpenseCategory, null=True, blank=True, on_delete=models.PROTECT)
    payer = models.ForeignKey(GroupMember, on_delete=models.PROTECT, related_name="paid_expenses")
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
        constraints = [
            models.UniqueConstraint(fields=['expense', 'member'], name='unique_expense_member_share'),
        ]

    def __str__(self):
        return f'{self.member}: {self.share}'
