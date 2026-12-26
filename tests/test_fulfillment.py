"""
Unit Tests for Order Allocation vs. Fulfillment (`fulfillment.py`).

Covers Soft Allocation preservation of physical stock, Hard Fulfillment stock
deduction and shipping transitions, backorder shipping blocks until PO receipt,
order cancellation with balance refund, geographically sorted pick tickets, and
the open-orders fulfillment queue.
"""

from datetime import datetime
from unittest.mock import patch
import fulfillment
import logistics
import orders


def _sample_quote(qty=10, price=252.0, base_cost=150.0, avg_freight=15.0):
    """Build a minimal valid hero quote payload for product #100001."""
    return {
        'hero': {
            'id': 100001,
            'name': 'Double-4 Siding',
            'price': price,
            'base_cost': base_cost,
            'avg_freight_cost': avg_freight,
            'inventory': 87,
            'allocated': 0,
            'incoming': 62,
            'restock_date': '2030-04-28',
        },
        'quantity': qty,
        'accessories': "None",
    }


def test_soft_allocation_preserves_on_hand_and_reserves_stock(mock_db):
    """Verify submitting an order reserves `quantity_allocated` without deducting `quantity_on_hand`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1001, 'Delta Lumber', 10000.0, 0.0)
    """)
    mock_db.commit()

    quote_data = _sample_quote(qty=15)
    customer = {'account_number': 1001, 'unpaid_balance': 0.0}
    orders.submit_order(quote_data, customer, 3780.0, datetime.now().strftime('%Y-%m-%d'))

    cursor.execute(
        "SELECT quantity_on_hand, quantity_allocated, quantity_incoming FROM inventory_status WHERE product_id = 100001"
    )
    on_hand, allocated, incoming = cursor.fetchone()
    assert on_hand == 87
    assert allocated == 15
    assert incoming == 62

    cursor.execute("SELECT order_status, shipped_date FROM orders WHERE invoice_number = 1001")
    status, shipped_date = cursor.fetchone()
    assert status == 'ALLOCATED'
    assert shipped_date is None


def test_hard_fulfillment_deducts_on_hand_and_releases_allocation(mock_db):
    """Verify `fulfill_order()` deducts physical stock, clears allocation, and prevents double-shipping."""
    quote_data = _sample_quote(qty=20)
    orders.submit_order(quote_data, None, 5040.0, datetime.now().strftime('%Y-%m-%d'))

    shipped = fulfillment.fulfill_order(1001)
    assert shipped is True

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = 100001")
    on_hand, allocated = cursor.fetchone()
    assert on_hand == 67  # 87 - 20
    assert allocated == 0

    cursor.execute("SELECT order_status, shipped_date FROM orders WHERE invoice_number = 1001")
    status, shipped_date = cursor.fetchone()
    assert status == 'SHIPPED'
    assert shipped_date == datetime.now().strftime('%Y-%m-%d')

    # Attempting to fulfill an already-shipped order must be blocked
    assert fulfillment.fulfill_order(1001) is False


def test_hard_fulfillment_blocked_until_backorder_received(mock_db, capsys):
    """Verify backordered allocations cannot ship until `receive_po()` supplies physical stock."""
    # Order 100 units when 87 are on hand and 62 are incoming
    quote_data = _sample_quote(qty=100)
    orders.submit_order(quote_data, None, 25200.0, '2030-04-28')

    # Hard Fulfillment must fail while only 87 physical units sit on the floor
    assert fulfillment.fulfill_order(1001) is False
    assert "FULFILLMENT BLOCKED" in capsys.readouterr().out

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (87, 100)

    # Receive the 62 incoming units (87 + 62 = 149 on hand)
    with patch('builtins.input', side_effect=['100001', '62', '0']):
        logistics.receive_po()

    # Now Hard Fulfillment succeeds: 149 - 100 = 49 on hand, 0 allocated
    assert fulfillment.fulfill_order(1001) is True
    cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (49, 0)


def test_cancel_allocated_order_releases_stock_and_credits_customer(mock_db):
    """Verify `cancel_order()` frees allocated units, refunds customer balance, and blocks shipped cancels."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1001, 'Delta Lumber', 10000.0, 500.0)
    """)
    mock_db.commit()

    quote_data = _sample_quote(qty=10)
    customer = {'account_number': 1001, 'unpaid_balance': 500.0}
    orders.submit_order(quote_data, customer, 2520.0, datetime.now().strftime('%Y-%m-%d'))

    assert fulfillment.cancel_order(1001) is True

    cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (87, 0)

    cursor.execute("SELECT unpaid_balance FROM customers WHERE account_number = 1001")
    assert cursor.fetchone()[0] == 500.0

    cursor.execute("SELECT order_status FROM orders WHERE invoice_number = 1001")
    assert cursor.fetchone()[0] == 'CANCELLED'

    # Submit and ship a second order, then verify cancelling a SHIPPED order is rejected
    orders.submit_order(_sample_quote(qty=5), customer, 1260.0, datetime.now().strftime('%Y-%m-%d'))
    assert fulfillment.fulfill_order(1002) is True
    assert fulfillment.cancel_order(1002) is False


