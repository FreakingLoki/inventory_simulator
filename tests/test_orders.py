"""
Unit Tests for Order Feasibility & Push-Date Logic (`orders.check_order_feasibility`).

Verifies the three fulfillment outcomes: immediate approval ('READY NOW'),
backorder deferral to an incoming restock ETA ('DELAY REQUIRED'), and hard
rejection ('REJECTED') when total demand exceeds on-hand plus incoming stock.
"""

from datetime import datetime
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
