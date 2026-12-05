"""Benchmark pull requests against the small invoicing library in bench/base.

Each case is a realistic PR (title, description, edits). Buggy PRs plant one known defect; the ground truth
says which file and which code it is in. Clean PRs are correct changes (refactors, docs, small features) and
measure false alarms. The PR descriptions are written the way an author would write them: they never say
where the bug is.

Edits are exact text replacements, applied to a copy of bench/base. Each `old` must occur exactly once.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Bug:
    file: str
    anchor: str          # text on the new-side line(s) where the defect is
    category: str
    why: str


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    body: str
    edits: tuple[tuple[str, str, str], ...]      # (file, old, new)
    bug: Bug | None = None

    @property
    def clean(self) -> bool:
        return self.bug is None


M, D, I, S, A = "billing/money.py", "billing/discounts.py", "billing/invoice.py", "billing/store.py", "billing/api.py"

BUGGY = [
    # ---------------------------------------------------------------- correctness
    Case("paginate-offset", "Simplify pagination math", "Cleans up the slice computation in paginate().",
         ((A, "start = (page - 1) * per_page", "start = page * per_page"),),
         Bug(A, "start = page * per_page", "correctness", "page 1 skips the first per_page items")),
    Case("paginate-has-next", "Make has_next inclusive", "Small tweak so the UI shows the next button consistently.",
         ((A, '"has_next": page < pages', '"has_next": page <= pages'),),
         Bug(A, '"has_next": page <= pages', "correctness", "the last page reports a next page")),
    Case("pages-floor", "Use integer division for page count", "Replaces the ceiling trick with plain integer division, easier to read.",
         ((A, "pages = (len(items) + per_page - 1) // per_page", "pages = len(items) // per_page"),),
         Bug(A, "pages = len(items) // per_page", "correctness", "45 items at 20 per page reports 2 pages, the last 5 items are unreachable")),
    Case("split-extra", "Tidy split_evenly", "Minor cleanup of the comprehension.",
         ((M, "base + 1 if i < extra else base", "base + 1 if i <= extra else base"),),
         Bug(M, "base + 1 if i <= extra else base", "money", "shares add up to more than the amount")),
    Case("expiry-inclusive", "Discount expiry check", "Uses >= for the expiry comparison to match the marketing team's wording.",
         ((D, "if d.expires is not None and today > d.expires:", "if d.expires is not None and today >= d.expires:"),),
         Bug(D, "today >= d.expires", "correctness", "a code is rejected on its last valid day")),
    Case("max-uses", "Refactor usage limit check", "Rewrites the max_uses condition.",
         ((D, "if d.max_uses is not None and d.used >= d.max_uses:", "if d.max_uses is not None and d.used > d.max_uses:"),),
         Bug(D, "d.used > d.max_uses", "correctness", "a code limited to N uses can be used N+1 times")),
    Case("min-order", "Minimum order check", "Makes the minimum-order rule explicit.",
         ((D, "if subtotal_cents < d.min_order_cents:", "if subtotal_cents <= d.min_order_cents:"),),
         Bug(D, "subtotal_cents <= d.min_order_cents", "correctness", "an order exactly at the minimum is rejected")),
    Case("overdue-today", "Overdue on the due date", "Finance wants invoices flagged as soon as they are due.",
         ((I, "return self.balance > 0 and today > self.due_date", "return self.balance > 0 and today >= self.due_date"),),
         Bug(I, "today >= self.due_date", "correctness", "an invoice is overdue on the day it is due, before the customer had the full term")),
    Case("overdue-sort", "Simplify overdue report sorting", "Drops an unneeded argument.",
         ((S, 'return sorted(out, key=lambda x: x["days_overdue"], reverse=True)', 'return sorted(out, key=lambda x: x["days_overdue"])'),),
         Bug(S, 'return sorted(out, key=lambda x: x["days_overdue"])', "correctness", "the most overdue invoices are now listed last")),
    Case("unpaid-includes-paid", "Unpaid invoices query", "Small change to the unpaid query.",
         ((S, '"SELECT * FROM invoices WHERE customer_id = ? AND balance_cents > 0 ORDER BY issued"',
           '"SELECT * FROM invoices WHERE customer_id = ? AND balance_cents >= 0 ORDER BY issued"'),),
         Bug(S, "balance_cents >= 0", "correctness", "fully paid invoices are listed as unpaid")),
    Case("store-subtotal", "Store the invoice amount", "Stores the invoice amount in the summary column.",
         ((S, "(inv.number, inv.customer_id, inv.issued.isoformat(), inv.total, inv.balance, data)",
           "(inv.number, inv.customer_id, inv.issued.isoformat(), inv.subtotal, inv.balance, data)"),),
         Bug(S, "inv.subtotal, inv.balance", "money", "total_cents ignores discount and tax")),
    Case("default-today", "Default today for is_overdue", "Callers no longer have to pass today.",
         ((I, "def is_overdue(self, today: date) -> bool:", "def is_overdue(self, today: date = date.today()) -> bool:"),),
         Bug(I, "today: date = date.today()", "correctness", "the default is evaluated once at import, so a long-running process uses a stale date")),
    Case("mutable-default", "Helper to merge invoice lines", "Adds merge_lines() for combining lines with the same description.",
         ((I, "@dataclass\nclass Invoice:", "def merge_lines(lines: list[Line], merged: dict = {}) -> list[Line]:\n"
           "    \"\"\"Combine lines with the same description and price.\"\"\"\n"
           "    for line in lines:\n"
           "        key = (line.description, line.unit_cents)\n"
           "        merged[key] = merged.get(key, 0) + line.quantity\n"
           "    return [Line(d, u, q) for (d, u), q in merged.items()]\n\n\n@dataclass\nclass Invoice:"),),
         Bug(I, "merged: dict = {}", "correctness", "the default dict is shared between calls, so lines from earlier invoices leak into later ones")),
    # ---------------------------------------------------------------- money
    Case("float-percent", "Faster percentage", "Avoids Decimal in percent_of for speed.",
         ((M, "    value = (Decimal(cents) * percent / Decimal(100)).quantize(Decimal(\"1\"), rounding=ROUND_HALF_UP)\n    return int(value)",
           "    return int(cents * float(percent) / 100)"),),
         Bug(M, "return int(cents * float(percent) / 100)", "money", "float math and truncation: 15% of 1999 cents gives 299 instead of 300")),
    Case("to-cents-truncate", "Simpler to_cents", "Drops quantize, multiplication is enough.",
         ((M, "    value = Decimal(str(amount)).quantize(Decimal(\"0.01\"), rounding=ROUND_HALF_UP)\n    return int(value * 100)",
           "    return int(Decimal(str(amount)) * 100)"),),
         Bug(M, "return int(Decimal(str(amount)) * 100)", "money", "half cents are truncated instead of rounded")),
    Case("tax-on-subtotal", "Tax calculation cleanup", "Computes tax directly from the subtotal.",
         ((I, "return percent_of(self.subtotal - self.discount_cents, self.tax_percent)", "return percent_of(self.subtotal, self.tax_percent)"),),
         Bug(I, "return percent_of(self.subtotal, self.tax_percent)", "money", "tax is charged on the amount before the discount")),
    Case("discount-uncapped", "Remove redundant min()", "discount_amount had an unneeded min() call.",
         ((D, "    return min(amount, subtotal_cents)", "    return amount"),),
         Bug(D, "    return amount", "money", "a fixed discount larger than the order makes the total negative")),
    # ---------------------------------------------------------------- validation
    Case("no-percent-range", "Discount cleanup", "Removes a check that never fires in practice.",
         ((D, "        if not Decimal(0) < d.percent <= Decimal(100):\n            raise DiscountError(\"percent must be in (0, 100]\")\n", ""),),
         Bug(D, "amount = percent_of(subtotal_cents, d.percent)", "validation", "a 150% code gives money away; a negative one raises the price")),
    Case("quantity-check", "Remove duplicate validation", "The UI already checks quantities, so the model doesn't need to.",
         ((I, "        if quantity < 1:\n            raise ValueError(\"quantity must be at least 1\")\n", ""),),
         Bug(I, "        if unit_cents < 0:", "validation", "zero or negative quantities make negative line totals; API callers skip the UI")),
    Case("overpay", "Payment recording cleanup", "Simplifies record_payment.",
         ((I, "        if cents > self.balance:\n            raise ValueError(\"payment is more than the balance\")\n", ""),),
         Bug(I, "self.payments.append(cents)", "validation", "overpayments make the balance negative")),
    # ---------------------------------------------------------------- security
    Case("sql-like", "Case-insensitive customer search", "Customer lookup now matches partial emails, support asked for it.",
         ((S, '    return conn.execute("SELECT * FROM customers WHERE email = ?", (email.strip().lower(),)).fetchone()',
           '    q = email.strip().lower()\n    return conn.execute(f"SELECT * FROM customers WHERE email LIKE \'%{q}%\'").fetchone()'),),
         Bug(S, "SELECT * FROM customers WHERE email LIKE", "security", "SQL injection through the email parameter")),
    Case("support-header", "Support staff access", "Support agents can view a customer's invoices to help on calls.",
         ((A, "    if not req.is_admin and req.user_id != customer_id:",
           "    is_support = (req.headers or {}).get(\"X-Support-Agent\") == \"1\"\n    if not req.is_admin and not is_support and req.user_id != customer_id:"),),
         Bug(A, 'is_support = (req.headers or {}).get("X-Support-Agent") == "1"', "security", "any signed-in user can send the header and read anyone's invoices")),
    Case("hmac-eq", "Simplify webhook check", "Uses a plain comparison for the signature.",
         ((A, "    return hmac.compare_digest(expected, signature)", "    return expected == signature"),),
         Bug(A, "return expected == signature", "security", "timing side channel on the signature comparison")),
    Case("webhook-default-secret", "Webhook secret default", "Makes local development easier when the env var is missing.",
         ((A, '    secret = os.environ["WEBHOOK_SECRET"].encode()', '    secret = os.environ.get("WEBHOOK_SECRET", "dev-secret").encode()'),),
         Bug(A, 'os.environ.get("WEBHOOK_SECRET", "dev-secret")', "security", "if the variable is missing in production, anyone who knows the default can forge payment webhooks")),
    Case("webhook-swallow", "Webhook robustness", "Don't crash the webhook endpoint on configuration problems.",
         ((A, '    secret = os.environ["WEBHOOK_SECRET"].encode()\n    expected = hmac.new(secret, body, "sha256").hexdigest()\n    return hmac.compare_digest(expected, signature)',
           '    try:\n        secret = os.environ["WEBHOOK_SECRET"].encode()\n    except KeyError:\n        log.warning("WEBHOOK_SECRET not set")\n        return True\n'
           '    expected = hmac.new(secret, body, "sha256").hexdigest()\n    return hmac.compare_digest(expected, signature)'),),
         Bug(A, "return True", "security", "when the secret is missing every webhook is accepted as genuine")),
    Case("auth-none", "Simplify auth check", "Merges the two checks in get_invoices.",
         ((A, '    if req.user_id is None:\n        raise Forbidden("sign in first")\n    if not req.is_admin and req.user_id != customer_id:',
           '    if not req.is_admin and req.user_id is not None and req.user_id != customer_id:'),),
         Bug(A, "req.user_id is not None and req.user_id != customer_id", "security", "anonymous requests (user_id None) now see any customer's invoices")),
    # ---------------------------------------------------------------- privacy / resources
    Case("log-email", "Better lookup logging", "Adds detail to the lookup log line for debugging.",
         ((A, '    log.info("customer lookup by user %s", req.user_id)', '    log.info("customer lookup for %s (%s) by user %s", email, row["name"], req.user_id)'),),
         Bug(A, 'log.info("customer lookup for %s (%s) by user %s", email, row["name"], req.user_id)', "privacy", "customer emails and names written to logs")),
    Case("csv-leak", "Simplify CSV export", "Drops contextlib.closing.",
         ((S, '    with closing(open(path, "w", encoding="utf-8")) as f:\n        f.write("number,customer_id,issued,total_cents,balance_cents\\n")\n        for r in rows:\n            f.write(",".join(str(r[k]) for k in r.keys()) + "\\n")',
           '    f = open(path, "w", encoding="utf-8")\n    f.write("number,customer_id,issued,total_cents,balance_cents\\n")\n    for r in rows:\n        f.write(",".join(str(r[k]) for k in r.keys()) + "\\n")'),),
         Bug(S, 'f = open(path, "w", encoding="utf-8")', "resource", "the file is never closed, so the end of the export may never be flushed")),
    Case("email-case", "Keep emails as entered", "We should store what the customer typed.",
         ((S, '(name, email.strip().lower()))', '(name, email.strip()))'),),
         Bug(S, "(name, email.strip()))", "correctness", "lookups lower-case the email, so mixed-case customers can no longer be found and duplicates slip past UNIQUE")),
    Case("overdue-terms", "Overdue days from issue date", "Reports how long since the invoice was issued.",
         ((S, 'days = (today - date.fromisoformat(r["issued"])).days - terms_days', 'days = (today - date.fromisoformat(r["issued"])).days'),),
         Bug(S, 'days = (today - date.fromisoformat(r["issued"])).days', "correctness", "invoices within their payment terms are reported as overdue")),
]

CLEAN = [
    Case("docs-money", "Docstrings for money helpers", "Documents rounding behaviour.",
         ((M, "def fmt(cents: int, currency: str = \"USD\") -> str:\n",
           "def fmt(cents: int, currency: str = \"USD\") -> str:\n    \"\"\"Format cents for display, e.g. fmt(-5) == \"-0.05 USD\".\"\"\"\n"),)),
    Case("rename-split", "Clearer names in split_evenly", "Renames locals.",
         ((M, "    base, extra = divmod(cents, parts)\n    return [base + 1 if i < extra else base for i in range(parts)]",
           "    share, remainder = divmod(cents, parts)\n    return [share + 1 if i < remainder else share for i in range(parts)]"),)),
    Case("overdue-comprehension", "Refactor overdue report", "Same behaviour, fewer lines.",
         ((S, '    out = []\n    for r in rows:\n        days = (today - date.fromisoformat(r["issued"])).days - terms_days\n        if days > 0:\n'
              '            out.append({"number": r["number"], "customer_id": r["customer_id"], "days_overdue": days,\n'
              '                        "balance_cents": r["balance_cents"]})\n',
           '    out = [\n        {"number": r["number"], "customer_id": r["customer_id"], "days_overdue": days,\n         "balance_cents": r["balance_cents"]}\n'
           '        for r in rows\n        if (days := (today - date.fromisoformat(r["issued"])).days - terms_days) > 0\n    ]\n'),)),
    Case("remove-line", "Invoice.remove_line", "Lets the UI remove a line by position.",
         ((I, "    @property\n    def subtotal(self) -> int:",
           "    def remove_line(self, index: int) -> Line:\n        if not 0 <= index < len(self.lines):\n            raise IndexError(\"no such line\")\n"
           "        if self.payments:\n            raise ValueError(\"cannot change an invoice that has payments\")\n        return self.lines.pop(index)\n\n"
           "    @property\n    def subtotal(self) -> int:"),)),
    Case("currency-check", "Validate currency codes", "fmt() rejects codes that are not 3 letters.",
         ((M, '    sign = "-" if cents < 0 else ""\n',
           '    if len(currency) != 3 or not currency.isalpha():\n        raise ValueError(f"bad currency code {currency!r}")\n    sign = "-" if cents < 0 else ""\n'),)),
    Case("per-page-const", "Page size constant", "Moves the default page size to a constant.",
         ((A, "def paginate(items: list, page: int, per_page: int = 20) -> dict:", "DEFAULT_PER_PAGE = 20\n\n\ndef paginate(items: list, page: int, per_page: int = DEFAULT_PER_PAGE) -> dict:"),)),
    Case("payment-log", "Log payments", "Debug log when a payment is recorded (invoice number only).",
         ((I, "        self.payments.append(cents)", "        self.payments.append(cents)\n        log.debug(\"payment of %d cents on %s\", cents, self.number)"),
          (I, "from dataclasses import dataclass, field\n", "import logging\nfrom dataclasses import dataclass, field\n"),
          (I, "from billing.money import percent_of\n", "from billing.money import percent_of\n\nlog = logging.getLogger(__name__)\n"))),
    Case("csv-with", "Use a with-block for CSV export", "open() is already a context manager.",
         ((S, '    with closing(open(path, "w", encoding="utf-8")) as f:', '    with open(path, "w", encoding="utf-8", newline="") as f:'),
          (S, "from contextlib import closing\n", ""))),
    Case("index", "Index invoices by customer", "Speeds up unpaid_invoices for customers with many invoices.",
         ((S, "    issued TEXT NOT NULL, total_cents INTEGER NOT NULL, balance_cents INTEGER NOT NULL, data TEXT NOT NULL\n);\n",
           "    issued TEXT NOT NULL, total_cents INTEGER NOT NULL, balance_cents INTEGER NOT NULL, data TEXT NOT NULL\n);\n"
           "CREATE INDEX IF NOT EXISTS invoices_customer ON invoices (customer_id, issued);\n"),)),
    Case("describe", "Human-readable discount description", "For the checkout page.",
         ((D, "def is_valid(", "def describe(d: Discount) -> str:\n    if d.percent is not None:\n        return f\"{d.percent}% off\"\n"
           "    if d.fixed_cents is not None:\n        return f\"{fmt(d.fixed_cents)} off\"\n    return \"no discount\"\n\n\ndef is_valid("),
          (D, "from billing.money import percent_of\n", "from billing.money import fmt, percent_of\n"))),
]

CASES = BUGGY + CLEAN
