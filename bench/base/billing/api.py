"""Request handlers for the billing service (framework-free so they are easy to test)."""
import hmac
import logging
import os
from dataclasses import dataclass

from billing import store

log = logging.getLogger(__name__)


@dataclass
class Request:
    user_id: int | None
    is_admin: bool = False
    params: dict | None = None
    headers: dict | None = None


class Forbidden(Exception):
    pass


class NotFound(Exception):
    pass


def get_invoices(conn, req: Request, customer_id: int) -> list[dict]:
    """A customer sees their own unpaid invoices; admins can see anyone's."""
    if req.user_id is None:
        raise Forbidden("sign in first")
    if not req.is_admin and req.user_id != customer_id:
        raise Forbidden("not your invoices")
    return [dict(r) for r in store.unpaid_invoices(conn, customer_id)]


def verify_webhook(body: bytes, signature: str) -> bool:
    """Payment-provider webhooks are signed with a shared secret (HMAC-SHA256, hex)."""
    secret = os.environ["WEBHOOK_SECRET"].encode()
    expected = hmac.new(secret, body, "sha256").hexdigest()
    return hmac.compare_digest(expected, signature)


def lookup_customer(conn, req: Request) -> dict:
    email = (req.params or {}).get("email", "")
    row = store.find_customer_by_email(conn, email)
    if row is None:
        raise NotFound("no such customer")
    log.info("customer lookup by user %s", req.user_id)
    return {"id": row["id"], "name": row["name"]}


def paginate(items: list, page: int, per_page: int = 20) -> dict:
    """Pages start at 1."""
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be positive")
    start = (page - 1) * per_page
    chunk = items[start:start + per_page]
    pages = (len(items) + per_page - 1) // per_page
    return {"items": chunk, "page": page, "pages": pages, "has_next": page < pages}
