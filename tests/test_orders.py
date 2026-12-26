"""
Unit Tests for Order Feasibility, Quote Actions, and Invoice History (`orders.py`).

Verifies feasibility outcomes (`READY NOW`, `DELAY REQUIRED`, `REJECTED`) across
hero and accessory items with Soft Allocation awareness, `start_quote_flow()` and
`handle_quote_actions()` interactive gates, and invoice/sales ledger reporting.
"""

from datetime import datetime
from unittest.mock import patch
import orders


def test_order_feasibility_ready_now(mock_db):
    """Verify an order covered entirely by on-hand stock is approved for today's date."""
    quote_data = {
        'hero': {
            'id': 100001,
            'name': 'Double-4 Siding',
            'inventory': 87,
            'incoming': 62,
            'restock_date': '2030-04-28'
        },
        'quantity': 50,
        'accessories': "None"
    }

    is_possible, order_date, status = orders.check_order_feasibility(quote_data)

    assert is_possible is True
    assert status == "READY NOW"
    assert order_date == datetime.now().strftime('%Y-%m-%d')


def test_order_feasibility_push_date(mock_db):
    """Verify an order exceeding on-hand stock but covered by incoming stock pushes to restock ETA."""
    quote_data = {
        'hero': {
            'id': 100001,
            'name': 'Double-4 Siding',
            'inventory': 87,
            'incoming': 62,
            'restock_date': '2030-04-28'
        },
        'quantity': 100,  # Exceeds 87 on-hand, but fits within 87 + 62 = 149 total
        'accessories': "None"
    }

    is_possible, order_date, status = orders.check_order_feasibility(quote_data)

    assert is_possible is True
    assert status == "DELAY REQUIRED"
    assert order_date == '2030-04-28'


def test_order_feasibility_rejected(mock_db):
    """Verify an order exceeding combined on-hand and incoming stock is rejected."""
    quote_data = {
        'hero': {
            'id': 100001,
            'name': 'Double-4 Siding',
            'inventory': 87,
            'incoming': 62,
            'restock_date': '2030-04-28'
        },
        'quantity': 200,  # Exceeds 87 + 62 = 149 maximum fulfillable units
        'accessories': "None"
    }

    is_possible, order_date, status = orders.check_order_feasibility(quote_data)

    assert is_possible is False
    assert "REJECTED" in status


def test_order_feasibility_accounts_for_allocated_stock(mock_db):
    """Verify Available-To-Promise checks subtract `allocated` from `inventory` to prevent double-selling."""
    # 87 on hand - 50 allocated = 37 available now; + 62 incoming = 99 total ATP
    base_hero = {
        'id': 100001,
        'name': 'Double-4 Siding',
        'inventory': 87,
        'allocated': 50,
        'incoming': 62,
        'restock_date': '2030-04-28',
    }

    # 30 <= 37 available now -> READY NOW
    possible, _, status = orders.check_order_feasibility({'hero': base_hero, 'quantity': 30, 'accessories': "None"})
    assert possible is True
    assert status == "READY NOW"

    # 60 > 37 available now, but <= 99 total ATP -> DELAY REQUIRED
    possible, order_date, status = orders.check_order_feasibility({'hero': base_hero, 'quantity': 60, 'accessories': "None"})
    assert possible is True
    assert status == "DELAY REQUIRED"
    assert order_date == '2030-04-28'

    # 120 > 99 total ATP -> REJECTED (even though 120 < 87 + 62 raw stock)
    possible, _, status = orders.check_order_feasibility({'hero': base_hero, 'quantity': 120, 'accessories': "None"})
    assert possible is False
    assert "REJECTED" in status
    assert "50 allocated" in status


