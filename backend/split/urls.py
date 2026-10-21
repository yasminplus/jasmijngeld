from django.urls import path

from .views import ExpenseGroupListCreateView, ExpenseGroupRetrieveView, GroupExpenseListCreateView

app_name = 'split'

urlpatterns = [
    path("groups/", ExpenseGroupListCreateView.as_view(), name="group-listcreate"),
    path("groups/<int:id>", ExpenseGroupRetrieveView.as_view(), name="group-retrieve"),
    path("groups/<int:group_id>/expenses/", GroupExpenseListCreateView.as_view(), name="expense-listcreate"),
    # TODO (edit/soft-delete): path("groups/<int:group_id>/expenses/<int:id>", ..., name="expense-retrieveupdatedelete"),
]
