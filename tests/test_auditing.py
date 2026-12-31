"""
Unit Tests for Inventory Audit Ledger & Cycle Count Books (`auditing.py`).

Covers immutable transaction ledger logging/filtering, strategy-based Cycle Count
Book generation (`RANDOM`, `ZONE`, `ABC`) with geographical bin sorting, blind vs.
visible count protection, resumable execution with variance/shrinkage tracking,
cancellation safeguards, audit summaries, and interactive menu routing.
"""

from unittest.mock import patch
import auditing


def _seed_slotted_and_sales_catalog(mock_db):
    """Seed 5 SKUs with warehouse bins and historical sales for strategy testing."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO products (
            product_id, brand_id, sub_category_id, product_name, sub_type,
            unit, unit_price, base_cost, avg_freight_cost, units_per_pallet
        )
        VALUES
            (100002, 1, 1, 'Trim Piece', 'Snow White', 'PC', 20.0, 10.0, 2.0, 50),
            (100003, 1, 1, 'Corner Post', 'Slate', 'PC', 30.0, 15.0, 3.0, 40),
            (100004, 1, 1, 'Soffit Panel', 'White', 'Square', 180.0, 100.0, 10.0, 20),
            (100005, 1, 1, 'Unslotted Item', 'Gray', 'PC', 15.0, 8.0, 1.0, 50);

        INSERT INTO inventory_status (
            product_id, quantity_on_hand, quantity_allocated,
            quantity_incoming, expected_restock_date, reorder_point
        )
        VALUES
            (100002, 50, 0, 0, NULL, 20),
            (100003, 40, 25, 0, NULL, 20),
            (100004, 30, 0, 0, NULL, 20),
            (100005, 15, 0, 0, NULL, 20);

        INSERT INTO warehouse_locations (
            location_id, building, floor, room, aisle, rack, level,
            location_type, pallet_capacity, barcode
        )
        VALUES
            (1, 'MAIN', 'FL1', 'DRY', 'B', '10', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-B-10-L1'),
            (2, 'MAIN', 'FL1', 'DRY', 'A', '10', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-10-L1'),
            (3, 'MAIN', 'FL1', 'DRY', 'A', '2', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-2-L1'),
            (4, 'ANNEX', 'FL1', 'DRY', 'C', '1', 'L1', 'Storage', 4, 'ANNEX-FL1-DRY-C-1-L1');

        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES
            (100001, 1, 1, 40),
            (100002, 2, 1, 100),
            (100003, 3, 1, 80),
            (100004, 4, 0, 80);

        -- Sales history for ABC ranking:
        -- 100004: $3,600 (SHIPPED) -> Class A (top 1 of 5 = 20%)
        -- 100001: $2,520 (SHIPPED) -> Class B
        -- 100002: $400   (SHIPPED) -> Class B
        -- 100003: $10,000 CANCELLED (must be ignored!) -> $0 -> Class C
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (0, 'GUEST', 0.0, 0.0);

        INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date)
        VALUES
            (1001, 0, '2026-11-01', 'SHIPPED', '2026-11-01'),
            (1002, 0, '2026-11-02', 'CANCELLED', NULL);

        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
        VALUES
            (1001, 100004, 20, 180.0, 110.0),
            (1001, 100001, 10, 252.0, 165.0),
            (1001, 100002, 20, 20.0, 12.0),
            (1002, 100003, 333, 30.0, 18.0);
    """)
    mock_db.commit()


def test_transaction_ledger_logging_and_filters(mock_db, capsys):
    """Verify `log_inventory_transaction()`, `get_inventory_transactions()`, and filters."""
    auditing.display_transaction_ledger()
    assert "No matching inventory transactions" in capsys.readouterr().out

    cursor = mock_db.cursor()
    auditing.log_inventory_transaction(
        cursor, 100001, 'po_receive', 20, 67, 87, reference_id='PO-5001', notes='Truck delivery'
    )
    auditing.log_inventory_transaction(
        cursor, 100001, 'ORDER_SHIP', -5, 87, 82, reference_id='INV-1001', notes='Shipped order'
    )
    mock_db.commit()

    all_rows = auditing.get_inventory_transactions()
    assert len(all_rows) == 2
    assert all_rows[0]['transaction_type'] == 'ORDER_SHIP'
    assert all_rows[1]['transaction_type'] == 'PO_RECEIVE'

    ship_only = auditing.get_inventory_transactions(product_id=100001, transaction_type='order_ship')
    assert len(ship_only) == 1
    assert ship_only[0]['reference_id'] == 'INV-1001'

    auditing.display_transaction_ledger(product_id=100001)
    out = capsys.readouterr().out
    assert "PO-5001" in out
    assert "INV-1001" in out

    # Invalid product_id filter handles cleanly
    assert auditing.get_inventory_transactions(product_id='bad') == []


