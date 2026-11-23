from django.urls import path

from .views import (
    AcceptInvitationView, ExpenseGroupListCreateView, ExpenseGroupRetrieveView, 
    GhostGroupView, GhostMemberCreateView, GroupBalancesView, GroupExpenseListCreateView,
    GroupExpenseRetrieveUpdateDeleteView, GroupInviteView, GroupLeaveView,
    ReceiptReadView, ReceiptView, SettlementListCreateView, SettleUpView, ViewTokenGenerateView
)

app_name = 'split'

urlpatterns = [
    path("groups/", ExpenseGroupListCreateView.as_view(), name="group-listcreate"),
    path("groups/<int:id>", ExpenseGroupRetrieveView.as_view(), name="group-retrieve"),
    path("groups/<int:group_id>/expenses/", GroupExpenseListCreateView.as_view(), name="expense-listcreate"),
    path("groups/<int:group_id>/expenses/<int:id>",
         GroupExpenseRetrieveUpdateDeleteView.as_view(), name="expense-retrieveupdatedelete"),
    path("groups/<int:group_id>/expenses/<int:id>/receipt",
         ReceiptView.as_view(), name="expense-receipt"),
    path("groups/<int:group_id>/expenses/<int:id>/receipt/read",
         ReceiptReadView.as_view(), name="expense-receipt-read"),
    path("groups/<int:group_id>/settlements/", SettlementListCreateView.as_view(), name="settlement-listcreate"),
    path("groups/<int:group_id>/balances/", GroupBalancesView.as_view(), name="group-balances"),
    path("groups/<int:group_id>/settle-up/", SettleUpView.as_view(), name="group-settle-up"),
    path("groups/<int:group_id>/invites/", GroupInviteView.as_view(), name="group-invite"),
    path("groups/<int:group_id>/leave/", GroupLeaveView.as_view(), name="group-leave"),
    path("groups/<int:group_id>/members/", GhostMemberCreateView.as_view(), name="ghost-member-create"),
    path("groups/<int:group_id>/members/<int:member_id>/view-token/",
         ViewTokenGenerateView.as_view(), name="view-token-generate"),
    path("view/<str:token>/", GhostGroupView.as_view(), name="ghost-view"),
    path("invites/<str:token>/accept/", AcceptInvitationView.as_view(), name="accept-invitation"),
]
