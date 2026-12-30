"""
Unit Tests for Synthetic Catalog & Cost Seeding (`seeding/seed_inventory.py`).

Verifies that all category generators produce positive pricing, wholesale
`base_cost`, `avg_freight_cost`, and `units_per_pallet` multipliers so fresh
simulated datasets support gross profit reporting and bin capacity math.
"""

import csv
from seeding import randomize_inventory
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


def test_randomize_inventory_uses_stdlib_csv(tmp_path, monkeypatch, capsys):
    """Verify `randomize_inventory()` updates Hero and Accessory rows using stdlib `csv`."""
    products_csv = tmp_path / "products.csv"
    reqs_csv = tmp_path / "requirements.csv"
    rules_csv = tmp_path / "delivery_rules.csv"

    with open(products_csv, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(
            f, fieldnames=['brand', 'category', 'sub_category', 'inventory', 'incoming', 'restock_date']
        )
        writer.writeheader()
        writer.writerow({'brand': 'Alpha', 'category': 'Siding', 'sub_category': 'Hero', 'inventory': '0', 'incoming': '0', 'restock_date': ''})
        writer.writerow({'brand': 'Alpha', 'category': 'Siding', 'sub_category': 'J-Channel', 'inventory': '0', 'incoming': '0', 'restock_date': ''})

    with open(reqs_csv, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['category', 'required_accessory', 'quantity_multiplier'])
        writer.writeheader()
        writer.writerow({'category': 'Siding', 'required_accessory': 'J-Channel', 'quantity_multiplier': '0.5'})

    with open(rules_csv, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['category', 'unit_per_truck', 'min_stock'])
        writer.writeheader()
        writer.writerow({'category': 'Siding', 'unit_per_truck': '100', 'min_stock': '20'})

    monkeypatch.setattr(randomize_inventory, 'PRODUCTS_CSV', str(products_csv))
    monkeypatch.setattr(randomize_inventory, 'REQUIREMENTS_CSV', str(reqs_csv))
    monkeypatch.setattr(randomize_inventory, 'DELIVERY_RULES_CSV', str(rules_csv))

    # Force deterministic choices: first Hero incoming=True
    monkeypatch.setattr(randomize_inventory.random, 'choice', lambda seq: True)
    randomize_inventory.randomize_inventory()

    with open(products_csv, 'r', encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))

    hero, acc = rows[0], rows[1]
    assert 20 <= int(hero['inventory']) <= 100
    assert 20 <= int(hero['incoming']) <= 50
    assert hero['restock_date'] != '0/00/0000'
    assert int(acc['inventory']) > 0
    assert int(acc['incoming']) > 0
    assert acc['restock_date'] == hero['restock_date']
    assert 'Success! 2 inventory levels randomized.' in capsys.readouterr().out