def test_create_books_strategies_and_geo_sorting(mock_db, capsys):
    """Verify RANDOM, ZONE, ABC strategies, validation guards, and numeric rack geo-sorting."""
    _seed_slotted_and_sales_catalog(mock_db)

    # Validation guards
    assert auditing.create_cycle_count_book('BAD_STRAT') is None
    assert auditing.create_cycle_count_book('RANDOM', count=0) is None
    assert auditing.create_cycle_count_book('RANDOM', count=True) is None
    assert auditing.create_cycle_count_book('ABC', abc_class='Z') is None
    assert auditing.create_cycle_count_book('ZONE', building='NOPE') is None

    # ZONE strategy on Aisle A -> Rack 2 (#100003) MUST come before Rack 10 (#100002)!
    zone_id = auditing.create_cycle_count_book('ZONE', building='main', aisle='a')
    header_z, lines_z = auditing.get_book_details(zone_id)
    assert header_z['strategy'] == 'ZONE'
    assert header_z['blind_mode'] == 1
    assert [l['product_id'] for l in lines_z] == [100003, 100002]

    # RANDOM strategy across all 5 SKUs -> numeric geo order with Unslotted (#100005) last
    rand_id = auditing.create_cycle_count_book('RANDOM', book_name='Full Floor Audit', count=10, blind_mode=False)
    header_r, lines_r = auditing.get_book_details(rand_id)
    assert header_r['book_name'] == 'Full Floor Audit'
    assert header_r['blind_mode'] == 0
    assert [l['product_id'] for l in lines_r] == [100004, 100003, 100002, 100001, 100005]

    # ABC strategy Class A -> picks highest non-cancelled revenue SKU (#100004), ignores CANCELLED #100003
    abc_a = auditing.create_cycle_count_book('ABC', count=5, abc_class='A')
    _, lines_a = auditing.get_book_details(abc_a)
    assert [l['product_id'] for l in lines_a] == [100004]

    # ABC strategy Class B -> picks #100001 and #100002 sorted geographically (Aisle A #100002 before Aisle B #100001)
    abc_b = auditing.create_cycle_count_book('ABC', count=5, abc_class='B')
    _, lines_b = auditing.get_book_details(abc_b)
    assert [l['product_id'] for l in lines_b] == [100002, 100001]


