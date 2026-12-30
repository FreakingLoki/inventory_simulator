"""
Unit Tests for Purchasing & Replenishment System (`purchasing.py`).

Covers reorder-point evaluation, replenishment reporting, consolidated vendor
auto-PO generation, manual PO creation with validation guards, multi-PO pipeline
synchronization, PO-backed dock receiving (partial/full & moving freight average),
cancellation safeguards, reorder point updates, and menu routing.
"""

from datetime import datetime, timedelta
from unittest.mock import patch
import purchasing


def _seed_extra_skus(mock_db):
    """Seed two additional low-stock SKUs across two brands for replenishment tests."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO brands (brand_id, brand_name) VALUES (2, 'Apex Trim Co');
        INSERT INTO products (
            product_id, brand_id, sub_category_id, product_name, sub_type,
            unit, unit_price, base_cost, avg_freight_cost, units_per_pallet
        )
        VALUES
            (100002, 1, 1, 'J-Channel Trim', 'Snow White', 'PC', 20.0, 10.0, 1.0, 50),
            (100003, 2, 1, 'Corner Post', 'Colonial Gray', 'PC', 30.0, 18.0, 2.0, 40),
            (100004, 2, 1, 'Out of Stock Item', 'Clay', 'Square', 200.0, 110.0, 10.0, 20);

        INSERT INTO inventory_status (
            product_id, quantity_on_hand, quantity_allocated,
            quantity_incoming, expected_restock_date, reorder_point
        )
        VALUES
            (100002, 5, 10, 0, NULL, 20),   -- BACKORDERED: net = -5, pos = -5, suggest = 45
            (100003, 12, 0, 0, NULL, 25),   -- LOW STOCK: pos = 12 < 25, suggest = 38
            (100004, 0, 0, 0, NULL, 15);    -- OUT OF STOCK: pos = 0 < 15, suggest = 30
    """)
    mock_db.commit()


def test_get_low_stock_products_and_report(mock_db, capsys):
    """Verify low-stock filtering, urgency sorting, include_incoming behavior, and reporting."""
    # Baseline product #100001 has on_hand=87, incoming=62, reorder_point=20 -> healthy
    assert purchasing.get_low_stock_products(include_incoming=True) == []
    purchasing.display_replenishment_report()
    assert "above their reorder points" in capsys.readouterr().out

    _seed_extra_skus(mock_db)

    # Mark #100003 as already having enough incoming to cover reorder_point
    cursor = mock_db.cursor()
    cursor.execute(
        "UPDATE inventory_status SET quantity_incoming = 20 WHERE product_id = 100003"
    )
    mock_db.commit()

    flagged_with_incoming = purchasing.get_low_stock_products(include_incoming=True)
    # 100002 BACKORDERED first, 100004 OUT OF STOCK second; 100003 excluded because 12+20=32 >= 25
    assert [i['product_id'] for i in flagged_with_incoming] == [100002, 100004]
    assert flagged_with_incoming[0]['urgency'] == 'BACKORDERED'
    assert flagged_with_incoming[0]['suggested_order_qty'] == 45
    assert flagged_with_incoming[1]['urgency'] == 'OUT OF STOCK'

    # Without incoming, #100003 (net 12 < 25) is also flagged
    flagged_floor_only = purchasing.get_low_stock_products(include_incoming=False)
    assert [i['product_id'] for i in flagged_floor_only] == [100002, 100004, 100003]
    assert flagged_floor_only[2]['urgency'] == 'LOW STOCK'

    purchasing.display_replenishment_report()
    report_out = capsys.readouterr().out
    assert "J-Channel Trim" in report_out
    assert "BACKORDERED" in report_out
    assert "OUT OF STOCK" in report_out