def test_order_feasibility_accessory_delay_and_rejection():
    """Verify accessories control push-date bottlenecking and hard rejections."""
    hero = {'id': 100001, 'name': 'Double-4 Siding', 'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28'}
    # Accessory needs 10*2=20; 10 available + 15 incoming = 25 -> DELAY to later accessory date (2030-06-15)
    delayed_acc = {'id': 100002, 'name': 'J-Channel', 'inventory': 10, 'allocated': 0, 'incoming': 15, 'restock_date': '2030-06-15', 'quantity_multiplier': 2.0}
    possible, order_date, status = orders.check_order_feasibility({'hero': hero, 'quantity': 10, 'accessories': [delayed_acc]})
    assert possible is True
    assert status == "DELAY REQUIRED"
    assert order_date == '2030-06-15'

    # Accessory needs 100*2=200 > 10 + 15 = 25 -> REJECTED
    short_acc = {'id': 100002, 'name': 'J-Channel', 'inventory': 10, 'allocated': 0, 'incoming': 15, 'restock_date': '2030-06-15', 'quantity_multiplier': 2.0}
    possible, _, status = orders.check_order_feasibility({'hero': hero, 'quantity': 100, 'accessories': [short_acc]})
    assert possible is False
    assert "REJECTED: 'J-Channel'" in status


# --- Invoice & Sales Ledger History Tests ---

def _seed_sample_orders(mock_db):
    """Seed one registered customer order (SHIPPED) and one Guest order (ALLOCATED)."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (0, 'GUEST', 0.0, 0.0),
               (1001, 'Delta Lumber', 10000.0, 2520.0);

        INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date)
        VALUES (1001, 1001, '2030-01-10', 'SHIPPED', '2030-01-12'),
               (1002, 0, '2030-02-01', 'ALLOCATED', NULL);

        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
        VALUES (1001, 100001, 10, 252.0, 165.0),
               (1002, 100001, 5, 252.0, 165.0);
    """)
    mock_db.commit()


def test_get_and_display_invoice_and_ledger(mock_db, capsys):
    """Verify invoice lookups, formatted receipts, and sales ledger rendering."""
    _seed_sample_orders(mock_db)

    # Non-existent invoice
    assert orders.get_invoice_data(9999) is None
    orders.display_invoice(None)
    assert "No invoice data" in capsys.readouterr().out

    # Registered shipped invoice
    inv_1001 = orders.get_invoice_data(1001)
    assert inv_1001 is not None
    orders.display_invoice(inv_1001)
    out_1001 = capsys.readouterr().out
    assert "INVOICE: #1001" in out_1001
    assert "Status: SHIPPED" in out_1001
    assert "Shipped: 2030-01-12" in out_1001
    assert "Customer: Delta Lumber" in out_1001
    assert "2,520.00" in out_1001

    # Recent orders summary + ledger display
    summary = orders.get_recent_orders_summary()
    assert [row['invoice_number'] for row in summary] == [1002, 1001]
    assert summary[0]['customer'] == 'GUEST'
    assert summary[0]['status'] == 'ALLOCATED'

    orders.display_order_ledger(summary)
    ledger_out = capsys.readouterr().out
    assert "SALES LEDGER / ORDER HISTORY" in ledger_out
    assert "Delta Lumber" in ledger_out
    assert "GUEST" in ledger_out


def test_order_history_manager_flows(mock_db, capsys):
    """Verify `order_history_manager()` handles empty state, invoice drill-down, missing ID, and quit."""
    # Empty history exits cleanly
    orders.order_history_manager()
    assert "No order history found" in capsys.readouterr().out

    # Seed orders and test: inspect 1001 -> press enter -> enter invalid 9999 -> 'q' to quit
    _seed_sample_orders(mock_db)
    with patch('builtins.input', side_effect=['1001', '', '9999', 'q']):
        orders.order_history_manager()
    out = capsys.readouterr().out
    assert "INVOICE: #1001" in out
    assert "Invoice #9999 not found" in out


# --- Interactive Quote Flow & Action Gates Tests ---

def test_start_quote_flow_guards_and_delegation(capsys):
    """Verify `start_quote_flow()` warns on missing customer and delegates Guest cart to `handle_cart_actions()`."""
    # Invalid customer account number warns and returns without opening a cart
    with patch('builtins.input', side_effect=['9999']), \
         patch('customers.find_customer', return_value=None), \
         patch('orders.handle_cart_actions') as mock_cart_actions:
        orders.start_quote_flow()
    assert "Customer Account #9999 not found" in capsys.readouterr().out
    mock_cart_actions.assert_not_called()

    # Valid Guest ('0') initializes an empty cart and delegates to handle_cart_actions
    with patch('builtins.input', side_effect=['0']), \
         patch('orders.handle_cart_actions') as mock_cart_actions:
        orders.start_quote_flow()
    mock_cart_actions.assert_called_once()
    cart_arg, cust_arg = mock_cart_actions.call_args.args
    assert cart_arg == {'items': [], 'warnings': []}
    assert cust_arg is None


