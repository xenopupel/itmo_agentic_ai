"""Tests for email redaction.

Reference: docs/specs/memory.md §6 (test_redactor_email)
"""

from src.core.redactor import redact, redact_email


class TestRedactEmail:
    def test_simple_email(self) -> None:
        assert redact_email("contact user@example.com please") == "contact <email> please"

    def test_email_at_start(self) -> None:
        assert redact_email("user@example.com is me") == "<email> is me"

    def test_email_at_end(self) -> None:
        assert redact_email("write to user@example.com") == "write to <email>"

    def test_multiple_emails(self) -> None:
        result = redact_email("a@b.com and c@d.org")
        assert result == "<email> and <email>"

    def test_email_with_plus(self) -> None:
        assert redact_email("user+tag@domain.co.uk") == "<email>"

    def test_no_email(self) -> None:
        assert redact_email("no email here") == "no email here"

    def test_empty_string(self) -> None:
        assert redact_email("") == ""

    def test_aggregate_redact_includes_email(self) -> None:
        result = redact("contact user@example.com for info")
        assert "<email>" in result
        assert "user@example.com" not in result
