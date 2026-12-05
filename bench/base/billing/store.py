"""Invoice storage in SQLite."""
import json
import sqlite3
from contextlib import closing
from datetime import date

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS invoices (
    number TEXT PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
    issued TEXT NOT NULL, total_cents INTEGER NOT NULL, balance_cents INTEGER NOT NULL, data TEXT NOT NULL
);
"""


def connect(path: str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def add_customer(conn: sqlite3.Connection, name: str, email: str) -> int:
    with conn:
        cur = conn.execute("INSERT INTO customers (name, email) VALUES (?, ?)", (name, email.strip().lower()))
    return cur.lastrowid


def find_customer_by_email(conn: sqlite3.Connection, email: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM customers WHERE email = ?", (email.strip().lower(),)).fetchone()


def save_invoice(conn: sqlite3.Connection, inv) -> None:
    data = json.dumps({"lines": [[l.description, l.unit_cents, l.quantity] for l in inv.lines]})
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO invoices VALUES (?, ?, ?, ?, ?, ?)",
            (inv.number, inv.customer_id, inv.issued.isoformat(), inv.total, inv.balance, data),
        )


def unpaid_invoices(conn: sqlite3.Connection, customer_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM invoices WHERE customer_id = ? AND balance_cents > 0 ORDER BY issued",
        (customer_id,),
    ).fetchall()


def overdue_report(conn: sqlite3.Connection, today: date, terms_days: int = 30) -> list[dict]:
    rows = conn.execute("SELECT number, customer_id, issued, balance_cents FROM invoices WHERE balance_cents > 0")
    out = []
    for r in rows:
        days = (today - date.fromisoformat(r["issued"])).days - terms_days
        if days > 0:
            out.append({"number": r["number"], "customer_id": r["customer_id"], "days_overdue": days,
                        "balance_cents": r["balance_cents"]})
    return sorted(out, key=lambda x: x["days_overdue"], reverse=True)


def export_csv(conn: sqlite3.Connection, path: str) -> int:
    rows = conn.execute("SELECT number, customer_id, issued, total_cents, balance_cents FROM invoices").fetchall()
    with closing(open(path, "w", encoding="utf-8")) as f:
        f.write("number,customer_id,issued,total_cents,balance_cents\n")
        for r in rows:
            f.write(",".join(str(r[k]) for k in r.keys()) + "\n")
    return len(rows)