def test_handle_quote_actions_gates_and_discard(mock_db, capsys):
    """Verify credit check, stock check, push-date cancellation, modify stub, and discard."""
    quote_data = {
        'hero': {
            'id': 100001, 'brand': 'Vertex Premium', 'name': 'Double-4 Siding',
            'sub_type': 'Snow White', 'unit': 'Square', 'price': 252.0,
            'base_cost': 150.0, 'avg_freight_cost': 15.0,
            'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28',
        },
        'quantity': 100,  # Exceeds 87 on hand -> triggers push-date prompt
        'accessories': [{'id': 100002, 'brand': 'Vertex Premium', 'name': 'J-Channel', 'price': 10.0, 'base_cost': 5.0, 'avg_freight_cost': 1.0, 'inventory': 200, 'allocated': 0, 'incoming': 0, 'restock_date': None, 'quantity_multiplier': 1.0}],
        'warnings': [],
    }
    low_credit_customer = {'account_number': 1001, 'customer_name': 'Delta', 'credit_limit': 1000.0, 'unpaid_balance': 0.0}

    # 1. Credit denied -> '02' modify quote ('04' done) -> '03' + 'y' discard
    with patch('builtins.input', side_effect=['01', '02', '04', '03', 'y']):
        orders.handle_quote_actions(quote_data, low_credit_customer)
    out = capsys.readouterr().out
    assert "Credit Denied" in out
    assert "--- Modify Quote ---" in out
    assert "Quote discarded" in out

    # 2. Stock rejected -> '03' + 'y' discard
    impossible_quote = dict(quote_data, quantity=500)
    with patch('builtins.input', side_effect=['01', '03', 'y']):
        orders.handle_quote_actions(impossible_quote, None)
    assert "ORDER BLOCKED" in capsys.readouterr().out

    # 3. Push-date prompt: decline ('n'), then accept ('y') -> submits order
    with patch('builtins.input', side_effect=['01', 'n', '01', 'y']), \
         patch('orders.submit_order') as mock_submit:
        orders.handle_quote_actions(quote_data, None)
    assert "Order cancelled by user" in capsys.readouterr().out
    mock_submit.assert_called_once()


def test_modify_quote_updates_quantities_removes_accessories_and_refreshes_warnings(capsys):
    """Verify `modify_quote()` adjusts hero/accessory counts, removes items, and refreshes ATP warnings."""
    quote_data = {
        'hero': {
            'id': 100001, 'name': 'Double-4 Siding', 'unit': 'Square', 'price': 252.0,
            'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28',
        },
        'quantity': 100.0,
        'accessories': [
            {
                'id': 100002, 'name': 'J-Channel', 'price': 17.5,
                'inventory': 200, 'allocated': 0, 'incoming': 0, 'restock_date': None,
                'quantity_multiplier': 1.0,
            },
            {
                'id': 100003, 'name': 'Finish Trim', 'price': 20.0,
                'inventory': 200, 'allocated': 0, 'incoming': 0, 'restock_date': None,
                'quantity_multiplier': 0.5,
            },
        ],
        'warnings': ['MAIN ITEM: old warning'],
    }

    inputs = [
        '01', '-5',        # Reject non-positive hero qty
        '01', '50',        # Lower hero qty to 50 -> clears hero shortage warning
        '02', '1', '30',   # Edit J-Channel to 30 units (multiplier = 0.6)
        '03', '2',         # Remove Finish Trim
        '02', '1', '0',    # Set J-Channel to 0 -> removes last accessory -> accessories == "None"
        '03',              # Attempt remove when no accessories remain
        'bad',             # Invalid selection
        '04',              # Done
    ]
    with patch('builtins.input', side_effect=inputs):
        updated = orders.modify_quote(quote_data)

    out = capsys.readouterr().out
    assert "Quantity must be greater than zero" in out
    assert "Main quantity updated to 50" in out
    assert "Updated J-Channel to 30 units" in out
    assert "Removed Finish Trim" in out
    assert "Removed J-Channel" in out
    assert "No accessories on this quote" in out
    assert "Invalid selection" in out

    assert updated['quantity'] == 50.0
    assert updated['accessories'] == "None"
    assert updated['warnings'] == []


