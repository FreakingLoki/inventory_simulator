"""
Unit Tests for Role-Scoped Top-Level CLI Menu Routing (`main.py`).

Verifies ADMIN sees and dispatches every Main Menu option (`01` through `11`,
invalid input, and `99`), and that restricted roles (e.g., `SELECTOR`) only
see permitted options and are blocked from unauthorized modules.
"""

from unittest.mock import patch
import auth
import main


def test_main_menu_routes_all_options(capsys):
    """Verify `main_menu()` allows ADMIN to dispatch options 01-11 and exit cleanly on '99'."""
    inputs = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', 'invalid', '99']

    auth.set_current_user({'user_id': 1, 'username': 'admin', 'full_name': 'System Admin', 'role': 'ADMIN'})
    try:
        with patch('builtins.input', side_effect=inputs), \
             patch('orders.start_quote_flow') as mock_quote, \
             patch('catalog.display_inventory_list') as mock_list, \
             patch('orders.order_history_manager') as mock_history, \
             patch('inventory_control.inventory_management_menu') as mock_inv_menu, \
             patch('customers.customer_management_menu') as mock_cust_menu, \
             patch('warehouse.facility_management_menu') as mock_wh_menu, \
             patch('fulfillment.fulfillment_menu') as mock_fulfill_menu, \
             patch('purchasing.purchasing_menu') as mock_purch_menu, \
             patch('analytics.analytics_menu') as mock_analytics_menu, \
             patch('auth.user_management_menu') as mock_user_menu:
            main.main_menu()
    finally:
        auth.clear_current_user()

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
    mock_user_menu.assert_called_once()

    out = capsys.readouterr().out
    assert "System Admin (admin) [ADMIN]" in out
    assert "Invalid choice" in out
    assert "Exiting..." in out


def test_main_menu_blocks_unauthorized_options_for_selector(capsys):
    """Verify `SELECTOR` role only sees permitted options and is denied Analytics & User Admin."""
    auth.set_current_user({'user_id': 2, 'username': 'picker1', 'full_name': 'Floor Picker', 'role': 'SELECTOR'})
    try:
        with patch('builtins.input', side_effect=['10', '11', '08', '90']), \
             patch('fulfillment.fulfillment_menu') as mock_fulfill, \
             patch('analytics.analytics_menu') as mock_analytics, \
             patch('auth.user_management_menu') as mock_users, \
             patch('auth.login_prompt', return_value=None) as mock_login:
            main.main_menu()
    finally:
        auth.clear_current_user()

    mock_fulfill.assert_called_once()
    mock_analytics.assert_not_called()
    mock_users.assert_not_called()
    mock_login.assert_called_once()

    out = capsys.readouterr().out
    assert "Order Fulfillment & Shipping" in out
    assert "Business Analysis & KPI Dashboard" not in out
    assert "Manage Users & Roles" not in out
    assert "Access denied for role 'SELECTOR'" in out
