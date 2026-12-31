"""
Unit Tests for the Pure JSON-Serializable Service Layer (Phase 1).

Verifies zero-I/O service functions extracted across `catalog`, `customers`,
`warehouse`, `logistics`, `quotes`, `orders`, `purchasing`, and `auditing`
for clean FastAPI reuse, input validation, referential safeguards, and
explicit operator attribution.
"""

import json
import auditing
import catalog
import customers
import logistics
import orders
import purchasing
import quotes
import warehouse


def test_catalog_service_crud_and_safeguards(mock_db):
    """Verify catalog service listing, hierarchy CRUD, pricing, bin capacity sync, and deletion guards."""
    hier = catalog.list_hierarchy()
    json.dumps(hier)
    assert len(hier['brands']) == 1

    # Brand / Category / Sub-Category create + duplicate + delete
    assert catalog.create_brand('')['ok'] is False
    b_res = catalog.create_brand('Apex Brand')
    assert b_res['ok'] is True and b_res['created'] is True
    assert catalog.create_brand('apex brand')['created'] is False

    assert catalog.create_category('')['ok'] is False
    c_res = catalog.create_category('Roofing')
    assert c_res['ok'] is True and c_res['created'] is True
    assert catalog.create_category('roofing')['created'] is False

    assert catalog.create_sub_category(999, 'Shingles')['ok'] is False
    assert catalog.create_sub_category(c_res['id'], '')['ok'] is False
    sc_res = catalog.create_sub_category(c_res['id'], 'Shingles')
    assert sc_res['ok'] is True and sc_res['created'] is True
    assert catalog.create_sub_category(c_res['id'], 'shingles')['created'] is False

    # Cannot delete parent with child references
    assert catalog.delete_category_by_id(c_res['id'])['ok'] is False

    # Product create validations & happy path (logs INITIAL_STOCK with explicit performed_by)
    assert catalog.create_product(b_res['id'], sc_res['id'], '', 'Charcoal', 'Bundle', 50)['ok'] is False
    assert catalog.create_product(b_res['id'], sc_res['id'], 'Arch', 'Charcoal', 'Bundle', -1)['ok'] is False
    assert catalog.create_product(999, sc_res['id'], 'Arch', 'Charcoal', 'Bundle', 50)['ok'] is False
    p_res = catalog.create_product(
        b_res['id'], sc_res['id'], 'Arch Shingles', 'Charcoal', 'Bundle',
        55.0, base_cost=30.0, qty_on_hand=40, qty_incoming=10, units_per_pallet=20,
        restock_date='2030-08-01', performed_by='inv_bot',
    )
    assert p_res['ok'] is True
    pid = p_res['product_id']

    txns = auditing.get_inventory_transactions(product_id=pid, transaction_type='INITIAL_STOCK')
    assert len(txns) == 1 and txns[0]['performed_by'] == 'inv_bot'

    # Search/filter list_products & detail
    assert len(catalog.list_products(search='charcoal', category='Roofing', brand='Apex Brand')) == 1
    assert len(catalog.list_products(only_heroes=True)) == 1
    detail = catalog.get_product_detail(pid)
    json.dumps(detail)
    assert detail['available'] == 40
    assert detail['landed_cost'] == 30.0
    assert catalog.get_product_detail('bad') is None
    assert catalog.get_product_detail(999999) is None

    # Update details (syncs bin capacity) & pricing
    loc = warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2)
    assert loc['ok'] is True
    assert warehouse.assign_product_to_location(pid, loc['barcode'], is_primary_pick=True)['ok'] is True
    assert catalog.update_product_details(pid, product_name='Arch Pro', units_per_pallet=30)['ok'] is True
    assert catalog.get_product_detail(pid)['pick_bins'][0]['max_unit_capacity'] == 60
    assert catalog.set_product_pricing(pid, unit_price=60.0, base_cost=32.0)['ok'] is True
    assert catalog.set_product_pricing(pid, unit_price=-5)['ok'] is False

    # Cannot delete product with audit txn; cannot delete referenced brand/sub-category
    assert catalog.delete_product_by_id(pid)['ok'] is False
    assert catalog.delete_brand_by_id(b_res['id'])['ok'] is False
    assert catalog.delete_sub_category_by_id(sc_res['id'])['ok'] is False

    # Unreferenced SKU & hierarchy deletes succeed
    p2 = catalog.create_product(b_res['id'], sc_res['id'], 'Temp SKU', 'Gray', 'PC', 10.0, qty_on_hand=0)
    assert catalog.delete_product_by_id(p2['product_id'])['ok'] is True
    assert catalog.delete_brand_by_id(catalog.create_brand('TempB')['id'])['ok'] is True
    temp_cat = catalog.create_category('TempC')
    temp_sub = catalog.create_sub_category(temp_cat['id'], 'TempS')
    assert catalog.delete_sub_category_by_id(temp_sub['id'])['ok'] is True
    assert catalog.delete_category_by_id(temp_cat['id'])['ok'] is True