def test_cart_feasibility_aggregates_duplicate_skus():
    """Verify multi-line cart feasibility sums repeated SKU quantities across lines."""
    empty_ok, _, empty_msg = orders.check_order_feasibility({'items': []})
    assert empty_ok is False
    assert "no line items" in empty_msg

    # Two lines for #100001: 60 + 40 = 100 > 87 available, <= 87 + 62 incoming -> DELAY REQUIRED
    cart = {
        'items': [
            {'id': 100001, 'name': 'Double-4 Siding', 'quantity': 60, 'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28'},
            {'id': 100001, 'name': 'Double-4 Siding', 'quantity': 40, 'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28'},
        ]
    }
    possible, order_date, status = orders.check_order_feasibility(cart)
    assert possible is True
    assert status == "DELAY REQUIRED"
    assert order_date == '2030-04-28'


def test_handle_cart_actions_multi_item_checkout_and_editing(mock_db, capsys):
    """Verify `handle_cart_actions()` supports standalone + package items, editing, removal, and submit."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO categories (category_id, category_name) VALUES (2, 'Ceiling Tiles');
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 2, 'Tile');
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet)
        VALUES (200001, 1, 2, 'Acoustic Tile', 'White', 'Carton', 40.0, 22.0, 3.0, 24);
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date)
        VALUES (200001, 30, 0, 0, NULL);
    """)
    mock_db.commit()

    import quotes
    cart = quotes.create_empty_cart()
    fake_pkg = {
        'hero': quotes.fetch_product_for_cart(100001),
        'quantity': 5,
        'accessories': "None",
    }

    inputs = [
        '05',            # Guard: cannot submit empty cart
        '01', '200001', '4',  # Add standalone Acoustic Tile x4 ($160)
        '02', '100001',       # Add Siding package x5 ($1,260) via mocked generate_quote
        '03', '1', '6',       # Edit line 1 (Acoustic Tile) -> 6 ($240)
        '04', '2',            # Remove line 2 (Siding)
        '02', '100001',       # Re-add Siding package x5 ($1,260)
        '05',                 # Submit order (total = $1,500) -> Guest checkout
    ]
    with patch('builtins.input', side_effect=inputs), \
         patch('quotes.generate_quote', return_value=fake_pkg):
        orders.handle_cart_actions(cart, None)

    out = capsys.readouterr().out
    assert "Cannot submit an empty cart" in out
    assert "Added 4 Carton of Acoustic Tile" in out
    assert "Updated Acoustic Tile to 6" in out
    assert "Removed Double-4 Siding" in out
    assert "Invoice #1001 successfully logged" in out

    cursor.execute("SELECT product_id, quantity FROM order_items WHERE invoice_number = 1001 ORDER BY product_id")
    assert cursor.fetchall() == [(100001, 5.0), (200001, 6.0)]


