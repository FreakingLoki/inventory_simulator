"""
Unit Tests for Business Analysis & KPI Dashboard (`analytics.py`).

Verifies every pure JSON-serializable service function against a rich
multi-category, multi-brand, multi-customer dataset (including cancelled orders,
dead stock, backorder exposure, AR aging buckets, PO freight ratios, and cycle
count variances), CSV export utilities, CLI display helpers, and menu routing.
"""

import csv
import json
from unittest.mock import patch
import pytest
import analytics


def _seed_analytics_dataset(mock_db):
    """Seed comprehensive operational data across all WMS tables for KPI assertions."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO brands (brand_id, brand_name) VALUES (2, 'Apex Roofing');
        INSERT INTO categories (category_id, category_name) VALUES (2, 'Roofing');
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 2, 'Hero');

        INSERT INTO products (
            product_id, brand_id, sub_category_id, product_name, sub_type,
            unit, unit_price, base_cost, avg_freight_cost, units_per_pallet
        )
        VALUES
            (200001, 2, 2, 'Arch Shingles', 'Charcoal', 'Bundle', 50.0, 30.0, 5.0, 36),
            (200002, 2, 2, 'Dead Stock Roll', 'Black', 'Roll', 80.0, 40.0, 4.0, 20);

        INSERT INTO inventory_status (
            product_id, quantity_on_hand, quantity_allocated,
            quantity_incoming, expected_restock_date, reorder_point
        )
        VALUES
            -- #100001 already seeded: on_hand=87, alloc=0, incoming=62, base=150, freight=15, rop=20
            (200001, 10, 25, 30, '2026-12-28', 20),  -- Backordered: deficit 15
            (200002, 5, 0, 0, NULL, 10);             -- Dead stock & low stock (5 < 10)

        -- Customers: 1001 high-risk 90% util aged 45d; 1002 current; 1003 no payment aged
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date)
        VALUES
            (0, 'GUEST', 0.0, 0.0, NULL),
            (1001, 'Delta Builders', 10000.0, 9000.0, '2026-11-10'),
            (1002, 'Prime Homes', 5000.0, 0.0, '2026-12-20'),
            (1003, 'New Account Co', 2000.0, 500.0, NULL);

        -- Orders:
        -- 1001 SHIPPED (Nov 2026, 2 days to ship): 10 x #100001 (Rev 2520, COGS 1650)
        -- 1002 ALLOCATED READY (Dec 2026): 5 x #100001 (Rev 1260, COGS 825)
        -- 1003 ALLOCATED AWAITING (Dec 2026): 20 x #200001 (Rev 1000, COGS 700; 10 on hand < 20)
        -- 1004 CANCELLED (excluded from revenue/margins!)
        INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date)
        VALUES
            (1001, 1001, '2026-11-15', 'SHIPPED', '2026-11-17'),
            (1002, 1002, '2026-12-05', 'ALLOCATED', NULL),
            (1003, 1003, '2026-12-10', 'ALLOCATED', NULL),
            (1004, 1001, '2026-12-12', 'CANCELLED', NULL);

        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
        VALUES
            (1001, 100001, 10, 252.0, 165.0),
            (1002, 100001, 5, 252.0, 165.0),
            (1003, 200001, 20, 50.0, 35.0),
            (1004, 200001, 100, 50.0, 35.0);

        -- Purchase Orders (1 active, 1 received, 1 cancelled excluded)
        INSERT INTO purchase_orders (po_number, brand_id, order_date, expected_delivery_date, status, total_freight_cost, received_date)
        VALUES
            (5001, 1, '2026-11-01', '2026-11-10', 'RECEIVED', 200.0, '2026-11-10'),
            (5002, 2, '2026-12-01', '2026-12-28', 'OPEN', 100.0, NULL),
            (5003, 2, '2026-12-02', '2026-12-20', 'CANCELLED', 50.0, NULL);

        INSERT INTO po_items (po_number, product_id, quantity_ordered, quantity_received, unit_cost)
        VALUES
            (5001, 100001, 10, 10, 150.0), -- $1,500 merch + $200 freight
            (5002, 200001, 30, 0, 30.0),   -- $900 merch + $100 freight
            (5003, 200002, 50, 0, 40.0);   -- cancelled, excluded

        -- Audit Cycle Count Books & Items: 1 exact, 1 shrink (-2 @ $165 = -$330)
        INSERT INTO cycle_count_books (book_id, book_name, strategy, scope_filter, blind_mode, status, created_at, completed_at)
        VALUES
            (1, 'Q4 Audit', 'RANDOM', 'Sample 2', 1, 'COMPLETED', '2026-12-01 09:00:00', '2026-12-01 10:00:00'),
            (2, 'Open Audit', 'ZONE', 'Aisle A', 1, 'OPEN', '2026-12-20 09:00:00', NULL);

        INSERT INTO cycle_count_items (book_id, product_id, expected_qty, counted_qty, variance, unit_landed_cost, counted_at)
        VALUES
            (1, 100001, 89, 87, -2, 165.0, '2026-12-01 09:30:00'),
            (1, 200001, 10, 10, 0, 35.0, '2026-12-01 09:45:00');
    """)
    mock_db.commit()


