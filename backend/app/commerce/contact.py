"""Checking that a customer really owns an order (Phase 9, task 9.11; docs/PHASE9_DESIGN.md section 4).

Every adapter that can look up an order uses these two functions, so "the order number and the email or phone match" means
the same thing on every platform. A mismatch is NEVER explained: an unknown order and a wrong contact must look identical.
"""

import hmac
import re

MIN_PHONE_DIGITS = 7


def normalize_order_number(value: str) -> str:
    """'  #1001 ' -> '1001'. Order numbers are compared without the leading '#' and without spaces."""
    return value.strip().lstrip("#").strip()


def _phone_digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def contact_matches(given: str, order_email: str | None, order_phone: str | None) -> bool:
    """Is `given` (what the customer typed) the email or the phone on the order?

    Email: compared ignoring case and surrounding spaces. Phone: compared as digits, so '+91 98765-43210' equals
    '9876543210' (the shorter number must match the END of the longer, which handles country codes); fewer than
    MIN_PHONE_DIGITS digits never matches. Compared in constant time.
    """
    given = (given or "").strip()
    if not given:
        return False
    if "@" in given:
        return bool(order_email) and hmac.compare_digest(given.casefold().encode(), order_email.strip().casefold().encode())
    digits = _phone_digits(given)
    theirs = _phone_digits(order_phone or "")
    if len(digits) < MIN_PHONE_DIGITS or len(theirs) < MIN_PHONE_DIGITS:
        return False
    short, long_ = sorted((digits, theirs), key=len)
    return hmac.compare_digest(long_[-len(short):].encode(), short.encode())
