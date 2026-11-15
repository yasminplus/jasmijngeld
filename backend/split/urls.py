from django.urls import path

from .views import (
    ExpenseGroupListCreateView, ExpenseGroupRetrieveView, GhostMemberCreateView,
    GroupExpenseListCreateView, GroupExpenseRetrieveUpdateDeleteView,
    SettlementListCreateView
)

app_name = 'split'

urlpatterns = [
    path("groups/", ExpenseGroupListCreateView.as_view(), name="group-listcreate"),
    path("groups/<int:id>", ExpenseGroupRetrieveView.as_view(), name="group-retrieve"),
    path("groups/<int:group_id>/expenses/", GroupExpenseListCreateView.as_view(), name="expense-listcreate"),
    path("groups/<int:group_id>/expenses/<int:id>",
         GroupExpenseRetrieveUpdateDeleteView.as_view(), name="expense-retrieveupdatedelete"),
    path("groups/<int:group_id>/settlements/", SettlementListCreateView.as_view(), name="settlement-listcreate"),
    path("groups/<int:group_id>/members/", GhostMemberCreateView.as_view(), name="ghost-member-create"),
]