def test_blind_vs_visible_display_and_resumable_execution(mock_db, capsys):
    """Verify blind count masking, pause/resume execution, variance reconciliation, and ledger sync."""
    _seed_slotted_and_sales_catalog(mock_db)

    # Create a blind ZONE book covering MAIN Aisle A (#100003 Rack 2, #100002 Rack 10)
    book_id = auditing.create_cycle_count_book('ZONE', building='MAIN', aisle='A', blind_mode=True)
    auditing.display_book_details(book_id)
    blind_sheet = capsys.readouterr().out
    assert "[BLIND]" in blind_sheet
    assert "80" not in blind_sheet  # capacity not system stock; neither 40 nor 50 expected shown as expected

    # Execute interactively via prompt, handle bad/negative input, count #100003=20 (< 25 allocated!), then pause 'q'
    with patch('builtins.input', side_effect=[str(book_id), 'abc', '-2', '20', 'q']):
        assert auditing.execute_cycle_count_book() is True

    partial_out = capsys.readouterr().out
    assert "System On-Hand" not in partial_out  # Blind mode hides system stock during execution
    assert "below allocated stock (25)" in partial_out
    assert "Pausing Cycle Count Book" in partial_out

    header_mid, lines_mid = auditing.get_book_details(book_id)
    assert header_mid['status'] == 'OPEN'
    assert lines_mid[0]['counted_qty'] == 20
    assert lines_mid[0]['expected_qty'] == 40
    assert lines_mid[0]['variance'] == -20
    assert lines_mid[0]['unit_landed_cost'] == 18.0  # 15 + 3
    assert lines_mid[1]['counted_qty'] is None

    # Resume and skip first (''), wait first is already counted so pending is only #100002 -> match 50!
    with patch('builtins.input', side_effect=['50']):
        assert auditing.execute_cycle_count_book(book_id) is True

    done_out = capsys.readouterr().out
    assert "COMPLETED" in done_out
    assert "Session Accuracy: 100.0%" in done_out

    header_done, _ = auditing.get_book_details(book_id)
    assert header_done['status'] == 'COMPLETED'
    assert header_done['completed_at'] is not None

    # Verify inventory_status updated to 20 for #100003 and BOOK_COUNT ledger row created
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100003")
    assert cursor.fetchone()[0] == 20
    txns = auditing.get_inventory_transactions(product_id=100003, transaction_type='BOOK_COUNT')
    assert len(txns) == 1
    assert txns[0]['quantity_delta'] == -20
    assert txns[0]['reference_id'] == f"BOOK-{book_id}"

    # Verify completed book now reveals all counts & dollar variance (-$360.00)
    auditing.display_book_details(book_id)
    final_sheet = capsys.readouterr().out
    assert "[BLIND]" not in final_sheet
    assert "Count Accuracy: 50.0% (1/2 exact)" in final_sheet
    assert "$-360.00" in final_sheet

    # Visible-mode book shows system on-hand before counting and handles surplus variance
    vis_id = auditing.create_cycle_count_book('ABC', count=1, abc_class='A', blind_mode=False)
    auditing.display_book_details(vis_id)
    assert "[BLIND]" not in capsys.readouterr().out
    with patch('builtins.input', side_effect=['35']):  # #100004 was 30 -> +5 surplus @ $110 = +$550
        assert auditing.execute_cycle_count_book(vis_id) is True
    assert "System On-Hand: 30" in capsys.readouterr().out

    # Audit summary & book directory checks
    auditing.display_cycle_count_books('ALL')
    auditing.display_audit_summary()
    summary_out = capsys.readouterr().out
    assert "Surplus           : +5 units ($550.00)" in summary_out
    assert "Shrinkage         : -20 units (-$360.00)" in summary_out
    assert "Net Variance ($)  : $+190.00" in summary_out
    assert "BOOK_COUNT" in summary_out


def test_book_guards_and_cancellation(mock_db, capsys):
    """Verify execution/cancellation validation guards on invalid, missing, paused, and completed books."""
    assert auditing.execute_cycle_count_book('abc') is False
    assert auditing.execute_cycle_count_book(9999) is False
    assert auditing.cancel_cycle_count_book('abc') is False
    assert auditing.cancel_cycle_count_book(9999) is False
    auditing.display_book_details(9999)
    auditing.display_cycle_count_books('OPEN')

    _seed_slotted_and_sales_catalog(mock_db)
    b1 = auditing.create_cycle_count_book('ZONE', building='MAIN', aisle='A')

    # Pausing with zero recorded counts leaves book OPEN and returns False
    with patch('builtins.input', side_effect=['', 'q']):
        assert auditing.execute_cycle_count_book(b1) is False

    # Cancel uncounted OPEN book -> succeeds
    assert auditing.cancel_cycle_count_book(b1) is True
    assert auditing.cancel_cycle_count_book(b1) is False
    assert auditing.execute_cycle_count_book(b1) is False

    # Partially counted OPEN book cannot be cancelled
    b2 = auditing.create_cycle_count_book('ZONE', building='MAIN', aisle='A')
    with patch('builtins.input', side_effect=['40', 'q']):
        assert auditing.execute_cycle_count_book(b2) is True
    assert auditing.cancel_cycle_count_book(b2) is False
    assert "physical counts have already been recorded" in capsys.readouterr().out


