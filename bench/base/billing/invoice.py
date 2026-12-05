"""Invoices: line items, discount, tax, and the amount due after payments."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from billing.discounts import Discount, discount_amount
from billing.money import percent_of


@dataclass
class Line:
    description: str
    unit_cents: int
    quantity: int = 1

    @property
    def total(self) -> int:
        return self.unit_cents * self.quantity


@dataclass
class Invoice:
    number: str
    customer_id: int
    issued: date
    lines: list[Line] = field(default_factory=list)
    tax_percent: Decimal = Decimal("0")
    discount: Discount | None = None
    payments: list[int] = field(default_factory=list)
    terms_days: int = 30

    def add_line(self, description: str, unit_cents: int, quantity: int = 1) -> None:
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        if unit_cents < 0:
            raise ValueError("unit price cannot be negative")
        self.lines.append(Line(description, unit_cents, quantity))

    @property
    def subtotal(self) -> int:
        return sum(line.total for line in self.lines)

    @property
    def discount_cents(self) -> int:
        if self.discount is None:
            return 0
        return discount_amount(self.discount, self.subtotal, self.issued)

    @property
    def tax_cents(self) -> int:
        # tax is charged on the discounted amount
        return percent_of(self.subtotal - self.discount_cents, self.tax_percent)

    @property
    def total(self) -> int:
        return self.subtotal - self.discount_cents + self.tax_cents

    @property
    def paid(self) -> int:
        return sum(self.payments)

    @property
    def balance(self) -> int:
        return self.total - self.paid

    @property
    def due_date(self) -> date:
        return self.issued + timedelta(days=self.terms_days)

    def is_overdue(self, today: date) -> bool:
        return self.balance > 0 and today > self.due_date

    def record_payment(self, cents: int) -> None:
        if cents <= 0:
            raise ValueError("payment must be positive")
        if cents > self.balance:
            raise ValueError("payment is more than the balance")
        self.payments.append(cents)
