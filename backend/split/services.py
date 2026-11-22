import base64
import json
import mimetypes

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Dict, List, NamedTuple, Optional, Tuple

from django.db.models import Q
from django.db.models.aggregates import Sum
from openai import OpenAI

from .models import ExpenseGroup, GroupExpenseShare

def split_equal(amount: Decimal, num_people: int) -> List[Decimal]:
    """
    Split an amount equally among num_people, to the cent.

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


def split_weighted(amount: Decimal, weights: List[Decimal]) -> List[Decimal]:
    """
    Split an amount across members proportionally to weights, to the cent.

    Built to calculate tax and services for itemized expenses, 
    but can be used for any proportional split. 
    weights can be two things: 1) it can be a list of each member's subtotal, 
    and the tax/service is split proportionally to those subtotals, or
    2) it can be relative magnitudes, e.g. [1, 2, 3] means the first member 
    pays 1/6 of the total

    e.g. split_weighted(90, [20, 25, 45]) -> [20, 25, 45]
         (the weights sum to 90, so each share is exactly its weight)
         split_weighted(1, [1, 2])       -> [0.33, 0.67]
         (exact slices aren't cents; the leftover cent goes to
         the larger fractional remainder)

    Returns len(weights) shares that add up exactly to the amount.
    The exact slice, amount * weight / total_weight, usually isn't a
    whole number of cents, so each member's share is rounded, never
    by more than one cent. e.g. 100.00 over [1, 1, 1] gives
    33.34 / 33.33 / 33.33, where everyone's exact slice is 33.333...
    Leftover cents go one each to the largest fractional remainders, 
    ties broken by list position (pass members sorted by id, as 
    everywhere else). A zero-weight member keeps its position and
    gets Decimal('0').

    split_equal(amount, n) is the special case split_weighted(amount, [1]*n).

    Raises ValueError if the amount isn't a positive finite number with
    at most two decimal places, if any weight isn't finite and
    non-negative, if there are no weights, or if all weights are zero
    (nothing to be proportional to). Weights aren't money: no
    two-decimal-place rule on them.
    """
    if len(weights) < 1:
        raise ValueError("At least one weight is required.")
    # is_finite first, same reason as the amount: NaN raises InvalidOperation
    # on comparison, and Infinity would blow up later inside Fraction()
    if any(not w.is_finite() or w < 0 for w in weights):
        raise ValueError("Weights must be finite and non-negative.")
    total_weight = sum(weights)
    if total_weight == 0:
        raise ValueError("Weights must sum to a positive number.")

    if not amount.is_finite() or amount <= 0:
        raise ValueError("Amount must be a positive number.")
    if amount != amount.quantize(Decimal('0.01')):
        raise ValueError("Amount must have at most two decimal places.")

    cents = int(amount * 100)
    # floor buat nyimpen hasil pembagian yg rounded-down,
    # remainder buat nyimpen sisa pembagian yg ga bisa dibagi rata
    floors, remainders = [], []
    for w in weights:
        # kita itung pake Fraction supaya ga ada precision loss, 
        # karena Decimal / Decimal jadi Decimal tapi dibulatkan ke 28 digit
        # signifikan (context precision), jadi hasilnya approximate
        exact = Fraction(cents) * Fraction(w) / Fraction(total_weight)
        floors.append(exact.numerator // exact.denominator)
        remainders.append(exact - floors[-1])

    leftover = cents - sum(floors)
    # range(len(weights)), i.e. 0,1,..n -1 karena kita mau sort indexnya, 
    # bukan value. remainders kita pake buat basis sorting-nya, 
    # jadi yg punya remainders paling besar dapat sisa pembagian duluan. 
    # kalau seri, pakai urutan asli (asc)
    order = sorted(range(len(weights)), key=lambda i: remainders[i], reverse=True)
    for idx in order[:leftover]:
        floors[idx] += 1

    return [Decimal(c) / 100 for c in floors]


def itemized_shares(items: List[Tuple[Decimal, List[Tuple[int, Decimal]]]],
                    tax: Decimal, service: Decimal) -> Dict[int, Decimal]:
    """
    Per-member shares for one itemized expense.

    items is [(amount, [(member_id, weight), ...]), ...]: each entry is
    one receipt line. weight defaults to 1 when omitted; an item with
    all-equal weights is an equal split, an individual item is the
    one-participant case. Each item splits among its participants
    proportional to weights (via split_weighted), sorted by member id,
    so leftover cents and ties follow the same rule as everywhere
    else. tax and service are distributed proportionally to the
    subtotals, independently of each other.

    Returns {member_id: share} over exactly the item participants,
    summing exactly to Σ items + tax + service; a member with no items
    gets no key (and so no GroupExpenseShare row). Raises ValueError on
    empty items, missing or duplicate participants, item amounts that
    aren't positive with at most two decimal places, tax/service that
    aren't non-negative with at most two decimal places, and invalid
    weights (finite, non-negative, not all zero -- enforced inside
    split_weighted).
    """
    if not items:
        raise ValueError("At least one item is required.")

    # 1. subtotals
    subtotals: Dict[int, Decimal] = defaultdict(Decimal)
    for item_amount, pw_list in items:
        # is_finite first: NaN raises InvalidOperation on comparison,
        # Infinity would pass `> 0` and blow up in split_weighted
        if not item_amount.is_finite() or item_amount <= 0:
            raise ValueError("Item amounts must be positive numbers.")
        if item_amount != item_amount.quantize(Decimal('0.01')):
            raise ValueError("Item amounts must have at most two decimal places.")
        if len(pw_list) < 1:
            raise ValueError("Every item needs at least one participant.")
        if len(pw_list) != len(set(pw[0] for pw in pw_list)):
            raise ValueError("Duplicate participants in an item.")
        pairs = sorted(pw_list)
        shares = split_weighted(item_amount, [Decimal(pw[1]) if len(pw) > 1 else Decimal(1) for pw in pairs])
        for member_id, share in zip([pw[0] for pw in pairs], shares):
            subtotals[member_id] += share

    # 2. tax and service, proportional to the subtotals
    ordered = sorted(subtotals)
    weights = [subtotals[member_id] for member_id in ordered]
    extras: Dict[int, Decimal] = defaultdict(Decimal)
    for component, label in [(tax, "Tax"), (service, "Service")]:
        if not component.is_finite() or component < 0:
            raise ValueError(f"{label} must be a finite, non-negative number.")
        if component != component.quantize(Decimal('0.01')):
            raise ValueError(f"{label} must have at most two decimal places.")
        if component > 0:
            for member_id, share in zip(ordered, split_weighted(component, weights)):
                extras[member_id] += share

    # 3. subtotal + tax share + service share
    return {member_id: subtotals[member_id] + extras[member_id]
            for member_id in ordered}


def group_balances(group: ExpenseGroup) -> Dict[int, Dict[str, Decimal]]:
    """
    Returns net balance per member and currency for one group:
    balance[member_id][currency] = Σ(amounts paid) - Σ(shares owed)
                                 + Σ(settlements sent) - Σ(settlements received).

    Positive balance: the member is owed money. Negative: owes.
    Currencies are never combined into one number, because a group can hold
    expenses and settlements in several currencies. Thus the inner dict
    can have several keys.

    Contract:
    - every member of the group appears as a key, any status, even a
      member with no expenses at all (their inner dict is then empty)
    - a currency only appears if a member paid, owed or settled in it
    - soft-deleted expenses and settlements (deleted_at set) aren't considered
    - invariant: per currency, the balances across members sum to 0,
      since every expense is paid by one member and fully split among
      members of the same group, and every settlement adds to one member
      exactly what it subtracts from another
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

    settlements = group.settlements.filter(deleted_at__isnull=True)
    
    # settlement sent: query Settlement, find from_member_id, currency, sum(amount) grouped by those two
    sent = (
        settlements
        .values('from_member_id', 'currency')
        .annotate(total=Sum('amount'))
    )

    # settlement received: query Settlement, find to_member_id, currency, sum(amount) grouped by those two
    received = (
        settlements
        .values('to_member_id', 'currency')
        .annotate(total=Sum('amount'))
    )

    for row in sent:
        balances[row['from_member_id']][row['currency']] += row['total']

    for row in received:
        balances[row['to_member_id']][row['currency']] -= row['total']

    # in the end, e.g.: { 7: { 'IDR': 50000, 'EUR': 10 } }

    return { member_id: dict(inner) for member_id, inner in balances.items() }