def test_create_purchase_order_validations_and_duplicate_merge(mock_db, capsys):
    """Verify `create_purchase_order()` validates all inputs, merges duplicates, and defaults base_cost."""
    _seed_extra_skus(mock_db)

    # Validation guards
    assert purchasing.create_purchase_order(1, [], '2030-05-01') is None
    assert purchasing.create_purchase_order(1, [{'product_id': 100001, 'quantity_ordered': 10}], 'bad-date') is None
    assert purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 10}], '2030-05-01', order_date='bad-date'
    ) is None
    assert purchasing.create_purchase_order(1, [{'product_id': 100001, 'quantity_ordered': 0}], '2030-05-01') is None
    assert purchasing.create_purchase_order(1, [{'product_id': 100001, 'quantity_ordered': True}], '2030-05-01') is None
    assert purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 5, 'unit_cost': -1}], '2030-05-01'
    ) is None
    assert purchasing.create_purchase_order(
        999, [{'product_id': 100001, 'quantity_ordered': 5}], '2030-05-01'
    ) is None
    assert purchasing.create_purchase_order(
        1, [{'product_id': 999999, 'quantity_ordered': 5}], '2030-05-01'
    ) is None
    # Cross-brand rejection (100003 belongs to brand 2)
    assert purchasing.create_purchase_order(
        1, [{'product_id': 100003, 'quantity_ordered': 5}], '2030-05-01'
    ) is None
    err_out = capsys.readouterr().out
    assert "does not belong to Brand ID #1" in err_out

    # Valid PO with duplicate product rows + omitted unit_cost (defaults to base_cost=10.0 for #100002)
    po_num = purchasing.create_purchase_order(
        1,
        [
            {'product_id': 100002, 'quantity_ordered': 15},
            {'product_id': 100002, 'quantity_ordered': 10},
        ],
        '2030-05-10',
        order_date='2030-05-01',
    )
    assert po_num == 5001

    header, lines = purchasing.get_po_details(po_num)
    assert header['status'] == 'OPEN'
    assert header['brand_name'] == 'Vertex Premium'
    assert len(lines) == 1
    assert lines[0]['quantity_ordered'] == 25
    assert lines[0]['unit_cost'] == 10.0

    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100002"
    )
    assert cursor.fetchone() == (25, '2030-05-10')


def test_multi_po_pipeline_sync_and_receiving_lifecycle(mock_db, capsys):
    """Verify multi-PO earliest ETA tracking, partial->full PO receipt, and freight averaging."""
    _seed_extra_skus(mock_db)

    po1 = purchasing.create_purchase_order(
        1,
        [
            {'product_id': 100001, 'quantity_ordered': 30, 'unit_cost': 150.0},
            {'product_id': 100002, 'quantity_ordered': 40, 'unit_cost': 10.0},
        ],
        '2030-06-01',
    )
    po2 = purchasing.create_purchase_order(
        1,
        [{'product_id': 100001, 'quantity_ordered': 20, 'unit_cost': 152.0}],
        '2030-06-15',
    )

    cursor = mock_db.cursor()
    # Both open POs combined: 30 + 20 = 50 incoming, earliest ETA 2030-06-01
    cursor.execute(
        "SELECT quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001"
    )
    assert cursor.fetchone() == (50, '2030-06-01')

    # Partial receipt of PO1: receive 30 of #100001 and 10 of #100002 with $200 freight ($5/unit)
    with patch('builtins.input', side_effect=['30', '10', '200']):
        assert purchasing.receive_purchase_order(po1) is True

    header1, lines1 = purchasing.get_po_details(po1)
    assert header1['status'] == 'PARTIAL'
    assert header1['total_freight_cost'] == 200.0
    assert header1['received_date'] is None
    assert lines1[0]['quantity_received'] == 30
    assert lines1[1]['quantity_received'] == 10

    # #100001 now only has PO2 remaining -> ETA rolls forward to 2030-06-15!
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001"
    )
    assert cursor.fetchone() == (117, 20, '2030-06-15')

    # Moving average freight cost updated: #100001 (15 + 5)/2 = 10.0; #100002 (1 + 5)/2 = 3.0
    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 10.0
    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100002")
    assert cursor.fetchone()[0] == 3.0

    # Complete PO1 by receiving remaining 30 units of #100002 interactively with blank freight ($0)
    with patch('builtins.input', side_effect=[str(po1), '30', '']):
        assert purchasing.receive_purchase_order() is True

    header1_done, _ = purchasing.get_po_details(po1)
    assert header1_done['status'] == 'RECEIVED'
    assert header1_done['received_date'] == datetime.now().strftime('%Y-%m-%d')

    # Receiving an already-RECEIVED PO must be rejected
    assert purchasing.receive_purchase_order(po1) is False
    assert "cannot be received" in capsys.readouterr().out

    # Test display helpers
    purchasing.display_purchase_orders('ACTIVE')
    purchasing.display_purchase_orders('ALL')
    purchasing.display_po_details(po1)
    purchasing.display_po_details(9999)
    out = capsys.readouterr().out
    assert f"PURCHASE ORDER #{po1}" in out
    assert "Purchase Order #9999 not found" in out


