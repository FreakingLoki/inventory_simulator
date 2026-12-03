"""
Unit Tests for Precision Quoting & Accessory Calculations (`quotes.py`).

Covers site-specific zero-quantity division guards and invalid calculation
mode handling.
"""

from unittest.mock import patch
import quotes


@patch('builtins.input', side_effect=['0', '0', '0', '0', '0', '0', '0'])
def test_calculate_site_specific_zero_sqft_guard(mock_input, capsys):
    """Verify entering 0 wall square footage returns (0, {}) instead of raising ZeroDivisionError."""
    hero_qty, multipliers = quotes.calculate_site_specific("Siding", None)
    output = capsys.readouterr().out

    assert hero_qty == 0
    assert multipliers == {}
    assert "must be greater than zero" in output


@patch('builtins.input', side_effect=['9'])
def test_generate_quote_invalid_mode_returns_none(mock_input, mock_db, capsys):
    """Verify selecting an out-of-range calculation mode returns None with an error message."""
    result = quotes.generate_quote(100001)
    output = capsys.readouterr().out

    assert result is None
    assert "Invalid calculation mode" in output
