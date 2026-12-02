"""
Unit Tests for Order Submission & Landed Cost Locking (`orders.submit_order`).

Verifies that finalizing an order permanently locks the calculated fully landed
cost (`base_cost + avg_freight_cost`) into `order_items.cost_at_sale` for both
hero-only orders and orders bundled with accessories.
"""

import sqlite3
from datetime import datetime
import orders
import customers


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