class Transfer(NamedTuple):
    """one suggested payment: from_member owes to_member this amount in currency"""
    from_member: int
    to_member: int
    currency: str
    amount: Decimal


def who_owes_whom(balances: Dict[int, Dict[str, Decimal]]) -> List[Transfer]:
    """
    From the given per-member, per-currency net balances, return a list of
    transfers that settle the group: who pays whom, how much, in which currency.

    Takes the output of group_balances() unchanged.
    For each currency, create two sides: members who owe (negative)
    and members who are owed (positive). They are matched against each other,
    with largest amounts first.

    Contract:
    - currencies are settled independently: an IDR debt never pays an
      EUR credit (cross-currency settlement is out of scope by plan)
    - a transfer only goes from a negative balance to a positive one;
      amount is always positive
    - zero balances (including the kept 0.00 keys) and empty dicts
      produce nothing
    - given group_balances' per-currency Σ=0 invariant: after executing
      every transfer, every balance is exactly 0, and per currency the
      transferred total equals Σ|negative balances|, never exceeding it
    - greedy largest-first: each side is matched from the front, largest
      debt against largest credit; a partially settled head stays at the
      front until exhausted. The transfer count is small but not guaranteed
      to be the minimum possible
    - deterministic: currencies in sorted order, each side sorted once by
      initial amount descending, with ties by member id ascending.
      Thus input dict order never leaks into the result
    """
    currencies = defaultdict(lambda: { 'creditors': [], 'debtors': [] } )

    for member, inner in balances.items():
        for currency, amount in inner.items():
            if amount > 0:
                currencies[currency]['creditors'].append((member, amount))
            elif amount < 0:
                currencies[currency]['debtors'].append((member, -amount))

    transfers = []

    for currency in sorted(currencies):
        creditors = currencies[currency]['creditors']
        debtors = currencies[currency]['debtors']

        creditors.sort(key=lambda x: (-x[1], x[0]))
        debtors.sort(key=lambda x: (-x[1], x[0]))
        i = j = 0
        while i < len(debtors) and j < len(creditors):
            d_id, d_amount = debtors[i]
            c_id, c_amount = creditors[j]
            transfer_amount = min(d_amount, c_amount)
            transfers.append(Transfer(
                from_member=d_id,
                to_member=c_id,
                currency=currency,
                amount=transfer_amount
            ))
            debt, credit = d_amount - transfer_amount, c_amount - transfer_amount
            if debt == 0:
                i += 1
            else:
                debtors[i] = (d_id, debt)
            if credit == 0:
                j += 1
            else:
                creditors[j] = (c_id, credit)

    return transfers


