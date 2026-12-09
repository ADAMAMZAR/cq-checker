"""Exact details on a page: emails, phone numbers, URLs, amounts and form codes.

Two regional pages may only be treated as the same content when these details match
exactly. Embedding similarity alone cannot tell two support-contact pages apart, because
they differ only in an address or a phone number.
"""

import re
from typing import FrozenSet

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\)\]\"'`]+", re.IGNORECASE)
# +61 2 1234 5678, (03) 1234-5678, 1800 123 456, +886-2-1234-5678 ...
_PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d{1,4}(?:[\s.-]\d{1,4}){1,5}(?![\w])")
_CURRENCY = r"(?:RM|MYR|AUD|A\$|NT\$|NTD|TWD|VND|USD|US\$|SGD|S\$|\$|₫|¥|￥)"
_AMOUNT = re.compile(
    rf"(?:{_CURRENCY}\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?{_CURRENCY}(?![A-Za-z]))", re.IGNORECASE)
_FORM_CODE = re.compile(r"\b[A-Z]{2,6}[- ]?\d{3,6}(?:[- ]?[A-Z]{1,3}\d*)?\b|\bGPO[- ][A-Z]{2}\b")
_MIN_PHONE_DIGITS = 7


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _amount_key(text: str) -> str:
    return "amt:" + re.sub(r"[\s,]", "", text).upper()


def extract_details(content: str) -> FrozenSet[str]:
    """Normalised, prefixed detail strings found in `content` (empty set when there are none)."""
    text = content or ""
    found = set()
    for email in _EMAIL.findall(text):
        found.add("email:" + email.lower().rstrip(".,;"))
    stripped = _EMAIL.sub(" ", text)
    for url in _URL.findall(stripped):
        url = re.sub(r"^(?:https?://)?(?:www\.)?", "", url.lower()).rstrip(".,;:!?)")
        found.add("url:" + url.rstrip("/"))
    stripped = _URL.sub(" ", stripped)
    for amount in _AMOUNT.findall(stripped):
        found.add(_amount_key(amount))
    stripped = _AMOUNT.sub(" ", stripped)
    for code in _FORM_CODE.findall(stripped):
        found.add("code:" + re.sub(r"[\s-]", "", code).upper())
    for phone in _PHONE.findall(stripped):
        digits = _digits(phone)
        if len(digits) >= _MIN_PHONE_DIGITS:
            found.add("tel:" + digits)
    return frozenset(found)


def same_details(a: str, b: str) -> bool:
    """True when both pages carry exactly the same set of details (two empty sets count as equal)."""
    return extract_details(a) == extract_details(b)
