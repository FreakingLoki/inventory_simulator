"""
Unit Tests for Order Submission & Landed Cost Locking (`orders.submit_order`).

Verifies that finalizing an order permanently locks the calculated fully landed
cost (`base_cost + avg_freight_cost`) into `order_items.cost_at_sale` for both
hero-only orders and orders bundled with accessories.
"""

from datetime import datetime
import orders


def test_submit_order_hero_only(mock_db):
    """Verify submitting a hero-only order locks in its landed cost in `order_items`."""
    # 1. Construct a hero-only quote payload with known base and freight costs
    quote_data = {
        'hero': {
            'id': 100001,
            'price': 252.0,
            'base_cost': 150.0,
            'avg_freight_cost': 15.0
        },
        'quantity': 10,
        'accessories': "None"
    }

    # 2. Prepare a dummy customer profile and order metadata
    customer = {'account_number': 1001, 'unpaid_balance': 0.0}
    grand_total = 2520.0  # 10 * $252.00
    order_date = datetime.now().strftime('%Y-%m-%d')

    # 3. Execute the transactional order submission
    orders.submit_order(quote_data, customer, grand_total, order_date)

    # 4. Verify `cost_at_sale` locked in Base Cost ($150) + Avg Freight ($15) = $165
    cursor = mock_db.cursor()
    cursor.execute("SELECT cost_at_sale FROM order_items WHERE product_id = 100001")
    cost_at_sale = cursor.fetchone()[0]

    assert cost_at_sale == 165.0

    # 5. Verify Soft Allocation preserved physical on-hand stock and logged order as ALLOCATED
    cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (87, 10)
    cursor.execute("SELECT order_status FROM orders WHERE invoice_number = 1001")
    assert cursor.fetchone()[0] == 'ALLOCATED'


def test_submit_order_with_accessories(mock_db):
    """Verify submitting an order with accessories locks in landed costs for every line item."""
    # 1. Construct a quote payload containing both a hero item and a bundled accessory
    quote_data = {
        'hero': {
            'id': 100001,
            'price': 252.0,
            'base_cost': 150.0,
            'avg_freight_cost': 15.0
        },
        'quantity': 10,
        'accessories': [
            {
                'id': 100002,  # Simulated accessory item (Roofing Nails)
                'price': 50.0,
                'base_cost': 30.0,
                'avg_freight_cost': 5.0,
                'quantity_multiplier': 0.1  # 1 box required per 10 units of hero product
            }
        ]
    }

    # Seed the simulated accessory product and its inventory record in the mock database
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost) 
        VALUES (100002, 1, 2, 'Roofing Nails', 'Universal', 'Box', 50.0, 30.0, 5.0);
    """)
    cursor.execute("""
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date)
        VALUES (100002, 100, 0, NULL);
    """)
    mock_db.commit()

    # 2. Prepare dummy customer and order totals
    customer = {'account_number': 1001, 'unpaid_balance': 0.0}
    grand_total = 2570.0  # $2,520 hero + $50 accessory
    order_date = datetime.now().strftime('%Y-%m-%d')

    # 3. Execute the transactional order submission
    orders.submit_order(quote_data, customer, grand_total, order_date)

    # 4. Verify locked-in landed costs for both hero and accessory line items
    cursor.execute("SELECT product_id, cost_at_sale FROM order_items")
    results = cursor.fetchall()

    # Map product_id -> cost_at_sale for concise assertions
    costs = {row[0]: row[1] for row in results}

    assert costs[100001] == 165.0  # Hero: $150 base + $15 freight
    assert costs[100002] == 35.0   # Accessory: $30 base + $5 freight


def test_submit_order_guest_creates_reserved_guest_account(mock_db):
    """Verify Guest orders succeed with foreign keys enabled by ensuring account #0 exists."""
    quote_data = {
        'hero': {
            'id': 100001,
            'price': 252.0,
            'base_cost': 150.0,
            'avg_freight_cost': 15.0
        },
        'quantity': 5,
        'accessories': "None"
    }
    order_date = datetime.now().strftime('%Y-%m-%d')

    # Execute Guest checkout (customer=None)
    orders.submit_order(quote_data, None, 1260.0, order_date)

    cursor = mock_db.cursor()
    cursor.execute("SELECT account_number, customer_name FROM customers WHERE account_number = 0")
    guest_row = cursor.fetchone()
    assert guest_row == (0, 'GUEST')

    cursor.execute("SELECT account_number FROM orders")
    order_row = cursor.fetchone()
    assert order_row == (0,)


def test_submit_order_multi_line_cart(mock_db):
    """Verify submitting a mixed multi-line cart locks landed costs and allocates every SKU on one invoice."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost)
        VALUES (200001, 1, 1, 'Spray Foam Can', 'Universal', 'Can', 20.0, 10.0, 2.0);
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date)
        VALUES (200001, 50, 0, 0, NULL);
    """)
    mock_db.commit()

    cart = {
        'items': [
            {
                'id': 100001, 'name': 'Double-4 Siding', 'price': 252.0,
                'base_cost': 150.0, 'avg_freight_cost': 15.0, 'quantity': 4,
            },
            {
                'id': 200001, 'name': 'Spray Foam Can', 'price': 20.0,
                'base_cost': 10.0, 'avg_freight_cost': 2.0, 'quantity': 6,
            },
            {
                'id': 200001, 'name': 'Spray Foam Can', 'price': 20.0,
                'base_cost': 10.0, 'avg_freight_cost': 2.0, 'quantity': 4,
            },
        ]
    }
    customer = {'account_number': 1001, 'unpaid_balance': 0.0}
    orders.submit_order(cart, customer, 1208.0, datetime.now().strftime('%Y-%m-%d'))

    cursor.execute("SELECT product_id, quantity, price_at_sale, cost_at_sale FROM order_items ORDER BY product_id")
    rows = cursor.fetchall()
    assert rows == [
        (100001, 4.0, 252.0, 165.0),
        (200001, 10.0, 20.0, 12.0),  # Merged 6 + 4
    ]
    cursor.execute("SELECT product_id, quantity_allocated FROM inventory_status ORDER BY product_id")
    assert cursor.fetchall() == [(100001, 4), (200001, 10)]