def test_receive_po_input_validation_guards(mock_db, capsys):
    """Verify `receive_purchase_order()` handles zero, negative, and non-numeric inputs safely."""
    po1 = purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 25}], '2030-06-01'
    )

    assert purchasing.receive_purchase_order('bad') is False
    assert purchasing.receive_purchase_order(9999) is False

    # Zero / blank quantity cancels cleanly
    with patch('builtins.input', side_effect=['']):
        assert purchasing.receive_purchase_order(po1) is False

    # Negative quantity, non-numeric quantity, negative freight, bad freight
    with patch('builtins.input', side_effect=['-5']):
        assert purchasing.receive_purchase_order(po1) is False
    with patch('builtins.input', side_effect=['abc']):
        assert purchasing.receive_purchase_order(po1) is False
    with patch('builtins.input', side_effect=['10', '-25']):
        assert purchasing.receive_purchase_order(po1) is False
    with patch('builtins.input', side_effect=['10', 'not_money']):
        assert purchasing.receive_purchase_order(po1) is False

    # Verify PO stayed untouched in OPEN state
    header, _ = purchasing.get_po_details(po1)
    assert header['status'] == 'OPEN'


def test_cancel_purchase_order_and_guards(mock_db, capsys):
    """Verify cancelling an OPEN PO clears incoming stock and blocks partial/completed cancellations."""
    _seed_extra_skus(mock_db)
    po1 = purchasing.create_purchase_order(
        1, [{'product_id': 100002, 'quantity_ordered': 25}], '2030-06-01'
    )
    assert purchasing.cancel_purchase_order(po1) is True

    header, _ = purchasing.get_po_details(po1)
    assert header['status'] == 'CANCELLED'
    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100002"
    )
    assert cursor.fetchone() == (0, None)

    # Cannot cancel again, invalid ID, or missing ID
    assert purchasing.cancel_purchase_order(po1) is False
    assert purchasing.cancel_purchase_order('abc') is False
    assert purchasing.cancel_purchase_order(9999) is False

    # Cannot cancel a PARTIAL PO
    po2 = purchasing.create_purchase_order(
        1, [{'product_id': 100002, 'quantity_ordered': 25}], '2030-06-10'
    )
    with patch('builtins.input', side_effect=['5', '0']):
        assert purchasing.receive_purchase_order(po2) is True
    assert purchasing.cancel_purchase_order(po2) is False
    assert "status is 'PARTIAL'" in capsys.readouterr().out