def _money(value) -> str:
    """2-decimal string from a model-given amount; ValueError when it
    isn't a non-negative finite number"""
    try:
        amount = Decimal(str(value)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"not a valid amount: {value!r}")
    # is_finite first, like split_equal: NaN passes quantize quietly
    # (json.loads accepts the non-standard NaN literal) but raises
    # InvalidOperation on comparison, which is not a ValueError
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"not a valid amount: {value!r}")
    return str(amount)


def read_receipt_with_llm(expense) -> dict:
    """
    Read an expense's stored receipt image with the vision model and
    return the itemized prefill: {'items': [{'name', 'amount'}], 'tax',
    'service', 'total'}. Amounts are 2-decimal strings, tax/service are
    None when the receipt has no such line, and total is recomputed as
    Σ items + tax + service — any total the model states is ignored, so
    the prefill always passes the Σ==amount validator on submit.

    Input: a GroupExpense with a stored receipt. No database writes and
    no participants: assigning who ate what is the user's job.

    Raises openai.OpenAIError on upstream failure; ValueError (or
    json.JSONDecodeError) when the model's output isn't the expected JSON.
    """
    content_type = mimetypes.guess_type(expense.receipt.name)[0] or 'image/jpeg'
    base64_image = base64.b64encode(expense.receipt.read()).decode()

    prompt = f'''
    Read this receipt image and return its line items.
    Return only a valid JSON object. Do not wrap it in markdown code blocks.
    Do not include any explanation.
    The JSON keys:
    items (a list of objects with keys name (string) and amount (number),
    one entry per line on the receipt that has a price),
    tax (number or null), service (number or null).
    tax and service are the receipt's tax and service charge; null when the
    receipt shows none. Never put the subtotal, tax, service or total inside
    items. You cannot know who consumed what: never output participants.
    A line with a quantity (e.g. "2 x Es teh") is one item: the amount is
    the line's total, and the quantity goes into the name (e.g. "Es teh x2").
    Never split such a line into one item per unit.
    '''

    client = OpenAI(
        # the SDK default is 600s per attempt with 2 retries: a hanging
        # upstream would hold this request (and its worker) for minutes.
        # A timeout raises APITimeoutError, which the view already maps
        # to the clean 503. Worst case here: 2 x 30s = 60s, the usual
        # proxy limit.
        timeout=30, max_retries=1)
    response = client.responses.create(
        model="gpt-6-luna",
        input=[{
            "role": "user",
            "content": [
                {"type": "input_text", "text": prompt},
                {"type": "input_image",
                 "image_url": f"data:{content_type};base64,{base64_image}"},
            ],
        }],
    )
    parsed = json.loads(response.output_text)

    if not isinstance(parsed, dict) or not isinstance(parsed.get('items'), list) \
            or not parsed['items']:
        raise ValueError("model output has no items list")
    items = []
    for item in parsed['items']:
        if not isinstance(item, dict) or 'name' not in item or 'amount' not in item:
            raise ValueError(f"malformed item: {item!r}")
        items.append({'name': str(item['name']), 'amount': _money(item['amount'])})

    def optional_money(key) -> Optional[str]:
        value = parsed.get(key)
        return None if value is None else _money(value)

    tax, service = optional_money('tax'), optional_money('service')
    total = sum((Decimal(i['amount']) for i in items), Decimal('0'))
    total += Decimal(tax) if tax is not None else Decimal('0')
    total += Decimal(service) if service is not None else Decimal('0')

    return {'items': items, 'tax': tax, 'service': service, 'total': str(total)}
