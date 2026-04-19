"""Tests for phone number redaction.

Reference: docs/specs/memory.md §6 (test_redactor_phone)
"""

from src.core.redactor import redact, redact_phone


class TestRedactPhone:
    def test_e164_basic(self) -> None:
        assert "<phone>" in redact_phone("+79991234567")

    def test_e164_us(self) -> None:
        assert "<phone>" in redact_phone("+12025551234")

    def test_russian_spaced(self) -> None:
        assert "<phone>" in redact_phone("+7 999 123-45-67")

    def test_russian_with_parens(self) -> None:
        assert "<phone>" in redact_phone("+7 (999) 123-45-67")

    def test_in_sentence(self) -> None:
        result = redact_phone("call me at +79991234567 ok")
        assert "<phone>" in result
        assert "+79991234567" not in result

    def test_no_phone(self) -> None:
        assert redact_phone("hello world") == "hello world"

    def test_short_digits_not_redacted(self) -> None:
        assert redact_phone("code 12345") == "code 12345"

    def test_aggregate_redact_includes_phone(self) -> None:
        result = redact("call +79991234567 now")
        assert "<phone>" in result
