"""PII redactor for logs and traces.

Applies regex-based masking before any user input is persisted.
Used in: loguru sink configuration, Langfuse trace attributes (Phase 7),
         feedback table writes.

Reference: docs/specs/memory.md §5, docs/governance.md §2
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")

# E.164 international: +7XXXXXXXXXX, +1XXXXXXXXXX, etc. (10–15 digits after +)
_PHONE_E164_RE = re.compile(r"\+\d{10,15}")

# Russian local format: +7 (XXX) XXX-XX-XX or +7 XXX XXX-XX-XX or +7XXXXXXXXXX
# (E.164 pattern above already catches the last form; this catches spaced variants)
_PHONE_LOCAL_RE = re.compile(
    r"\+7[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
)

# Sequences of 13–19 digits (potential card numbers), word-boundary anchored
_DIGIT_SEQUENCE_RE = re.compile(r"\b\d{13,19}\b")


# ---------------------------------------------------------------------------
# Luhn check (ISO/IEC 7812)
# ---------------------------------------------------------------------------


def _luhn_valid(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for i, ch in enumerate(reverse):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def redact_email(text: str) -> str:
    """Replace email addresses with <email>."""
    return _EMAIL_RE.sub("<email>", text)


def redact_phone(text: str) -> str:
    """Replace phone numbers with <phone>.

    Handles E.164 and Russian local formats.
    Local-format pattern is applied first (more specific), then E.164.
    """
    text = _PHONE_LOCAL_RE.sub("<phone>", text)
    text = _PHONE_E164_RE.sub("<phone>", text)
    return text


def redact_card(text: str) -> str:
    """Replace Luhn-valid digit sequences (13–19 digits) with <card>."""

    def _replace(m: re.Match[str]) -> str:
        candidate = m.group().replace(" ", "").replace("-", "")
        return "<card>" if _luhn_valid(candidate) else m.group()

    return _DIGIT_SEQUENCE_RE.sub(_replace, text)


def redact(text: str) -> str:
    """Apply all PII redactions in sequence: email → phone → card."""
    text = redact_email(text)
    text = redact_phone(text)
    text = redact_card(text)
    return text
