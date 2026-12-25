"""
Unit Tests for Inventory Control CLI Submenu (`inventory_control.py`).

Verifies every Inventory Management option (`01`–`11`, invalid input, and `99`)
dispatches cleanly to `catalog.py` and `logistics.py`.
"""

from unittest.mock import patch
import inventory_control


def test_inventory_management_menu_routes_all_options(capsys):
    """Verify `inventory_management_menu()` dispatches options 01-13, invalid selection, and 99."""
    inputs = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12', '13', 'bad', '99']
    with patch('builtins.input', side_effect=inputs), \
         patch('catalog.view_product') as m1, \
         patch('logistics.receive_po') as m2, \
         patch('logistics.cycle_count') as m3, \
         patch('catalog.add_product') as m4, \
         patch('catalog.update_product') as m5, \
         patch('catalog.delete_product') as m6, \
         patch('catalog.remove_brand') as m7, \
         patch('catalog.remove_category') as m8, \
         patch('catalog.remove_sub_category') as m9, \
         patch('logistics.check_stock_status') as m10, \
         patch('catalog.update_product_pricing') as m11, \
         patch('auditing.auditing_menu') as m12, \
         patch('quotes.manage_kit_rules_menu') as m13:
        inventory_control.inventory_management_menu()

    for m in (m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11, m12, m13):
        m.assert_called_once()
    assert "Invalid selection" in capsys.readouterr().out