def test_executive_kpis_and_json_serializable(mock_db):
    """Verify `get_executive_kpis()` calculates exact cross-domain KPIs and is JSON-serializable."""
    _seed_analytics_dataset(mock_db)

    kpis = analytics.get_executive_kpis()
    json.dumps(kpis)  # Must be strictly JSON-serializable for web API reuse

    assert kpis['total_orders'] == 3
    assert kpis['shipped_orders'] == 1
    assert kpis['open_allocated_orders'] == 2
    assert kpis['cancelled_orders'] == 1
    assert kpis['total_revenue'] == 4780.0
    assert kpis['total_landed_cogs'] == 3175.0
    assert kpis['gross_profit'] == 1605.0
    assert kpis['gross_margin_pct'] == 33.6
    assert kpis['avg_days_to_ship'] == 2.0
    assert kpis['ready_to_ship_orders'] == 1
    assert kpis['awaiting_stock_orders'] == 1
    assert kpis['order_fill_rate_pct'] == 50.0
    # Valuation: 87*165 + 10*35 + 5*44 = 14355 + 350 + 220 = 14925.0
    assert kpis['inventory_asset_value'] == 14925.0
    # Both #200001 (10-25+30=15 < 20) and #200002 (5-0+0=5 < 10) are below reorder point
    assert kpis['low_stock_skus'] == 2
    assert kpis['total_receivables'] == 9500.0
    assert kpis['total_credit_extended'] == 17000.0
    assert kpis['active_pos'] == 1
    assert kpis['total_po_merchandise_spend'] == 2400.0
    assert kpis['total_po_freight_spend'] == 300.0
    assert kpis['cycle_count_accuracy_pct'] == 50.0
    assert kpis['net_audit_variance_dollars'] == -330.0

    # Date filter: December only (orders 1002 + 1003; excludes 1001 & cancelled 1004)
    dec_kpis = analytics.get_executive_kpis(start_date='2026-12-01', end_date='2026-12-31')
    assert dec_kpis['total_orders'] == 2
    assert dec_kpis['total_revenue'] == 2260.0

    with pytest.raises(ValueError):
        analytics.get_executive_kpis(start_date='12/01/2026')


def test_margin_breakdowns_and_monthly_trend(mock_db):
    """Verify margin breakdowns across all 4 dimensions and chronological monthly rollups."""
    _seed_analytics_dataset(mock_db)

    with pytest.raises(ValueError):
        analytics.get_gross_margin_breakdown('invalid_dim')

    by_cat = analytics.get_gross_margin_breakdown('category')
    json.dumps(by_cat)
    assert [r['label'] for r in by_cat] == ['Siding', 'Roofing']
    assert by_cat[0]['revenue'] == 3780.0
    assert by_cat[0]['gross_profit'] == 1305.0
    assert by_cat[1]['revenue'] == 1000.0

    by_brand = analytics.get_gross_margin_breakdown('brand', limit=1)
    assert len(by_brand) == 1
    assert by_brand[0]['label'] == 'Vertex Premium'

    by_sku = analytics.get_gross_margin_breakdown('sku')
    assert len(by_sku) == 2

    by_cust = analytics.get_gross_margin_breakdown('customer')
    assert by_cust[0]['label'] == 'Delta Builders'

    trend = analytics.get_monthly_sales_trend()
    json.dumps(trend)
    assert [t['month'] for t in trend] == ['2026-11', '2026-12']
    assert trend[0]['revenue'] == 2520.0
    assert trend[1]['revenue'] == 2260.0


def test_inventory_ar_purchasing_and_audit_services(mock_db):
    """Verify inventory valuation, AR aging buckets, purchasing spend, and audit KPIs."""
    _seed_analytics_dataset(mock_db)

    inv = analytics.get_inventory_valuation_and_movers(top_n=5)
    json.dumps(inv)
    assert inv['summary']['total_landed_value'] == 14925.0
    assert inv['top_movers'][0]['product_id'] == 100001
    assert [d['product_id'] for d in inv['dead_stock']] == [200002]
    assert [b['product_id'] for b in inv['backorder_exposure']] == [200001]
    assert inv['backorder_exposure'][0]['deficit'] == 15

    ar = analytics.get_ar_credit_report(as_of_date='2026-12-25')
    json.dumps(ar)
    assert ar['summary']['customer_count'] == 3
    assert ar['summary']['high_risk_count'] == 1
    buckets = {a['customer_name']: a['aging_bucket'] for a in ar['accounts']}
    assert buckets == {
        'Delta Builders': '31-60d',
        'New Account Co': 'NO PAYMENT',
        'Prime Homes': 'CURRENT',
    }
    # Verify remaining aging buckets (0-30d, 61-90d, 90+d)
    assert analytics.get_ar_credit_report(as_of_date='2026-11-25')['accounts'][0]['aging_bucket'] == '0-30d'
    assert analytics.get_ar_credit_report(as_of_date='2027-01-20')['accounts'][0]['aging_bucket'] == '61-90d'
    assert analytics.get_ar_credit_report(as_of_date='2027-03-01')['accounts'][0]['aging_bucket'] == '90+d'

    pa = analytics.get_purchasing_and_audit_kpis()
    json.dumps(pa)
    assert pa['purchasing_summary']['total_pos'] == 2
    assert pa['purchasing_summary']['total_landed_spend'] == 2700.0
    assert pa['audit_summary']['shrinkage_units'] == 2
    assert pa['audit_summary']['shrinkage_dollars'] == 330.0
    assert pa['audit_summary']['open_books'] == 1
    assert pa['audit_summary']['completed_books'] == 1


