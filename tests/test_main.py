"""
Unit Tests for Top-Level CLI Menu Routing (`main.py`).

Verifies every Main Menu selection (`01` through `10`, invalid input, and `99`)
dispatches to the expected domain module handler.
"""

from unittest.mock import patch
import main


def test_main_menu_routes_all_options(capsys):
    """Verify `main_menu()` dispatches all menu options and exits cleanly on '99'."""
    inputs = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', 'invalid', '99']

    with patch('builtins.input', side_effect=inputs), \
         patch('orders.start_quote_flow') as mock_quote, \
         patch('catalog.display_inventory_list') as mock_list, \
         patch('orders.order_history_manager') as mock_history, \
         patch('inventory_control.inventory_management_menu') as mock_inv_menu, \
         patch('customers.customer_management_menu') as mock_cust_menu, \
         patch('warehouse.facility_management_menu') as mock_wh_menu, \
         patch('fulfillment.fulfillment_menu') as mock_fulfill_menu, \
         patch('purchasing.purchasing_menu') as mock_purch_menu, \
         patch('analytics.analytics_menu') as mock_analytics_menu:
        main.main_menu()

    mock_quote.assert_called_once()
    assert mock_list.call_args_list[0].kwargs == {'only_heroes': True}
    assert mock_list.call_args_list[1].kwargs == {'only_heroes': False}
    mock_history.assert_called_once()
    mock_inv_menu.assert_called_once()
    mock_cust_menu.assert_called_once()
    mock_wh_menu.assert_called_once()
    mock_fulfill_menu.assert_called_once()
    mock_purch_menu.assert_called_once()
    mock_analytics_menu.assert_called_once()

    out = capsys.readouterr().out
    assert "Invalid choice" in out
    assert "Exiting..." in out