def test_auto_generate_replenishment_pos_multi_brand(mock_db, capsys):
    """Verify auto-replenishment groups low-stock SKUs by vendor brand and validates inputs."""
    # Healthy DB returns empty
    assert purchasing.auto_generate_replenishment_pos() == []
    assert "No replenishment Purchase Orders needed" in capsys.readouterr().out

    _seed_extra_skus(mock_db)

    # Guard cases: negative lead time, non-numeric lead time, cancel confirm
    with patch('builtins.input', side_effect=['-3']):
        assert purchasing.auto_generate_replenishment_pos() == []
    with patch('builtins.input', side_effect=['abc']):
        assert purchasing.auto_generate_replenishment_pos() == []
    with patch('builtins.input', side_effect=['10', 'n']):
        assert purchasing.auto_generate_replenishment_pos() == []

    # Happy path: 10-day lead time confirmed -> generates 1 PO for Brand 1 and 1 PO for Brand 2
    expected_eta = (datetime.now() + timedelta(days=10)).strftime('%Y-%m-%d')
    with patch('builtins.input', side_effect=['10', 'y']):
        created = purchasing.auto_generate_replenishment_pos()

    assert len(created) == 2
    h1, l1 = purchasing.get_po_details(created[0])
    h2, l2 = purchasing.get_po_details(created[1])
    assert h1['expected_delivery_date'] == expected_eta
    assert h2['expected_delivery_date'] == expected_eta
    assert {l['product_id'] for l in (l1 + l2)} == {100002, 100003, 100004}


def test_generate_po_interactive_and_reorder_point(mock_db, capsys):
    """Verify manual interactive PO creation and `update_reorder_point()` validation/updates."""
    _seed_extra_skus(mock_db)

    # Bad brand / bad ETA / empty lines guards
    with patch('builtins.input', side_effect=['No Such Brand']):
        assert purchasing.generate_po_interactive() is None
    with patch('builtins.input', side_effect=['1', 'bad-date']):
        assert purchasing.generate_po_interactive() is None
    with patch('builtins.input', side_effect=['1', '', 'done']):
        assert purchasing.generate_po_interactive() is None

    # Full manual PO flow: brand by name, blank default ETA, handles bad/wrong-brand SKU then valid SKU, confirm
    inputs = [
        'vertex premium',
        '',           # default +14 days ETA
        'bad_id',     # invalid SKU id
        '999999',     # missing SKU
        '100003',     # wrong brand SKU
        '100002',     # valid Vertex SKU
        '0',          # reject 0 qty
        '100002',
        '35',
        '9.50',       # custom cost override
        'done',
        'y',
    ]
    with patch('builtins.input', side_effect=inputs):
        po_num = purchasing.generate_po_interactive()

    assert po_num is not None
    _, lines = purchasing.get_po_details(po_num)
    assert lines[0]['product_id'] == 100002
    assert lines[0]['quantity_ordered'] == 35
    assert lines[0]['unit_cost'] == 9.50

    # update_reorder_point(): invalid id, missing id, invalid rop, negative rop, valid update
    with patch('builtins.input', side_effect=['abc']):
        purchasing.update_reorder_point()
    with patch('builtins.input', side_effect=['999999']):
        purchasing.update_reorder_point()
    with patch('builtins.input', side_effect=['100001', 'abc']):
        purchasing.update_reorder_point()
    with patch('builtins.input', side_effect=['100001', '-5']):
        purchasing.update_reorder_point()
    with patch('builtins.input', side_effect=['100001', '45']):
        purchasing.update_reorder_point()

    cursor = mock_db.cursor()
    cursor.execute("SELECT reorder_point FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 45


def test_purchasing_menu_routes_all_options(capsys):
    """Verify `purchasing_menu()` dispatches options 01-09, invalid input, and 99."""
    inputs = [
        '01', '02', '03', '04', '05',
        '06', '5001',
        '07',
        '08', '5001', 'n',
        '08', '5001', 'y',
        '09',
        'bad', '99',
    ]
    with patch('builtins.input', side_effect=inputs), \
         patch('purchasing.display_replenishment_report') as m1, \
         patch('purchasing.auto_generate_replenishment_pos') as m2, \
         patch('purchasing.generate_po_interactive') as m3, \
         patch('purchasing.display_purchase_orders') as m_list, \
         patch('purchasing.display_po_details') as m6, \
         patch('purchasing.receive_purchase_order') as m7, \
         patch('purchasing.cancel_purchase_order') as m8, \
         patch('purchasing.update_reorder_point') as m9:
        purchasing.purchasing_menu()

    m1.assert_called_once()
    m2.assert_called_once()
    m3.assert_called_once()
    assert m_list.call_args_list[0].args == ('ACTIVE',)
    assert m_list.call_args_list[1].args == ('ALL',)
    m6.assert_called_once_with('5001')
    m7.assert_called_once()
    m8.assert_called_once_with('5001')
    m9.assert_called_once()

    out = capsys.readouterr().out
    assert "Cancellation aborted" in out
    assert "Invalid selection" in out


def test_purchasing_extra_edge_paths(mock_db, capsys):
    """Verify empty PO display, non-numeric unit cost, and interactive PO edge inputs."""
    _seed_extra_skus(mock_db)

    # Empty active PO table
    purchasing.display_purchase_orders('ACTIVE')
    assert "No active (open / partial) purchase orders found." in capsys.readouterr().out

    # Non-numeric unit_cost in create_purchase_order
    assert purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 5, 'unit_cost': 'bad'}], '2030-06-01'
    ) is None
    assert "Invalid unit cost" in capsys.readouterr().out

    # Interactive PO: invalid qty ('abc'), negative cost ('-5'), non-numeric cost ('abc'),
    # default cost (blank Enter), then discard ('n')
    inputs = [
        '1',            # Brand Vertex Premium
        '',             # Default ETA
        '100002',       # Valid SKU
        'abc',          # Non-numeric qty
        '100002',
        '10',
        '-5',           # Negative cost
        '100002',
        '10',
        'abc',          # Non-numeric cost
        '100002',
        '10',
        '',             # Default base_cost ($10.00)
        'done',
        'n',            # Discard PO
    ]
    with patch('builtins.input', side_effect=inputs):
        assert purchasing.generate_po_interactive() is None
    out = capsys.readouterr().out
    assert "Quantity must be a whole number." in out
    assert "Unit cost cannot be negative." in out
    assert "Invalid unit cost." in out
    assert "Purchase Order discarded." in out