def test_csv_export_and_cli_displays(mock_db, tmp_path, capsys):
    """Verify CSV exports, empty-state display helpers, interactive export, and menu routing."""
    # Empty-state displays before seeding orders
    analytics.display_margin_report('category')
    analytics.display_monthly_trend()
    analytics.display_inventory_valuation_report()
    analytics.display_purchasing_audit_report()
    assert analytics.export_rows_to_csv([], 'empty.csv', output_dir=str(tmp_path)) is None

    _seed_analytics_dataset(mock_db)

    # Direct CSV export
    rows = analytics.get_gross_margin_breakdown('category')
    out_file = analytics.export_rows_to_csv(rows, 'cat_margins', output_dir=str(tmp_path))
    assert out_file is not None and out_file.endswith('cat_margins.csv')
    with open(out_file, 'r', encoding='utf-8') as f:
        parsed = list(csv.DictReader(f))
    assert len(parsed) == 2
    assert parsed[0]['label'] == 'Siding'

    # Interactive export (invalid then valid option 08)
    with patch('builtins.input', side_effect=['bad', '08']):
        assert analytics.export_report_interactive(output_dir=str(tmp_path)) is None
        exported = analytics.export_report_interactive(output_dir=str(tmp_path))
    assert exported is not None and exported.endswith('executive_kpis.csv')

    # Populated displays
    analytics.display_executive_dashboard()
    analytics.display_margin_report('brand')
    analytics.display_monthly_trend()
    analytics.display_inventory_valuation_report()
    analytics.display_ar_credit_report()
    analytics.display_purchasing_audit_report()
    out = capsys.readouterr().out
    assert "EXECUTIVE WMS & FINANCIAL KPI DASHBOARD" in out
    assert "Delta Builders" in out
    assert "Dead Stock Roll" in out
    assert "Cycle Count Audit Accuracy" in out

    # Menu routing (01-10, invalid, 99)
    menu_inputs = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', 'bad', '99']
    with patch('builtins.input', side_effect=menu_inputs), \
         patch('analytics.display_executive_dashboard') as m1, \
         patch('analytics.display_margin_report') as m_margin, \
         patch('analytics.display_monthly_trend') as m6, \
         patch('analytics.display_inventory_valuation_report') as m7, \
         patch('analytics.display_ar_credit_report') as m8, \
         patch('analytics.display_purchasing_audit_report') as m9, \
         patch('analytics.export_report_interactive') as m10:
        analytics.analytics_menu()

    m1.assert_called_once()
    assert m_margin.call_count == 4
    m6.assert_called_once()
    m7.assert_called_once()
    m8.assert_called_once()
    m9.assert_called_once()
    m10.assert_called_once()
    assert "Invalid selection" in capsys.readouterr().out


def test_analytics_db_errors_empty_export_and_bad_aging_date(mock_db, monkeypatch, failing_db_factory, tmp_path, capsys):
    """Verify invalid `last_payment_date` aging fallback, empty export, and DB error handlers in `analytics.py`."""
    import database

    # Invalid last_payment_date falls back safely to 'NO PAYMENT'
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date)
        VALUES (1009, 'Bad Date Co', 5000.0, 500.0, 'not-a-date')
    """)
    mock_db.commit()
    ar = analytics.get_ar_credit_report(as_of_date='2026-12-25')
    assert ar['accounts'][0]['aging_bucket'] == 'NO PAYMENT'

    # Interactive export when no rows exist
    with patch('builtins.input', side_effect=['01']):
        assert analytics.export_report_interactive(output_dir=str(tmp_path)) is None
    assert "No rows available to export." in capsys.readouterr().out

    # Database error handling across all display & interactive export wrappers
    def _run_with_failing(fn, inputs=()):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        with patch('builtins.input', side_effect=list(inputs)):
            res = fn()
        assert conn.closed is True
        return res

    _run_with_failing(analytics.display_executive_dashboard)
    _run_with_failing(lambda: analytics.display_margin_report('category'))
    _run_with_failing(analytics.display_monthly_trend)
    _run_with_failing(analytics.display_inventory_valuation_report)
    _run_with_failing(analytics.display_ar_credit_report)
    _run_with_failing(analytics.display_purchasing_audit_report)
    assert _run_with_failing(lambda: analytics.export_report_interactive(output_dir=str(tmp_path)), ['01']) is None

    out = capsys.readouterr().out
    assert out.count("[!] Analytics Error:") == 6
    assert "[!] Export Error:" in out