def test_generate_book_interactive_and_menu(mock_db, capsys):
    """Verify `generate_book_interactive()` and `auditing_menu()` dispatch all options cleanly."""
    _seed_slotted_and_sales_catalog(mock_db)

    # Guard paths in generate_book_interactive
    with patch('builtins.input', side_effect=['bad']):
        assert auditing.generate_book_interactive() is None
    with patch('builtins.input', side_effect=['01', '-1']):
        assert auditing.generate_book_interactive() is None
    with patch('builtins.input', side_effect=['03', 'Z']):
        assert auditing.generate_book_interactive() is None
    with patch('builtins.input', side_effect=['01', '2', 'maybe']):
        assert auditing.generate_book_interactive() is None

    # Valid interactive books: Random visible + ABC defaults
    with patch('builtins.input', side_effect=['01', '2', 'n', 'My Random Sheet']):
        b1 = auditing.generate_book_interactive()
    assert b1 is not None
    h1, l1 = auditing.get_book_details(b1)
    assert h1['book_name'] == 'My Random Sheet'
    assert h1['blind_mode'] == 0
    assert len(l1) == 2

    with patch('builtins.input', side_effect=['03', '', '', '', '']):
        b2 = auditing.generate_book_interactive()
    assert b2 is not None

    # Menu routing tests
    menu_inputs = [
        '01', '02', '03',
        '04', '1',
        '05',
        '06', '1', 'n',
        '06', '1', 'y',
        '07', '100001', 'BOOK_COUNT',
        '08', '',
        '08', '100001',
        '09',
        'bad', '99',
    ]
    with patch('builtins.input', side_effect=menu_inputs), \
         patch('auditing.generate_book_interactive') as m1, \
         patch('auditing.display_cycle_count_books') as m_books, \
         patch('auditing.display_book_details') as m4, \
         patch('auditing.execute_cycle_count_book') as m5, \
         patch('auditing.cancel_cycle_count_book') as m6, \
         patch('auditing.display_transaction_ledger') as m_ledger, \
         patch('auditing.display_audit_summary') as m9:
        auditing.auditing_menu()

    m1.assert_called_once()
    assert m_books.call_args_list[0].args == ('OPEN',)
    assert m_books.call_args_list[1].args == ('ALL',)
    m4.assert_called_once_with('1')
    m5.assert_called_once()
    m6.assert_called_once_with('1')
    assert m_ledger.call_args_list[0].kwargs == {'product_id': '100001', 'transaction_type': 'BOOK_COUNT'}
    assert m_ledger.call_args_list[1].kwargs == {'product_id': '100001'}
    m9.assert_called_once()

    out = capsys.readouterr().out
    assert "Cancellation aborted" in out
    assert "Product ID is required" in out
    assert "Invalid selection" in out