def test_handle_cart_actions_guards_gates_and_modify_quote_edges(mock_db, capsys):
    """Verify empty submit guard, cart action error/gate branches, and `modify_quote()` error paths."""
    import quotes

    # 1. submit_order() rejects empty cart payload
    orders.submit_order({'items': []}, None, 0.0, '2030-01-01')
    assert "Cannot submit an empty order" in capsys.readouterr().out

    # 2. handle_cart_actions() guards: empty edit/remove, missing SKU, bad qty, blank pkg SKU,
    #    out-of-range/non-numeric/negative edits, edit-to-0 remove, invalid choice, discard 'y'
    cart = quotes.create_empty_cart()
    low_credit_customer = {
        'account_number': 1001, 'customer_name': 'Tight Credit',
        'credit_limit': 100.0, 'unpaid_balance': 0.0,
    }
    guard_inputs = [
        '03',                         # Empty cart edit guard
        '04',                         # Empty cart remove guard
        '01', '999999',               # Missing SKU
        '01', '100001', 'abc',        # Non-numeric qty
        '02', '',                     # Blank package SKU
        '01', '100001', '1',          # Add 1 siding ($252 > $100 credit limit)
        '03', '99',                   # Edit out-of-range
        '03', 'abc',                  # Edit non-numeric index
        '03', '1', '-5',              # Edit negative qty
        '05',                         # Gate 1: Credit Denied
        '03', '1', '0',               # Edit qty to 0 -> removes line
        '01', '100001', '1',          # Re-add 1 siding
        '04', '99',                   # Remove out-of-range
        '04', 'abc',                  # Remove non-numeric index
        'bad_choice',                 # Invalid menu selection
        '06', 'y',                    # Discard cart
    ]
    with patch('builtins.input', side_effect=guard_inputs):
        orders.handle_cart_actions(cart, low_credit_customer)
    out = capsys.readouterr().out
    assert "Cart is empty" in out
    assert "Product ID '999999' not found" in out
    assert "Invalid numeric quantity" in out
    assert "Invalid Product ID" in out
    assert "Selection out of range" in out
    assert "Invalid numeric entry" in out
    assert "Quantity cannot be negative" in out
    assert "Credit Denied" in out
    assert "Removed Double-4 Siding from cart" in out
    assert "Invalid selection" in out
    assert "Cart discarded" in out

    # 3. handle_cart_actions() Gate 2 (stock blocked) and Gate 3 (push-date declined then accepted)
    siding = quotes.fetch_product_for_cart(100001)  # 87 on-hand, 62 incoming -> 149 max ATP
    gate_cart = quotes.create_empty_cart()
    quotes.add_line_to_cart(gate_cart, siding, 200)  # Exceeds 149 ATP -> blocked

    gate_inputs = [
        '05',                         # Gate 2: ORDER BLOCKED
        '03', '1', '100',             # Reduce to 100 -> exceeds 87 on-hand, fits ATP (149)
        '05', 'n',                    # Gate 3: push-date declined
        '05', 'y',                    # Gate 3: push-date accepted -> submits
    ]
    with patch('builtins.input', side_effect=gate_inputs):
        orders.handle_cart_actions(gate_cart, None)
    gate_out = capsys.readouterr().out
    assert "ORDER BLOCKED" in gate_out
    assert "Order cancelled by user" in gate_out
    assert "Invoice #1001 successfully logged" in gate_out

    # 4. modify_quote() ValueError, out-of-range, and negative quantity branches
    quote_data = {
        'hero': {
            'id': 100001, 'name': 'Double-4 Siding', 'unit': 'Square', 'price': 252.0,
            'inventory': 87, 'allocated': 0, 'incoming': 62, 'restock_date': '2030-04-28',
        },
        'quantity': 10.0,
        'accessories': [
            {
                'id': 100002, 'name': 'J-Channel', 'price': 17.5,
                'inventory': 50, 'allocated': 0, 'incoming': 0, 'restock_date': None,
                'quantity_multiplier': 1.0,
            },
        ],
        'warnings': [],
    }
    mod_inputs = [
        '01', 'abc',                  # Hero qty ValueError
        '02', '99',                   # Edit acc out of range
        '02', '1', '-2',              # Edit acc negative qty
        '02', 'abc',                  # Edit acc ValueError
        '03', '99',                   # Remove acc out of range
        '03', 'abc',                  # Remove acc ValueError
        '04',                         # Done
    ]
    with patch('builtins.input', side_effect=mod_inputs):
        orders.modify_quote(quote_data)
    mod_out = capsys.readouterr().out
    assert "Invalid numeric entry" in mod_out
    assert "Selection out of range" in mod_out
    assert "Quantity cannot be negative" in mod_out


def test_orders_db_error_rollback_and_fallbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback/cleanup in `submit_order()` and safe returns on reads."""
    import database

    submit_conn = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: submit_conn)
    with patch('orders.get_next_invoice_number', return_value=1001):
        orders.submit_order(
            {'items': [{'id': 100001, 'name': 'Siding', 'price': 252.0, 'quantity': 1}]},
            None, 252.0, '2030-01-01',
        )
    assert submit_conn.rollback_calls == 1
    assert submit_conn.closed is True

    inv_conn = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: inv_conn)
    assert orders.get_invoice_data(1001) is None
    assert inv_conn.closed is True

    sum_conn = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: sum_conn)
    assert orders.get_recent_orders_summary() is None
    assert sum_conn.closed is True

    out = capsys.readouterr().out
    assert "Changes rolled back" in out
    assert "Error fetching invoice data" in out
    assert "Database Error" in out