def test_customers_and_warehouse_services(mock_db):
    """Verify customer AR services and warehouse bin/putaway services."""
    # Customers
    assert customers.create_customer('', 5000)['ok'] is False
    assert customers.create_customer('Acme', -10)['ok'] is False
    c1 = customers.create_customer('Acme Builders', 5000.0)
    assert c1['ok'] is True
    acct = c1['customer']['account_number']
    assert customers.create_customer('acme builders', 5000.0)['ok'] is False

    assert customers.set_customer_credit_limit(acct, -1)['ok'] is False
    assert customers.set_customer_credit_limit(acct, 8000.0)['ok'] is True
    assert customers.apply_customer_payment(acct, 0)['ok'] is False
    pay = customers.apply_customer_payment(acct, 250.0, recorded_by='fin_user')
    assert pay['ok'] is True and pay['new_balance'] == -250.0
    payments = customers.get_customer_payments(acct)
    assert len(payments) == 1 and payments[0]['recorded_by'] == 'fin_user'
    assert customers.get_all_customers()[0]['credit_limit'] == 8000.0

    # Warehouse
    assert warehouse.create_location('', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2)['ok'] is False
    assert warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Invalid', 2)['ok'] is False
    assert warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 0)['ok'] is False
    b1 = warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2)
    b2 = warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '2', 'L2', 'Storage', 4)
    assert warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2)['ok'] is False

    assert warehouse.assign_product_to_location(100001, b1['barcode'], is_primary_pick=True)['ok'] is True
    assert warehouse.assign_product_to_location(100001, b1['barcode'], is_primary_pick=False)['ok'] is False
    assert warehouse.update_location_specs(b1['barcode'], pallet_capacity=3)['ok'] is True
    detail = warehouse.get_location_detail(b1['barcode'])
    assert detail['assigned_products'][0]['max_unit_capacity'] == 60
    assert warehouse.delete_location_by_barcode(b1['barcode'])['ok'] is False

    assert len(warehouse.get_locations('occupied')) == 1
    assert len(warehouse.get_locations('empty_pick')) == 0
    assert len(warehouse.get_locations('empty_storage')) == 1
    assert len(warehouse.get_locations('all', aisle='A', room='DRY')) == 2

    assert warehouse.unassign_product_from_location(100001, b1['barcode'])['ok'] is True
    assert warehouse.delete_location_by_barcode(b1['barcode'])['ok'] is True
    assert warehouse.delete_location_by_barcode(b2['barcode'])['ok'] is True