def test_automatic_ledger_hooks_across_wms_modules(mock_db):
    """Verify catalog, purchasing, logistics, and fulfillment automatically write audit transactions."""
    import catalog
    import fulfillment
    import logistics
    import purchasing

    # 1. catalog.add_product() logs INITIAL_STOCK when initial quantity > 0
    with patch('builtins.input', side_effect=[
        'Vertex Premium', 'Siding', 'Hero', 'Ledger Siding',
        'White', 'Square', '250.0', '150.0', '40', '0', '20', '', 'n'
    ]):
        catalog.add_product()

    txns_add = auditing.get_inventory_transactions(product_id=100002, transaction_type='INITIAL_STOCK')
    assert len(txns_add) == 1
    assert (txns_add[0]['quantity_delta'], txns_add[0]['quantity_before'], txns_add[0]['quantity_after']) == (40, 0, 40)
    assert txns_add[0]['reference_id'] == 'CATALOG-ADD'

    # 2. purchasing.receive_purchase_order() logs PO_RECEIVE
    po_num = purchasing.create_purchase_order(
        1, [{'product_id': 100002, 'quantity_ordered': 15}], '2030-07-01'
    )
    with patch('builtins.input', side_effect=['10', '0']):
        assert purchasing.receive_purchase_order(po_num) is True

    txns_po = auditing.get_inventory_transactions(product_id=100002, transaction_type='PO_RECEIVE')
    assert len(txns_po) == 1
    assert (txns_po[0]['quantity_delta'], txns_po[0]['quantity_before'], txns_po[0]['quantity_after']) == (10, 40, 50)
    assert txns_po[0]['reference_id'] == f"PO-{po_num}"

    # 3. logistics.receive_po() logs PO_RECEIVE (FIFO reference PO-#)
    with patch('builtins.input', side_effect=['100002', '5', '0']):
        logistics.receive_po()
    txns_fifo = auditing.get_inventory_transactions(product_id=100002, transaction_type='PO_RECEIVE')
    assert len(txns_fifo) == 2
    assert (txns_fifo[0]['quantity_delta'], txns_fifo[0]['quantity_before'], txns_fifo[0]['quantity_after']) == (5, 50, 55)
    assert txns_fifo[0]['reference_id'] == f"PO-{po_num}"

    # 4. logistics.cycle_count() logs CYCLE_COUNT with reference_id MANUAL
    with patch('builtins.input', side_effect=['100002', '52']):
        logistics.cycle_count()
    txns_cc = auditing.get_inventory_transactions(product_id=100002, transaction_type='CYCLE_COUNT')
    assert len(txns_cc) == 1
    assert (txns_cc[0]['quantity_delta'], txns_cc[0]['quantity_before'], txns_cc[0]['quantity_after']) == (-3, 55, 52)
    assert txns_cc[0]['reference_id'] == 'MANUAL'

    # 5. fulfillment.fulfill_order() logs negative ORDER_SHIP delta
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (0, 'GUEST', 0.0, 0.0);
        INSERT INTO orders (invoice_number, account_number, order_date, order_status)
        VALUES (2001, 0, '2026-12-13', 'ALLOCATED');
        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
        VALUES (2001, 100002, 12, 250.0, 150.0);
        UPDATE inventory_status SET quantity_allocated = 12 WHERE product_id = 100002;
    """)
    mock_db.commit()

    assert fulfillment.fulfill_order(2001) is True
    txns_ship = auditing.get_inventory_transactions(product_id=100002, transaction_type='ORDER_SHIP')
    assert len(txns_ship) == 1
    assert (txns_ship[0]['quantity_delta'], txns_ship[0]['quantity_before'], txns_ship[0]['quantity_after']) == (-12, 52, 40)
    assert txns_ship[0]['reference_id'] == 'INV-2001'


def test_auditing_extra_edge_paths(mock_db, capsys):
    """Verify empty summary, empty ABC Class C pool, non-digit rack sorting, Zone interactive, and bad book ID."""
    # 1. Empty audit summary (no books, no counts, no transactions)
    auditing.display_audit_summary()
    summary_out = capsys.readouterr().out
    assert "No transactions recorded yet." in summary_out
    assert "Total SKUs Audited: 0" in summary_out

    # 2. Non-numeric book ID returns (None, [])
    assert auditing.get_book_details('not-an-id') == (None, [])

    # 3. Empty ABC Class 'C' pool when catalog has only 1 SKU (#100001 -> all in Class A)
    assert auditing.create_cycle_count_book('ABC', count=5, abc_class='C') is None
    assert "No SKUs qualified for ABC Class 'C'" in capsys.readouterr().out

    # 4. Alphanumeric rack sorting (_geo_sort_key non-digit branch) & interactive Zone (02)
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO warehouse_locations (
            location_id, building, floor, room, aisle, rack, level,
            location_type, pallet_capacity, barcode
        )
        VALUES (10, 'MAIN', 'FL1', 'DRY', 'Z', 'R2A', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-Z-R2A-L1');
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 10, 1, 40);
    """)
    mock_db.commit()

    assert auditing._geo_sort_key({
        'bin_barcode': 'MAIN-FL1-DRY-Z-R2A-L1',
        'building': 'MAIN', 'floor': 'FL1', 'room': 'DRY', 'aisle': 'Z',
        'rack': 'R2A', 'level': 'L1', 'product_id': 100001,
    })[5] == (1, 'R2A')

    # Interactive Zone (02) creation
    with patch('builtins.input', side_effect=['02', 'MAIN', 'Z', 'y', 'Zone Z Sheet']):
        zone_book = auditing.generate_book_interactive()
    assert zone_book is not None
    header, lines = auditing.get_book_details(zone_book)
    assert header['strategy'] == 'ZONE'
    assert [l['product_id'] for l in lines] == [100001]

    # Interactive invalid numeric count branches for RANDOM (01) and ABC (03)
    with patch('builtins.input', side_effect=['01', 'abc']):
        assert auditing.generate_book_interactive() is None
    with patch('builtins.input', side_effect=['03', 'A', '-3']):
        assert auditing.generate_book_interactive() is None
    with patch('builtins.input', side_effect=['03', 'A', 'abc']):
        assert auditing.generate_book_interactive() is None
    err_out = capsys.readouterr().out
    assert "Invalid count. Must be a whole number." in err_out
    assert "Count must be a positive number." in err_out


