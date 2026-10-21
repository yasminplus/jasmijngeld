from decimal import Decimal
from typing import List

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