def test_quotes_orders_logistics_purchasing_and_auditing_services(mock_db):
    """Verify quoting, multi-line order placement, receiving, cycle counts, POs, and audit book services."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO rules (category, color_matching_type) VALUES ('Siding', 'Optional');
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 1, 'J-Channel');
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet)
        VALUES (100002, 1, 2, 'J-Channel', 'Midnight Blue', 'PC', 17.5, 8.0, 1.0, 50);
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date, reorder_point)
        VALUES (100002, 5, 0, 0, NULL, 20);
        INSERT INTO requirements (category, required_accessory, quantity_multiplier) VALUES ('Siding', 'J-Channel', 1.0);
    """)
    mock_db.commit()

    # Quotes service
    colors = quotes.get_contrasting_colors(100001)
    assert colors['matching_rule'] == 'Optional'
    assert colors['colors'] == ['Midnight Blue']
    assert colors['has_estimator'] is True

    pkg1 = quotes.build_quote_package(100001, mode=1, hero_qty=4, accessory_sub_type='Midnight Blue')
    assert pkg1['ok'] is True and len(pkg1['lines']) == 2
    pkg2 = quotes.build_quote_package(
        100001, mode=2,
        site_specs={'windows': 2, 'doors': 1, 'foundation_ft': 50, 'gable_width': 10, 'outside_corners': 2, 'inside_corners': 1, 'total_wall_sqft': 400},
        accessory_sub_type='Midnight Blue',
    )
    assert pkg2['ok'] is True and pkg2['quote']['quantity'] == 4
    pkg3 = quotes.build_quote_package(100001, mode=3, hero_qty=4, accessory_sub_type='Midnight Blue', custom_counts={100002: 3})
    assert pkg3['ok'] is True and pkg3['lines'][1]['quantity'] == 3
    pkg4 = quotes.build_quote_package(100001, mode=4, hero_qty=2)
    assert pkg4['ok'] is True and len(pkg4['lines']) == 1
    assert quotes.build_quote_package(100001, mode=9)['ok'] is False

    # Orders service: credit check, push date gate, and happy checkout
    cust = customers.create_customer('Small Credit', 500.0)['customer']
    assert orders.place_order([], None)['ok'] is False
    assert orders.place_order([{'product_id': 100001, 'quantity': 5}], cust['account_number'])['ok'] is False
    delayed = orders.place_order([{'product_id': 100001, 'quantity': 100}], None, allow_push_date=False)
    assert delayed['ok'] is False and delayed['requires_delay'] is True
    placed = orders.place_order([{'product_id': 100001, 'quantity': 10}], None, created_by='sales_api')
    assert placed['ok'] is True and placed['invoice_number'] == 1001
    assert orders.get_invoice_data(1001)[0]['created_by'] == 'sales_api'

    # Logistics service: missing reason blocked when stock changes
    assert logistics.get_stock_summary(100001)['available'] == 77
    assert logistics.adjust_stock_cycle_count(100001, 5, performed_by='inv_api')['ok'] is False
    assert logistics.adjust_stock_cycle_count(100001, 5, performed_by='inv_api', reason='   ')['ok'] is False
    cc = logistics.adjust_stock_cycle_count(100001, 5, performed_by='inv_api', reason='Physical floor recount')
    assert cc['ok'] is True and cc['below_allocated_warning'] is True
    assert logistics.adjust_stock_cycle_count(100001, -1)['ok'] is False
    rec = logistics.receive_sku_stock(100001, 20, freight_bill=100.0, performed_by='dock_api')
    assert rec['ok'] is True and rec['new_on_hand'] == 25

    # Purchasing service
    assert purchasing.set_reorder_point(100002, -1)['ok'] is False
    assert purchasing.set_reorder_point(100002, 25)['ok'] is True
    auto_po = purchasing.auto_create_replenishment_pos(lead_days=7, created_by='buyer_api')
    assert auto_po['ok'] is True and len(auto_po['po_numbers']) == 1
    po_num = auto_po['po_numbers'][0]
    rec_po = purchasing.receive_po_lines(po_num, [{'product_id': 100002, 'quantity': 10}], freight_bill=50.0, performed_by='dock_api')
    assert rec_po['ok'] is True and rec_po['status'] == 'PARTIAL'

    # Auditing service
    book_id = auditing.create_cycle_count_book('RANDOM', count=2, blind_mode=True, created_by='auditor_api')
    rec_book = auditing.record_book_counts(
        book_id,
        [{'product_id': 100001, 'counted_qty': 25}, {'product_id': 100002, 'counted_qty': 14}],
        performed_by='counter_api',
    )
    assert rec_book['ok'] is True and rec_book['status'] == 'COMPLETED'
    summary = auditing.get_audit_summary_data()
    json.dumps(summary)
    assert summary['completed_books'] == 1
    assert summary['total_counted'] == 2