def test_auditing_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and safe defaults across `auditing.py`."""
    import database

    def _run_with_failing(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    res, _ = _run_with_failing(lambda: auditing.get_inventory_transactions())
    assert res == []

    res, c_create = _run_with_failing(lambda: auditing.create_cycle_count_book('RANDOM', count=3))
    assert res is None
    assert c_create.rollback_calls == 1

    res, _ = _run_with_failing(lambda: auditing.get_cycle_count_books('OPEN'))
    assert res == []

    res, _ = _run_with_failing(lambda: auditing.get_book_details(1))
    assert res == (None, [])

    res, c_exec = _run_with_failing(lambda: auditing.execute_cycle_count_book(1))
    assert res is False
    assert c_exec.rollback_calls == 1

    res, c_cancel = _run_with_failing(lambda: auditing.cancel_cycle_count_book(1))
    assert res is False
    assert c_cancel.rollback_calls == 1

    _run_with_failing(lambda: auditing.display_audit_summary())

    out = capsys.readouterr().out
    assert "Book creation cancelled." in out
    assert "Cycle count rolled back." in out


def test_change_audit_trail_logging_redaction_and_filters(mock_db, monkeypatch, failing_db_factory):
    """Verify `audit_logs` captures inventory, pricing, customer, and user mutations with secret redaction."""
    import auth
    import catalog
    import customers
    import database
    import logistics

    # Direct helper redaction & malformed JSON resilience
    conn = database.get_connection()
    cur = conn.cursor()
    auditing.log_audit_event(
        cur, 'USER', 'sec_test', 'SECRET_CHECK',
        changes={'password_hash': {'old': 'raw1', 'new': 'raw2'}, 'api_secret': 'topsecret', 'note': 'ok'},
        reason='Verify redaction',
        actor='tester',
        actor_role='ADMIN',
    )
    cur.execute(
        "INSERT INTO audit_logs (created_at, actor, entity_type, entity_id, action, changes_json) VALUES (?, ?, ?, ?, ?, ?)",
        ('2026-12-01 00:00:00', 'corrupt', 'USER', 'bad', 'BROKEN', '{not-json'),
    )
    conn.commit()
    conn.close()

    sec_logs = auditing.get_audit_logs(entity_type='USER', actor='tester', entity_id='sec_test', action='SECRET_CHECK')
    assert len(sec_logs) == 1
    assert sec_logs[0]['changes']['password_hash'] == {'old': '[REDACTED]', 'new': '[UPDATED]'}
    assert sec_logs[0]['changes']['api_secret'] == {'old': '[REDACTED]', 'new': '[UPDATED]'}
    assert sec_logs[0]['changes']['note'] == {'old': None, 'new': 'ok'}
    assert auditing.get_audit_logs(actor='corrupt')[0]['changes'] == {}

    # Real domain mutations
    assert logistics.adjust_stock_cycle_count(100001, 85, performed_by='inv_rep', reason='Damaged: 2 cracked panels')['ok'] is True
    assert catalog.set_product_pricing(100001, unit_price=275.0, performed_by='sales_mgr', reason='Q1 price update')['ok'] is True
    cust = customers.create_customer('Audit Builders', 10000, performed_by='cs_rep')
    acct = cust['customer']['account_number']
    assert customers.update_customer_crm_profile(acct, phone='614-555-9999', performed_by='cs_rep')['ok'] is True
    assert customers.set_customer_credit_limit(acct, 20000, performed_by='fin_mgr', reason='Good payment history')['ok'] is True
    assert auth.create_user('audit_u', 'Audit User', 'SALES', 'pw1234', performed_by='admin') is not None
    assert auth.update_user_role('audit_u', 'CUSTOMER_SERVICE', performed_by='admin') is True
    assert auth.set_user_active('audit_u', False, performed_by='admin') is True
    assert auth.change_password('audit_u', 'newpw99', performed_by='admin') is True

    assert len(auditing.get_audit_logs(entity_type='INVENTORY', search='cracked')) == 1
    assert len(auditing.get_audit_logs(entity_type='PRICING', entity_id='100001')) == 1
    cust_logs = auditing.get_audit_logs(entity_type='CUSTOMER', entity_id=str(acct))
    assert {l['action'] for l in cust_logs} >= {'CUSTOMER_CREATE', 'CUSTOMER_CRM_UPDATE', 'CREDIT_LIMIT_UPDATE'}
    pw_logs = auditing.get_audit_logs(entity_type='USER', action='USER_PASSWORD_CHANGE', entity_id='audit_u')
    assert len(pw_logs) == 1
    assert pw_logs[0]['changes']['password']['old'] == '[REDACTED]'

    # DB failure fallback returns []
    bad_conn = failing_db_factory()
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: bad_conn)
    assert auditing.get_audit_logs() == []
    assert bad_conn.closed is True


