"""The base project's own test suite. Like most real suites it covers the main paths, not every edge."""
from datetime import date
from decimal import Decimal

import pytest

from billing import api, store
from billing.discounts import Discount, DiscountError, discount_amount
from billing.invoice import Invoice
from billing.money import fmt, split_evenly, to_cents


def test_to_cents_and_format():
    assert to_cents("19.99") == 1999
    assert to_cents("0.005") == 1
    assert fmt(1999) == "19.99 USD"
    assert fmt(-5) == "-0.05 USD"


def test_split_adds_up():
    shares = split_evenly(1000, 3)
    assert sum(shares) == 1000 and shares == [334, 333, 333]


def test_invoice_totals_with_discount_and_tax():
    inv = Invoice("A-1", 1, date(2026, 1, 10), tax_percent=Decimal("10"),
                  discount=Discount("TEN", percent=Decimal("10")))
    inv.add_line("Plan", 5000, 2)
    assert inv.subtotal == 10000
    assert inv.discount_cents == 1000
    assert inv.tax_cents == 900
    assert inv.total == 9900


def test_payment_and_balance():
    inv = Invoice("A-2", 1, date(2026, 1, 10))
    inv.add_line("Plan", 3000)
    inv.record_payment(1000)
    assert inv.balance == 2000
    with pytest.raises(ValueError):
        inv.record_payment(5000)


def test_expired_discount_rejected():
    d = Discount("OLD", fixed_cents=500, expires=date(2025, 12, 31))
    with pytest.raises(DiscountError):
        discount_amount(d, 10000, date(2026, 1, 1))


def test_fixed_discount_never_exceeds_subtotal():
    assert discount_amount(Discount("BIG", fixed_cents=5000), 3000, date(2026, 1, 1)) == 3000


def test_store_roundtrip_and_overdue():
    conn = store.connect()
    cid = store.add_customer(conn, "Asha", "Asha@Example.com ")
    assert store.find_customer_by_email(conn, "asha@example.com")["id"] == cid
    inv = Invoice("A-3", cid, date(2026, 1, 1))
    inv.add_line("Plan", 2500)
    store.save_invoice(conn, inv)
    assert len(store.unpaid_invoices(conn, cid)) == 1
    report = store.overdue_report(conn, date(2026, 3, 1))
    assert report[0]["number"] == "A-3" and report[0]["days_overdue"] == 29


def test_customer_cannot_see_others_invoices():
    conn = store.connect()
    with pytest.raises(api.Forbidden):
        api.get_invoices(conn, api.Request(user_id=1), customer_id=2)


def test_paginate():
    page = api.paginate(list(range(45)), 3)
    assert page["items"] == list(range(40, 45)) and page["pages"] == 3 and not page["has_next"]