def test_purchasing_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and safe defaults across `purchasing.py`."""
    import database

    def _run_with_failing(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    res, _ = _run_with_failing(lambda: purchasing.get_low_stock_products())
    assert res == []

    res, c_create = _run_with_failing(
        lambda: purchasing.create_purchase_order(1, [{'product_id': 100001, 'quantity_ordered': 5}], '2030-06-01')
    )
    assert res is None
    assert c_create.rollback_calls == 1

    res, _ = _run_with_failing(lambda: purchasing.generate_po_interactive())
    assert res is None

    res, _ = _run_with_failing(lambda: purchasing.get_purchase_orders('ACTIVE'))
    assert res == []

    res, _ = _run_with_failing(lambda: purchasing.get_po_details(5001))
    assert res == (None, [])

    res, c_rec = _run_with_failing(lambda: purchasing.receive_purchase_order(5001))
    assert res is False
    assert c_rec.rollback_calls == 1

    res, c_can = _run_with_failing(lambda: purchasing.cancel_purchase_order(5001))
    assert res is False
    assert c_can.rollback_calls == 1

    with patch('builtins.input', side_effect=['100001']):
        _, _ = _run_with_failing(lambda: purchasing.update_reorder_point())

    out = capsys.readouterr().out
    assert "Purchase Order cancelled." in out
    assert "Receiving rolled back." in out


def test_multi_supplier_product_vendors_and_preferred_routing(mock_db, capsys):
    """Verify multi-supplier matrix CRUD, alternate vendor PO ordering, and preferred auto-PO routing."""
    _seed_extra_skus(mock_db)

    # Validation guards & missing records
    assert purchasing.get_product_vendors('bad') == []
    assert purchasing.get_product_vendors(True) == []
    assert purchasing.get_product_vendors(999999) == []
    assert purchasing.get_vendor_products('bad') == []
    assert purchasing.upsert_product_vendor(True, 2, 10.0)['ok'] is False
    assert purchasing.upsert_product_vendor(100002, 2, -5.0)['ok'] is False
    assert purchasing.upsert_product_vendor(100002, 2, 10.0, lead_time_days=-1)['ok'] is False
    assert purchasing.upsert_product_vendor(999999, 2, 10.0)['ok'] is False
    assert purchasing.upsert_product_vendor(100002, 999, 10.0)['ok'] is False
    assert purchasing.remove_product_vendor('bad', 2)['ok'] is False
    assert purchasing.remove_product_vendor(100002, 2)['ok'] is False

    # Synthesized primary manufacturer before any explicit override
    baseline = purchasing.get_product_vendors(100002)
    assert len(baseline) == 1
    assert baseline[0]['brand_id'] == 1
    assert baseline[0]['is_catalog_primary'] is True
    assert baseline[0]['is_preferred'] == 1
    assert baseline[0]['has_explicit_override'] is False

    # Add Brand 2 as preferred alternate for #100002 (catalog brand 1) at lower negotiated cost $8.75
    add_res = purchasing.upsert_product_vendor(
        100002, 2, 8.75, lead_time_days=5, vendor_sku='APEX-JC-02', is_preferred=True, notes='Q1 contract'
    )
    assert add_res['ok'] is True

    # Add explicit primary override & flip preferred to test single-preferred enforcement
    assert purchasing.upsert_product_vendor(100002, 1, 9.90, lead_time_days=10, is_preferred=True)['ok'] is True
    after_flip = purchasing.get_product_vendors(100002)
    assert sum(v['is_preferred'] for v in after_flip) == 1
    assert after_flip[0]['brand_id'] == 1

    # Flip preferred back to alternate Brand 2
    assert purchasing.upsert_product_vendor(
        100002, 2, 8.75, lead_time_days=5, vendor_sku='APEX-JC-02', is_preferred=True
    )['ok'] is True
    vendors = purchasing.get_product_vendors(100002)
    assert vendors[0]['brand_id'] == 2
    assert vendors[0]['is_catalog_primary'] is False
    assert vendors[0]['vendor_cost'] == 8.75

    # Brand 2's orderable SKUs now include cross-brand alternate #100002
    v2_prods = purchasing.get_vendor_products(2)
    alt_entry = next(p for p in v2_prods if p['product_id'] == 100002)
    assert alt_entry['relationship'] == 'Approved Alternate'
    assert alt_entry['effective_cost'] == 8.75
    assert alt_entry['lead_time_days'] == 5

    # Manual PO for Brand 2 can now order #100002 using negotiated $8.75 default cost
    po_alt = purchasing.create_purchase_order(
        2, [{'product_id': 100002, 'quantity_ordered': 20}], '2030-07-01'
    )
    assert po_alt is not None
    hdr, lines = purchasing.get_po_details(po_alt)
    assert hdr['brand_id'] == 2
    assert lines[0]['unit_cost'] == 8.75

    # Cancel so #100002 stays low-stock, then verify low-stock & auto-replenish route to preferred Brand 2
    assert purchasing.cancel_purchase_order(po_alt) is True
    low = purchasing.get_low_stock_products(include_incoming=True)
    sku_100002 = next(i for i in low if i['product_id'] == 100002)
    assert sku_100002['brand_id'] == 2
    assert sku_100002['base_cost'] == 8.75
    assert sku_100002['using_alternate_vendor'] is True
    assert sku_100002['alternate_vendor_count'] == 1

    auto = purchasing.auto_create_replenishment_pos(lead_days=5, created_by='buyer')
    assert auto['ok'] is True
    assert len(auto['po_numbers']) == 1  # All 3 low-stock SKUs route to Brand 2!

    # Interactive CLI wrapper: view missing, then view #100002 & upsert, then remove
    with patch('builtins.input', side_effect=['999999']):
        purchasing.manage_product_vendors_cli()
    with patch('builtins.input', side_effect=['100002', 'n']):
        purchasing.manage_product_vendors_cli()
    with patch('builtins.input', side_effect=['100002', 'y', '2', '8.50', '6', 'ALT-SKU', 'y']):
        purchasing.manage_product_vendors_cli()
    assert purchasing.remove_product_vendor(100002, 2)['ok'] is True
    assert "Saved supplier" in capsys.readouterr().out


def test_expense_po_lifecycle_and_cli(mock_db, capsys):
    """Verify full Non-Inventory / Expense PO lifecycle leaves sellable inventory untouched."""
    cursor = mock_db.cursor()
    before_inv = cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001").fetchone()

    # Empty state & validation guards
    assert purchasing.get_expense_pos() == []
    assert purchasing.get_expense_po_details('bad') == (None, [])
    assert purchasing.get_expense_po_details(9999) == (None, [])
    assert purchasing.create_expense_po('', [{'description': 'x', 'quantity': 1, 'unit_cost': 1}], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'quantity': 1, 'unit_cost': 1}], 'bad')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'quantity': 1, 'unit_cost': 1}], '2030-05-01', order_date='bad')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': '', 'quantity': 1, 'unit_cost': 1}], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'expense_category': 'Bogus', 'quantity': 1, 'unit_cost': 1}], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'quantity': True, 'unit_cost': 1}], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'quantity': 0, 'unit_cost': 1}], '2030-05-01')['ok'] is False
    assert purchasing.create_expense_po('Uline', [{'description': 'x', 'quantity': 1, 'unit_cost': -1}], '2030-05-01')['ok'] is False

    # Create PENDING_APPROVAL Expense PO #9001
    res = purchasing.create_expense_po(
        vendor_name='Uline Supply',
        department='Warehouse',
        expected_delivery_date='2030-05-10',
        notes='Wrap & pallets',
        created_by='inv_staff',
        items=[
            {'expense_category': 'Packaging & Pallets', 'description': 'Stretch Wrap', 'unit': 'CASE', 'quantity': 4, 'unit_cost': 50.0},
            {'expense_category': 'Office Supplies', 'description': 'Labels', 'unit': 'ROLL', 'quantity': 2, 'unit_cost': 15.0},
        ],
    )
    assert res['ok'] is True
    assert res['epo_number'] == 9001
    assert res['status'] == 'PENDING_APPROVAL'

    # Invalid transitions before approval
    assert purchasing.review_expense_po('bad', 'approve')['ok'] is False
    assert purchasing.review_expense_po(9001, 'maybe')['ok'] is False
    assert purchasing.review_expense_po(9999, 'approve')['ok'] is False
    assert purchasing.receive_expense_po(9001, 10.0)['ok'] is False
    assert purchasing.pay_expense_po(9001)['ok'] is False

    # Approve -> Receive -> Pay AP
    assert purchasing.review_expense_po(9001, 'APPROVE', reviewed_by='inv_mgr')['ok'] is True
    assert purchasing.review_expense_po(9001, 'REJECT')['ok'] is False  # Already approved
    assert purchasing.receive_expense_po('bad')['ok'] is False
    assert purchasing.receive_expense_po(9001, -5.0)['ok'] is False
    assert purchasing.receive_expense_po(9999, 0.0)['ok'] is False
    assert purchasing.receive_expense_po(9001, shipping_tax_cost=20.0, received_by='inv_staff')['ok'] is True
    assert purchasing.cancel_expense_po(9001)['ok'] is False  # Cannot cancel received
    assert purchasing.pay_expense_po('bad')['ok'] is False
    assert purchasing.pay_expense_po(9999)['ok'] is False
    assert purchasing.pay_expense_po(9001, paid_by='fin_staff')['ok'] is True
    assert purchasing.pay_expense_po(9001)['ok'] is False  # Already paid

    hdr, lines = purchasing.get_expense_po_details(9001)
    assert hdr['status'] == 'RECEIVED'
    assert hdr['ap_status'] == 'PAID'
    assert hdr['subtotal'] == 230.0
    assert hdr['shipping_tax_cost'] == 20.0
    assert hdr['total_cost'] == 250.0
    assert len(lines) == 2

    # Second EPO: auto_approve -> cancel; Third EPO: reject
    epo2 = purchasing.create_expense_po(
        vendor_name='Grainger',
        expected_delivery_date='2030-05-12',
        items=[{'expense_category': 'Safety & PPE', 'description': 'Vests', 'quantity': 5, 'unit_cost': 12.0}],
        auto_approve=True,
        created_by='inv_mgr',
    )
    assert epo2['status'] == 'APPROVED'
    assert purchasing.cancel_expense_po('bad')['ok'] is False
    assert purchasing.cancel_expense_po(9999)['ok'] is False
    assert purchasing.cancel_expense_po(epo2['epo_number'])['ok'] is True

    epo3 = purchasing.create_expense_po(
        vendor_name='Staples',
        expected_delivery_date='2030-05-15',
        items=[{'expense_category': 'Office Supplies', 'description': 'Toner', 'quantity': 1, 'unit_cost': 80.0}],
    )
    assert purchasing.review_expense_po(epo3['epo_number'], 'REJECT', reviewed_by='fin_mgr')['ok'] is True

    # Verify filters & summary KPIs
    assert len(purchasing.get_expense_pos(status_filter='ALL')) == 3
    assert len(purchasing.get_expense_pos(status_filter='ACTIVE')) == 0
    assert len(purchasing.get_expense_pos(status_filter='RECEIVED', ap_filter='PAID')) == 1
    summary = purchasing.get_expense_po_summary()
    assert summary['paid_total'] == 250.0
    assert summary['total_spend'] == 250.0
    assert len(summary['by_category']) == 2

    # Verify sellable inventory is completely untouched
    after_inv = cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001").fetchone()
    assert after_inv == before_inv

    # CLI wrapper smoke test
    with patch('builtins.input', side_effect=['n']):
        purchasing.expense_po_cli()
    with patch('builtins.input', side_effect=['y', 'Uline', 'Warehouse', '2030-06-01', 'Office Supplies', 'Pens', '3', '4.50']):
        purchasing.expense_po_cli()
    assert "PENDING_APPROVAL" in capsys.readouterr().out


def test_multi_vendor_and_expense_po_db_errors(monkeypatch, failing_db_factory):
    """Verify `sqlite3.Error` triggers clean rollback/defaults on new multi-vendor & expense PO functions."""
    import database

    def _fail(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    assert _fail(lambda: purchasing.get_product_vendors(100001))[0] == []
    assert _fail(lambda: purchasing.get_vendor_products(1))[0] == []
    assert _fail(lambda: purchasing.upsert_product_vendor(100001, 1, 10.0))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.remove_product_vendor(100001, 1))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.create_expense_po('Uline', [{'description': 'Wrap', 'quantity': 1, 'unit_cost': 10}], '2030-05-01'))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.get_expense_pos())[0] == []
    assert _fail(lambda: purchasing.get_expense_po_details(9001))[0] == (None, [])
    assert _fail(lambda: purchasing.review_expense_po(9001, 'approve'))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.receive_expense_po(9001, 5.0))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.pay_expense_po(9001))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.cancel_expense_po(9001))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.get_expense_po_summary())[0]['total_spend'] == 0.0