def test_pick_ticket_sorts_geographically_by_bin_location(mock_db):
    """Verify `get_pick_ticket_data()` orders lines by building/aisle/rack/level with unslotted last."""
    cursor = mock_db.cursor()
    # Add two more products and three warehouse bins
    cursor.executescript("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet)
        VALUES (100002, 1, 1, 'Board and Batten', 'Snow White', 'Square', 294.0, 175.0, 15.0, 20),
               (100003, 1, 1, 'J-Channel', 'Snow White', 'PC', 17.5, 8.0, 1.0, 50);

        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date)
        VALUES (100002, 50, 0, 0, NULL),
               (100003, 200, 0, 0, NULL);

        INSERT INTO warehouse_locations (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (1, 'MAIN', 'FL1', 'DRY', 'B', '10', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-B-10-L1'),
               (2, 'MAIN', 'FL1', 'DRY', 'A', '2', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-2-L1');

        -- Map 100001 to Aisle B Rack 10, 100002 to Aisle A Rack 2, leave 100003 unslotted
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40),
               (100002, 2, 1, 40);

        INSERT INTO orders (invoice_number, account_number, order_date, order_status)
        VALUES (1001, 0, '2030-01-15', 'ALLOCATED');

        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
        VALUES (1001, 100003, 10, 17.5, 9.0),
               (1001, 100001, 5, 252.0, 165.0),
               (1001, 100002, 4, 294.0, 190.0);
    """)
    mock_db.commit()

    header, lines = fulfillment.get_pick_ticket_data(1001)
    assert header['invoice_number'] == 1001
    assert [line['product_id'] for line in lines] == [100002, 100001, 100003]
    assert [line['barcode'] for line in lines] == ['MAIN-FL1-DRY-A-2-L1', 'MAIN-FL1-DRY-B-10-L1', None]


def test_get_open_orders_flags_ready_vs_awaiting_stock(mock_db):
    """Verify `get_open_orders()` excludes shipped orders and accurately marks stock readiness."""
    # Inv 1001: 10 units (<= 87 on hand -> READY)
    orders.submit_order(_sample_quote(qty=10), None, 2520.0, '2030-01-10')
    # Inv 1002: 100 units (> 87 on hand -> AWAITING STOCK)
    orders.submit_order(_sample_quote(qty=100), None, 25200.0, '2030-04-28')
    # Inv 1003: 5 units, then ship it immediately so it leaves the open queue
    orders.submit_order(_sample_quote(qty=5), None, 1260.0, '2030-01-09')
    assert fulfillment.fulfill_order(1003) is True

    open_orders = fulfillment.get_open_orders()
    assert len(open_orders) == 2
    assert open_orders[0]['invoice_number'] == 1001
    assert open_orders[0]['is_ready'] == 1
    assert open_orders[1]['invoice_number'] == 1002
    assert open_orders[1]['is_ready'] == 0


def test_display_open_orders_and_pick_ticket(mock_db, capsys):
    """Verify `display_open_orders()` and `display_pick_ticket()` handle empty, ready, and short cases."""
    # Empty open orders queue + missing pick ticket
    fulfillment.display_open_orders()
    fulfillment.display_pick_ticket(9999)
    empty_out = capsys.readouterr().out
    assert "No open (allocated) orders" in empty_out
    assert "Invoice #9999 not found" in empty_out

    # Submit one ready order (10) and one backordered order (100)
    orders.submit_order(_sample_quote(qty=10), None, 2520.0, '2030-01-10')
    orders.submit_order(_sample_quote(qty=100), None, 25200.0, '2030-04-28')

    fulfillment.display_open_orders()
    queue_out = capsys.readouterr().out
    assert "READY TO SHIP" in queue_out
    assert "AWAITING STOCK" in queue_out

    fulfillment.display_pick_ticket(1002)
    ticket_out = capsys.readouterr().out
    assert "WAREHOUSE PICK TICKET: INV #1002" in ticket_out
    assert "[UNSLOTTED]" in ticket_out
    assert "SHORT (87 on hand)" in ticket_out


def test_fulfill_and_cancel_missing_invoice(mock_db, capsys):
    """Verify `fulfill_order()` and `cancel_order()` return False for non-existent invoices."""
    assert fulfillment.fulfill_order(9999) is False
    assert fulfillment.cancel_order(9999) is False
    assert "not found" in capsys.readouterr().out


def test_fulfillment_menu_routes_all_options(capsys):
    """Verify `fulfillment_menu()` dispatches options 01-04 (including cancel abort/confirm) and 99."""
    inputs = ['01', '02', '1001', '03', '1001', '04', '1001', 'n', '04', '1001', 'y', 'bad', '99']

    with patch('builtins.input', side_effect=inputs), \
         patch('fulfillment.display_open_orders') as mock_open, \
         patch('fulfillment.display_pick_ticket') as mock_pick, \
         patch('fulfillment.fulfill_order') as mock_ship, \
         patch('fulfillment.cancel_order') as mock_cancel:
        fulfillment.fulfillment_menu()

    mock_open.assert_called_once()
    mock_pick.assert_called_once_with('1001')
    mock_ship.assert_called_once_with('1001')
    mock_cancel.assert_called_once_with('1001')
    out = capsys.readouterr().out
    assert "Cancellation aborted" in out
    assert "Invalid selection" in out


def test_fulfillment_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` handling and transactional rollbacks across `fulfillment.py`."""
    import database

    c_open = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: c_open)
    assert fulfillment.get_open_orders() == []
    assert c_open.closed is True

    c_pick = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: c_pick)
    assert fulfillment.get_pick_ticket_data(1001) == (None, None)
    assert c_pick.closed is True

    c_ship = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: c_ship)
    assert fulfillment.fulfill_order(1001) is False
    assert c_ship.rollback_calls == 1
    assert c_ship.closed is True

    c_cancel = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: c_cancel)
    assert fulfillment.cancel_order(1001) is False
    assert c_cancel.rollback_calls == 1
    assert c_cancel.closed is True

    out = capsys.readouterr().out
    assert "Fulfillment failed! Changes rolled back." in out
    assert "Cancellation failed! Changes rolled back." in out