def test_logistics_fifo_receive_and_service_validation_guards(mock_db):
    """Verify `receive_sku_stock()` FIFO PO receipt and input guards across new services."""
    # FIFO PO-backed SKU receiving
    po_num = purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 30, 'unit_cost': 150.0}], '2030-07-01'
    )
    res = logistics.receive_sku_stock(100001, 20, freight_bill=100.0, performed_by='fifo_bot')
    assert res['ok'] is True and po_num in res['touched_pos']
    assert purchasing.get_po_details(po_num)[0]['status'] == 'PARTIAL'
    assert logistics.receive_sku_stock(100001, 0)['ok'] is False
    assert logistics.receive_sku_stock(100001, 5, freight_bill=-1)['ok'] is False
    assert logistics.receive_sku_stock(999999, 5)['ok'] is False
    assert logistics.receive_sku_stock('bad', 5)['ok'] is False

    # Stock summary & cycle count guards
    assert logistics.get_stock_summary('bad') is None
    assert logistics.get_stock_summary(999999) is None
    assert logistics.adjust_stock_cycle_count('bad', 5)['ok'] is False
    assert logistics.adjust_stock_cycle_count(100001, True)['ok'] is False
    assert logistics.adjust_stock_cycle_count(999999, 5)['ok'] is False

    # Catalog & Customer & Warehouse validation guards
    assert catalog.update_product_details('bad')['ok'] is False
    assert catalog.update_product_details(999999)['ok'] is False
    assert catalog.update_product_details(100001, units_per_pallet=-2)['ok'] is False
    assert catalog.set_product_pricing('bad', 10)['ok'] is False
    assert catalog.set_product_pricing(999999, 10)['ok'] is False
    assert catalog.delete_product_by_id('bad')['ok'] is False
    assert catalog.delete_product_by_id(999999)['ok'] is False
    assert catalog.delete_brand_by_id(999999)['ok'] is False
    assert catalog.delete_category_by_id(999999)['ok'] is False
    assert catalog.delete_sub_category_by_id(999999)['ok'] is False
    assert customers.apply_customer_payment(999999, 10)['ok'] is False
    assert customers.get_customer_payments('bad') == []
    assert customers.set_customer_credit_limit(999999, 100)['ok'] is False
    assert warehouse.get_location_detail('') is None
    assert warehouse.get_location_detail('MISSING') is None
    assert warehouse.update_location_specs('MISSING')['ok'] is False
    assert warehouse.delete_location_by_barcode('MISSING')['ok'] is False
    assert warehouse.assign_product_to_location(999999, 'X')['ok'] is False
    assert warehouse.unassign_product_from_location(999999, 'X')['ok'] is False

    # Purchasing & Auditing guards
    assert purchasing.set_reorder_point(999999, 10)['ok'] is False
    assert purchasing.auto_create_replenishment_pos(lead_days=-1)['ok'] is False
    assert purchasing.receive_po_lines(po_num, [], freight_bill=0)['ok'] is False
    assert purchasing.receive_po_lines(999999, [{'product_id': 100001, 'quantity': 5}])['ok'] is False
    assert purchasing.receive_po_lines(po_num, [{'product_id': 100001, 'quantity': -1}])['ok'] is False
    assert auditing.record_book_counts('bad', [])['ok'] is False
    assert auditing.record_book_counts(999999, [{'product_id': 100001, 'counted_qty': 1}])['ok'] is False


