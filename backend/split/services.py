from collections import defaultdict
from decimal import Decimal
from typing import Dict, List

from django.db.models import Q
from django.db.models.aggregates import Sum

from .models import ExpenseGroup, GroupExpenseShare

def split_equal(amount: Decimal, num_people: int) -> List[Decimal]:
    """
    Split an amount equally among num_people, in cents.

    Returns num_people shares that add up exactly to the amount.
    If the amount doesn't divide evenly, the leftover cents go one each 
    to the first shares in the list, thus the biggestband smallest share 
    differ by at most 0.01. The caller decides who gets the extra cent 
    through the order it pairs the shares with people.

    Raises ValueError if num_people < 1, or if the amount isn't a positive,
    finite number with at most two decimal places.
    """
    if num_people < 1:
        raise ValueError("Number of people must be at least 1.")
    # is_finite first: NaN raises InvalidOperation on comparison, Infinity passes `> 0`
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Amount must be a positive number.")
    # compares by value, so Decimal('10.000') is fine but Decimal('10.005') is not
    if amount != amount.quantize(Decimal('0.01')):
        raise ValueError("Amount must have at most two decimal places.")
    cents = amount * 100
    q, r = divmod(cents, num_people)

    shares = [Decimal(q + 1) / 100] * int(r)
    shares.extend([Decimal(q) / 100] * (num_people - int(r)))
    return shares


def group_balances(group: ExpenseGroup) -> Dict[int, Dict[str, Decimal]]:
    """
    Returns net balance per member and currency for one group:
    balance[member_id][currency] = Σ(amounts paid) - Σ(shares owed).

    Positive balance: the member is owed money. Negative: owes.
    Currencies are never combined into one number, because a group can hold
    expenses in several currencies. Thus the inner dict can have several keys.

    Contract:
    - every member of the group appears as a key, any status, even a
      member with no expenses at all (their inner dict is then empty)
    - a currency only appears if a member paid or owed in it
    - soft-deleted expenses (deleted_at set) aren't considered
    - invariant: per currency, the balances across members sum to 0,
      since every expense is paid by one member and fully split among
      members of the same group

    Settlements (plan step 7) will slot in as two more terms under this
    same grouping (+ Σ sent, - Σ received) — keep the shape friendly to that.
    """
    # initialize the dict for each member, 
    # so a member with no expenses still gets a key
    balances = {
        member_id: defaultdict(Decimal) # inner dict defaults to Decimal('0')
        for member_id in group.members.values_list('id', flat=True)
    }

    expenses = group.expenses.filter(deleted_at__isnull=True)

    # + Σ paid: one query, grouped by (member, currency) in SQL
    paid = (
        expenses
        .values('payer_id', 'currency')
        .annotate(total=Sum('amount'))
    )

    # - Σ owed: separate query over the shares, same grouping
    owed = (
        GroupExpenseShare.objects
        .filter(expense__in=expenses)
        .values('member_id', 'expense__currency')
        .annotate(total=Sum('share'))
    )

    for row in paid:
        balances[row['payer_id']][row['currency']] += row['total']

    for row in owed:
        balances[row['member_id']][row['expense__currency']] -= row['total']
    
    # in the end, e.g.: { 7: { 'IDR': 50000, 'EUR': 10 } }

    return { member_id: dict(inner) for member_id, inner in balances.items() }
