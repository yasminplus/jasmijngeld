from django.db import transaction
from rest_framework import filters
from rest_framework.generics import GenericAPIView, ListCreateAPIView, RetrieveAPIView
from rest_framework.permissions import IsAuthenticated

from users.permissions import IsEmailVerified
from .models import ExpenseGroup, GroupMember
from .serializers import ExpenseGroupSerializer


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
