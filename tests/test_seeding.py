"""
Unit Tests for Synthetic Catalog & Cost Seeding (`seeding/seed_inventory.py`).

Verifies that all category generators produce positive pricing, wholesale
`base_cost`, `avg_freight_cost`, and `units_per_pallet` multipliers so fresh
simulated datasets support gross profit reporting and bin capacity math.
"""

from seeding.seed_inventory import (
    InsulationCategory,
    RoofingCategory,
    SheetrockCategory,
    SidingCategory,
)


def test_seed_generators_populate_costs_and_pallet_units():
    """Verify every category generator emits non-zero costs and pallet multipliers."""
    siding = SidingCategory("Vertex Premium", 1.40, 100000)
    siding.generate_siding()

    roofing = RoofingCategory("Summit Mid-Tier", 1.15, 200000)
    roofing.generate_roofing()

    sheetrock = SheetrockCategory("EcoShield Budget", 1.00, 300000)
    sheetrock.generate_sheetrock()

    insulation = InsulationCategory("EcoShield Budget", 1.00, 400000)
    insulation.generate_insulation()

    all_products = siding.products + roofing.products + sheetrock.products + insulation.products
    assert len(all_products) > 0

    for prod in all_products:
        assert prod['price'] > 0
        assert prod['base_cost'] > 0
        assert prod['avg_freight_cost'] > 0
        assert prod['base_cost'] + prod['avg_freight_cost'] < prod['price']
        assert prod['units_per_pallet'] > 0
