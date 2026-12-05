"""Discount codes: percentage or fixed amount, with an expiry date and a minimum order."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from billing.money import percent_of


class DiscountError(ValueError):
    pass


@dataclass(frozen=True)
class Discount:
    code: str
    percent: Decimal | None = None
    fixed_cents: int | None = None
    expires: date | None = None
    min_order_cents: int = 0
    max_uses: int | None = None
    used: int = 0


def is_valid(d: Discount, subtotal_cents: int, today: date) -> bool:
    if d.expires is not None and today > d.expires:
        return False
    if subtotal_cents < d.min_order_cents:
        return False
    if d.max_uses is not None and d.used >= d.max_uses:
        return False
    return True


def discount_amount(d: Discount, subtotal_cents: int, today: date) -> int:
    """How much the code takes off this subtotal. Never more than the subtotal."""
    if not is_valid(d, subtotal_cents, today):
        raise DiscountError(f"code {d.code} cannot be used for this order")
    if d.percent is not None:
        if not Decimal(0) < d.percent <= Decimal(100):
            raise DiscountError("percent must be in (0, 100]")
        amount = percent_of(subtotal_cents, d.percent)
    elif d.fixed_cents is not None:
        amount = d.fixed_cents
    else:
        raise DiscountError("discount has no value")
    return min(amount, subtotal_cents)