def test_phase1_services_handle_db_errors(monkeypatch, failing_db_factory):
    """Verify new Phase 1 service functions catch `sqlite3.Error`, roll back, and close connections."""
    import database

    def _fail(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    assert _fail(catalog.list_products)[0] == []
    assert _fail(lambda: catalog.get_product_detail(100001))[0] is None
    assert _fail(catalog.list_hierarchy)[0] == {'brands': [], 'categories': [], 'sub_categories': []}
    assert _fail(lambda: catalog.create_brand('X'))[1].rollback_calls == 1
    assert _fail(lambda: catalog.create_category('X'))[1].rollback_calls == 1
    assert _fail(lambda: catalog.create_sub_category(1, 'X'))[1].rollback_calls == 1
    assert _fail(lambda: catalog.create_product(1, 1, 'N', 'S', 'PC', 10))[1].rollback_calls == 1
    assert _fail(lambda: catalog.update_product_details(100001, 'N'))[1].rollback_calls == 1
    assert _fail(lambda: catalog.set_product_pricing(100001, 10))[1].rollback_calls == 1
    assert _fail(lambda: catalog.delete_product_by_id(100001))[1].rollback_calls == 1
    assert _fail(lambda: catalog.delete_brand_by_id(1))[1].rollback_calls == 1
    assert _fail(lambda: catalog.delete_category_by_id(1))[1].rollback_calls == 1
    assert _fail(lambda: catalog.delete_sub_category_by_id(1))[1].rollback_calls == 1

    assert _fail(customers.get_all_customers)[0] == []
    assert _fail(lambda: customers.create_customer('X', 100))[1].rollback_calls == 1
    assert _fail(lambda: customers.apply_customer_payment(1001, 50))[1].rollback_calls == 1
    assert _fail(lambda: customers.get_customer_payments(1001))[0] == []
    assert _fail(lambda: customers.set_customer_credit_limit(1001, 500))[1].rollback_calls == 1

    assert _fail(warehouse.get_locations)[0] == []
    assert _fail(lambda: warehouse.get_location_detail('A-1'))[0] is None
    assert _fail(lambda: warehouse.create_location('M', '1', 'D', 'A', '1', 'L1', 'Pick', 2))[1].rollback_calls == 1
    assert _fail(lambda: warehouse.update_location_specs('A-1', room='COLD'))[1].rollback_calls == 1
    assert _fail(lambda: warehouse.delete_location_by_barcode('A-1'))[1].rollback_calls == 1
    assert _fail(lambda: warehouse.assign_product_to_location(100001, 'A-1'))[1].rollback_calls == 1
    assert _fail(lambda: warehouse.unassign_product_from_location(100001, 'A-1'))[1].rollback_calls == 1

    assert _fail(lambda: logistics.adjust_stock_cycle_count(100001, 5, reason='Physical recount'))[1].rollback_calls == 1
    assert _fail(lambda: logistics.receive_sku_stock(100001, 5))[1].rollback_calls == 1
    assert _fail(lambda: quotes.get_contrasting_colors(100001))[0]['found'] is False
    assert _fail(lambda: quotes.build_quote_package(100001, mode=4, hero_qty=1))[0]['ok'] is False
    assert _fail(lambda: purchasing.set_reorder_point(100001, 10))[1].rollback_calls == 1
    assert _fail(lambda: purchasing.receive_po_lines(5001, [{'product_id': 100001, 'quantity': 1}]))[1].rollback_calls == 1
    assert _fail(auditing.get_audit_summary_data)[0]['total_counted'] == 0
    assert _fail(lambda: auditing.record_book_counts(1, [{'product_id': 100001, 'counted_qty': 1}]))[1].rollback_calls == 1

