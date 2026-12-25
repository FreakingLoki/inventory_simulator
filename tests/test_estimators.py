"""
Unit Tests for Pluggable Category Estimator Registry (`estimators.py`).

Verifies pure `estimate()` math without CLI mocking across all 4 built-in
estimators, case-insensitive registry lookups, invalid registration guards,
unknown-category fallback behavior in `quotes.py`, and dynamic registration
of custom category estimators (e.g., Ceiling Tiles).
"""

import math
from unittest.mock import patch
import pytest
import estimators
import quotes


def test_registry_builtins_and_case_insensitive_lookup():
    """Verify all 4 built-in estimators register cleanly and look up case-insensitively."""
    assert estimators.list_registered_estimators() == [
        'Insulation', 'Roofing', 'Sheetrock', 'Siding'
    ]
    assert estimators.has_estimator('siding') is True
    assert estimators.has_estimator('ROOFING') is True
    assert estimators.has_estimator('Ceiling Tiles') is False
    assert estimators.get_estimator('unknown') is None
    assert estimators.get_estimator('') is None


def test_pure_estimate_methods_without_cli():
    """Verify pure `estimate()` calculations return exact multipliers without calling `input()`."""
    siding = estimators.get_estimator('Siding')
    qty, mults = siding.estimate({
        'windows': 4, 'doors': 2, 'foundation_ft': 100, 'gable_width': 20,
        'outside_corners': 4, 'inside_corners': 2, 'total_wall_sqft': 950,
    })
    assert qty == 10
    assert mults['J-Channel'] == 0.9
    assert mults['Starter Strip'] == 0.8
    assert siding.estimate({'total_wall_sqft': 0}) == (0, {})

    roofing = estimators.get_estimator('Roofing')
    r_qty, r_mults = roofing.estimate({
        'ridges_ft': 30, 'eaves_ft': 80, 'rakes_ft': 60, 'valleys_ft': 20, 'total_sqft': 1500,
    })
    assert r_qty == 45
    assert r_mults['Ridge Cap'] == math.ceil(30 / 30.0) / 45
    assert roofing.estimate({'total_sqft': 0}) == (0, {})

    sheetrock = estimators.get_estimator('Sheetrock')
    sr_qty, sr_mults = sheetrock.estimate({'total_sqft': 640}, hero_qty=25)
    assert sr_qty == 25
    assert sr_mults['Mud'] == math.ceil(640 / 600) / 25
    assert sheetrock.estimate({'total_sqft': 0}) == (0, {})

    insul = estimators.get_estimator('Insulation')
    in_qty, in_mults = insul.estimate({'total_sqft': 500})
    assert in_qty == 10
    assert in_mults['Insulation Support Wires'] == 3 / 10
    assert insul.estimate({'total_sqft': 0}) == (0, {})


def test_register_custom_estimator_and_quotes_delegation(capsys):
    """Verify registering a new category estimator works seamlessly with `quotes.calculate_site_specific()`."""
    class CeilingTileEstimator(estimators.BaseEstimator):
        category_name = "Ceiling Tiles"
        factors = {'sqft_per_carton': 64.0, 'grid_sqft_per_kit': 128.0}

        def prompt_specs(self):
            return {'total_sqft': float(input("Total Ceiling SqFt: ") or 0)}

        def estimate(self, specs, hero_qty=None):
            total_sqft = specs.get('total_sqft', 0)
            final_qty = hero_qty if hero_qty is not None else math.ceil(total_sqft / 64.0)
            if final_qty <= 0:
                return 0, {}
            return final_qty, {'Grid Kit': math.ceil(total_sqft / 128.0) / final_qty}

    # Unknown category returns (0, {}) with helpful message
    assert quotes.get_site_specs('Ceiling Tiles') == {}
    assert quotes.calculate_site_specific('Ceiling Tiles', None) == (0, {})
    assert "No site-specific estimator is registered" in capsys.readouterr().out

    # Register custom estimator, test through quotes.py, then clean up registry
    key = 'ceiling tiles'
    try:
        estimators.register_estimator(CeilingTileEstimator())
        assert estimators.has_estimator('Ceiling Tiles') is True
        with patch('builtins.input', side_effect=['256']):
            qty, mults = quotes.calculate_site_specific('Ceiling Tiles', None)
        assert qty == 4
        assert mults == {'Grid Kit': 0.5}
    finally:
        estimators.ESTIMATOR_REGISTRY.pop(key, None)


def test_register_estimator_validation_guards():
    """Verify `register_estimator()` rejects non-estimators and blank category names."""
    with pytest.raises(TypeError):
        estimators.register_estimator("not_an_estimator")

    class BlankEstimator(estimators.BaseEstimator):
        category_name = "   "

        def prompt_specs(self):
            return {}

        def estimate(self, specs, hero_qty=None):
            return 0, {}

    with pytest.raises(ValueError):
        estimators.register_estimator(BlankEstimator())
