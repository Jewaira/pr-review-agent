"""Money amounts as integer cents, so totals never drift."""
from decimal import ROUND_HALF_UP, Decimal


def to_cents(amount: str | int | Decimal) -> int:
    """Parse an amount like "19.99" into cents. Rounds half up to the nearest cent."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(value * 100)


def fmt(cents: int, currency: str = "USD") -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d} {currency}"


def split_evenly(cents: int, parts: int) -> list[int]:
    """Split an amount into `parts` shares that add up exactly; the first shares get the extra cents."""
    if parts <= 0:
        raise ValueError("parts must be positive")
    base, extra = divmod(cents, parts)
    return [base + 1 if i < extra else base for i in range(parts)]


def percent_of(cents: int, percent: Decimal) -> int:
    """percent% of an amount, rounded half up to the cent."""
    value = (Decimal(cents) * percent / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(value)
