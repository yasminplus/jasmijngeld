from django.urls import path

from .views import ExpenseGroupListCreateView, ExpenseGroupRetrieveView

app_name = 'split'

urlpatterns = [
    path("groups/", ExpenseGroupListCreateView.as_view(), name="group-listcreate"),
    path("groups/<int:id>", ExpenseGroupRetrieveView.as_view(), name="group-retrieve"),
]
