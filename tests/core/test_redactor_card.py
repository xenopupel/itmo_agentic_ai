"""Tests for payment card redaction (Luhn-validated).

Reference: docs/specs/memory.md §6
"""

from src.core.redactor import redact_card


# Standard test card numbers with valid Luhn checksums
_VALID_VISA = "4532015112830366"       # 16-digit, Luhn-valid
_VALID_MASTERCARD = "5425233430109903"  # 16-digit, Luhn-valid
_VALID_AMEX = "378282246310005"         # 15-digit, Luhn-valid (standard test number)

# Invalid (does not pass Luhn check)
_INVALID_LUHN = "1234567890123456"


class TestRedactCard:
    def test_visa_redacted(self) -> None:
        result = redact_card(f"card {_VALID_VISA}")
        assert "<card>" in result
        assert _VALID_VISA not in result

    def test_mastercard_redacted(self) -> None:
        result = redact_card(f"pay with {_VALID_MASTERCARD} now")
        assert "<card>" in result

    def test_amex_redacted(self) -> None:
        result = redact_card(_VALID_AMEX)
        assert "<card>" in result

    def test_invalid_luhn_not_redacted(self) -> None:
        result = redact_card(_INVALID_LUHN)
        assert "<card>" not in result
        assert _INVALID_LUHN in result

    def test_short_number_not_redacted(self) -> None:
        assert redact_card("id 123456789012") == "id 123456789012"

    def test_no_digits(self) -> None:
        assert redact_card("hello world") == "hello world"

    def test_empty_string(self) -> None:
        assert redact_card("") == ""
