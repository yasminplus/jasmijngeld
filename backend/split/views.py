from django.utils import timezone

from django.db import transaction
from rest_framework import filters
from rest_framework.generics import (
    GenericAPIView, ListCreateAPIView, RetrieveAPIView, RetrieveUpdateDestroyAPIView, get_object_or_404
)
from rest_framework.permissions import IsAuthenticated

from users.permissions import IsEmailVerified
from .models import ExpenseGroup, GroupExpense, GroupExpenseShare, GroupMember, Settlement
from .serializers import ExpenseGroupSerializer, GroupExpenseSerializer, SettlementSerializer
from .services import split_equal


class ExpenseGroupView(GenericAPIView):
    permission_classes = (IsAuthenticated, IsEmailVerified)
    serializer_class = ExpenseGroupSerializer
    lookup_field = "id"

    def get_queryset(self):
        # only groups where the user is an active (real) member; others get a 404
        return ExpenseGroup.objects\
                    .filter(members__user=self.request.user, members__status=GroupMember.Status.ACTIVE)\
                    .prefetch_related('members__user')\
                    .order_by('id')


class ExpenseGroupListCreateView(ExpenseGroupView, ListCreateAPIView):
    filter_backends = [filters.OrderingFilter]
    ordering = ['-created_at']

    @transaction.atomic
    def perform_create(self, serializer):
        group = serializer.save(created_by=self.request.user)
        GroupMember.objects.create(group=group, user=self.request.user)


class ExpenseGroupRetrieveView(ExpenseGroupView, RetrieveAPIView):
    pass


class GroupURLView(GenericAPIView):
    """
    base for views scoped to one group via the group_id URL kwarg
    (expense and settlement endpoints). get_group carries the one
    visibility rule shared by all of them: active member of the
    group, else 404.
    """
    permission_classes = (IsAuthenticated, IsEmailVerified)

    def get_group(self):
        """
        helper method for views that need to access the group.
        returns the group from the group_id URL kwarg,
        and raises a 404 if the user isn't an active member
        """
        # same visibility rule as ExpenseGroupView: active member, else 404
        return get_object_or_404(
            ExpenseGroup.objects.filter(
                members__user=self.request.user,
                members__status=GroupMember.Status.ACTIVE),
            id=self.kwargs['group_id'])

    def get_serializer_context(self):
        # the serializer needs the group to validate member fields belong to it
        context = super().get_serializer_context()
        context['group'] = self.get_group()
        return context


class GroupExpenseView(GroupURLView):
    serializer_class = GroupExpenseSerializer
    lookup_field = "id"

    def get_queryset(self):
        return GroupExpense.objects.filter\
            (group=self.get_group(),
             deleted_at__isnull=True)

    def generate_shares(self, expense, participants):
        """
        split the expense amount equally across participants and write
        the GroupExpenseShare rows. Shared by expense create and edit
        """
        members = sorted(participants, key=lambda m: m.id)
        shares = split_equal(expense.amount, len(members))
        GroupExpenseShare.objects.bulk_create(
            GroupExpenseShare(expense=expense, member=member, share=share)
            for member, share in zip(members, shares))


class GroupExpenseListCreateView(GroupExpenseView, ListCreateAPIView):
    filter_backends = [filters.OrderingFilter]
    ordering = ['-date', '-created_at']

    @transaction.atomic
    def perform_create(self, serializer):
        """
        atomic because the expense and its shares must be created together.
        If creating the shares fails, the expense is rolled back too,
        so we never keep an expense without shares.
        """
        group = self.get_group()
        # at this point, the expense is already validated because 
        # create() calls is_valid() before perform_create.
        # we pop because participants isn't a GroupExpense field,
        # thus save() would complain (i.e. raise a TypeError)
        participants = serializer.validated_data.pop('participants')
        expense = serializer.save(group=group, logged_by=self.request.user)
        self.generate_shares(expense, participants)


class GroupExpenseRetrieveUpdateDeleteView(GroupExpenseView, RetrieveUpdateDestroyAPIView):
    """
    retrieve, edit (PATCH/PUT) and soft-delete one expense of the group.
    Visibility rule unchanged from the base view: active member, else 404,
    so the "any member can edit" rule comes from get_queryset for free,
    including the rejection of edits to soft-deleted expenses.
    """

    @transaction.atomic
    def perform_update(self, serializer):
        """
        atomic for the same reason as create: the expense and its
        regenerated shares change together or not at all.

        Shares are always regenerated from scratch: delete every row of
        this expense, then generate_shares() the new split. Never update
        share rows in place — an edited participants list must not leave
        orphans behind. logged_by stays the original creator; an edit
        doesn't re-log the expense.
        """
        participants = serializer.validated_data.pop('participants', None)
        if participants is None:
            # PATCH: keep the current participants, re-split the new amount
            participants = [share.member for share in serializer.instance.shares.all()]
        # update the expense
        expense = serializer.save()
        # delete the old shares
        expense.shares.all().delete()
        # regenerate the shares
        self.generate_shares(expense, participants)

    def perform_destroy(self, instance):
        """
        soft delete:
        set deleted_at (timezone.now()), keep the row and its shares.
        Everything downstream already filters on deleted_at
        (list view, group_balances, who_owes_whom). 
        Leaving the shares in place keeps the delete reversible. 
        Return 204 like a normal destroy.
        """
        instance.deleted_at = timezone.now()
        instance.save(update_fields=['deleted_at'])


class SettlementListCreateView(GroupURLView, ListCreateAPIView):
    """
    list a group's settlements and record a payment between two of its
    members. Visibility comes from GroupURLView's get_group, and
    from_member/to_member are GroupMemberFields, so they must be active
    members of this group, validated for free.
    """
    serializer_class = SettlementSerializer

    def get_queryset(self):
        return Settlement.objects.filter(
            group=self.get_group(), deleted_at__isnull=True)\
            .order_by('-date', '-created_at')

    def perform_create(self, serializer):
        group = self.get_group()
        serializer.save(
            group=group, logged_by=self.request.user,
            currency=serializer.validated_data.get('currency') or group.currency)
