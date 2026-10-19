from django.contrib import admin

from .models import ExpenseGroup, GroupMember, GroupExpense, GroupExpenseShare

# Register your models here.
# GroupMember is registered so members can be added from admin until invites exist (step 11)
admin.site.register(ExpenseGroup)
admin.site.register(GroupMember)
admin.site.register(GroupExpense)
admin.site.register(GroupExpenseShare)
