"""
Unit Tests for Product Catalog & Hierarchy CRUD (`catalog.py`).

Covers multi-table product profile lookups, catalog listing (hero vs. full),
product creation/updates/pricing/deletion, referential-integrity safeguards,
warehouse bin capacity synchronization, and dynamic Brand/Category/Sub-Category
management.
"""

from unittest.mock import patch
import catalog


@patch('builtins.input', side_effect=['100001'])
def test_view_product(mock_input, mock_db, capsys):
    """Verify `view_product()` joins catalog, logistics, and lifetime sales into its display card."""
    catalog.view_product()

    captured = capsys.readouterr()
    output = captured.out

    assert "ITEM PROFILE: #100001 | Vertex Premium" in output
    assert "Description : Double-4 Siding (Snow White)" in output
    assert "Hierarchy   : Siding > Hero" in output
    assert "Unit/Price  : Square / $252.00" in output
    assert "On-Hand     : 87 Squares" in output
    assert "Incoming    : 62 (ETA: 2030-04-28)" in output
    assert "Total Sold  : 0 Squares (Lifetime)" in output


@patch('builtins.input', side_effect=['100001', 'Premium Vinyl Siding', 'Midnight Blue', 'Box', '25'])
def test_update_product(mock_input, mock_db):
    """Verify `update_product()` persists modified product name, sub-type, unit, and units_per_pallet."""
    catalog.update_product()

    cursor = mock_db.cursor()
    cursor.execute("SELECT product_name, sub_type, unit, units_per_pallet FROM products WHERE product_id = 100001")
    name, sub_type, unit, units_per_pallet = cursor.fetchone()

    assert name == 'Premium Vinyl Siding'
    assert sub_type == 'Midnight Blue'
    assert unit == 'Box'
    assert units_per_pallet == 25


@patch('builtins.input', side_effect=['100001'])
def test_delete_product_safeguard(mock_input, mock_db, capsys):
    """Verify `delete_product()` blocks deletion when historical sales exist in `order_items`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale) 
        VALUES (9999, 100001, 10, 252.0, 165.0)
    """)
    mock_db.commit()

    catalog.delete_product()

    output = capsys.readouterr().out
    assert "ERROR: Cannot delete" in output
    assert "historical invoice" in output

    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1

    cursor.execute("SELECT COUNT(*) FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1


@patch('builtins.input', side_effect=['100001'])
def test_delete_product_blocked_by_purchase_order(mock_input, mock_db, capsys):
    """Verify `delete_product()` blocks deletion when the SKU appears on a purchase order in `po_items`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO purchase_orders (po_number, brand_id, order_date, expected_delivery_date, status)
        VALUES (5001, 1, '2026-12-01', '2026-12-15', 'OPEN')
    """)
    cursor.execute("""
        INSERT INTO po_items (po_number, product_id, quantity_ordered, unit_cost)
        VALUES (5001, 100001, 25, 150.0)
    """)
    mock_db.commit()

    catalog.delete_product()

    output = capsys.readouterr().out
    assert "ERROR: Cannot delete" in output
    assert "purchase order line" in output

    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1


@patch('builtins.input', side_effect=['100001', '100001'])
def test_delete_product_blocked_by_audit_history(mock_input, mock_db, capsys):
    """Verify `delete_product()` blocks deletion when the SKU has ledger transactions or cycle count books."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO inventory_transactions (
            product_id, transaction_type, quantity_delta, quantity_before, quantity_after, reference_id, notes, created_at
        )
        VALUES (100001, 'CYCLE_COUNT', 5, 82, 87, 'MANUAL', 'Audit test', '2026-12-13 10:00:00')
    """)
    mock_db.commit()

    catalog.delete_product()
    out1 = capsys.readouterr().out
    assert "audit ledger transaction" in out1

    cursor.execute("DELETE FROM inventory_transactions WHERE product_id = 100001")
    cursor.execute("""
        INSERT INTO cycle_count_books (book_id, book_name, strategy, scope_filter, blind_mode, status, created_at)
        VALUES (1, 'Test Book', 'RANDOM', 'Sample 1', 1, 'OPEN', '2026-12-13 10:00:00')
    """)
    cursor.execute("""
        INSERT INTO cycle_count_items (book_id, product_id) VALUES (1, 100001)
    """)
    mock_db.commit()

    catalog.delete_product()
    out2 = capsys.readouterr().out
    assert "cycle count book sheet" in out2

    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1


# --- Brand & Category Hierarchy Tests ---

@patch('builtins.input', side_effect=['Atlas Roofing'])
def test_add_brand_new(mock_input, mock_db):
    """Verify `add_brand()` inserts a brand-new manufacturer and returns its new ID."""
    new_id = catalog.add_brand()

    cursor = mock_db.cursor()
    cursor.execute("SELECT brand_name FROM brands WHERE brand_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'Atlas Roofing'


@patch('builtins.input', side_effect=['Vertex Premium'])
def test_add_brand_existing(mock_input, mock_db, capsys):
    """Verify `add_brand()` returns the existing ID and prevents duplicate entries."""
    existing_id = catalog.add_brand()
    output = capsys.readouterr().out

    assert existing_id == 1
    assert "already exists" in output


@patch('builtins.input', side_effect=['Vertex Premium'])
def test_remove_brand_safeguard(mock_input, mock_db, capsys):
    """Verify `remove_brand()` refuses to delete a brand that still owns active products."""
    catalog.remove_brand()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Brand'])
def test_remove_brand_success(mock_input, mock_db, capsys):
    """Verify `remove_brand()` deletes an unreferenced brand cleanly."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO brands (brand_name) VALUES ('Empty Brand')")
    mock_db.commit()

    catalog.remove_brand()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Siding'])
def test_remove_category_safeguard(mock_input, mock_db, capsys):
    """Verify `remove_category()` refuses to delete a category with active sub-categories."""
    catalog.remove_category()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Category'])
def test_remove_category_success(mock_input, mock_db, capsys):
    """Verify `remove_category()` deletes an unreferenced category cleanly."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO categories (category_name) VALUES ('Empty Category')")
    mock_db.commit()

    catalog.remove_category()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Roofing'])
def test_add_category_new(mock_input, mock_db):
    """Verify `add_category()` inserts a new top-level category and returns its ID."""
    new_id = catalog.add_category()

    cursor = mock_db.cursor()
    cursor.execute("SELECT category_name FROM categories WHERE category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'Roofing'


@patch('builtins.input', side_effect=['Siding'])
def test_add_category_existing(mock_input, mock_db, capsys):
    """Verify `add_category()` returns the existing ID and prevents duplicate categories."""
    existing_id = catalog.add_category()
    output = capsys.readouterr().out

    assert existing_id == 1
    assert "already exists" in output


# --- Sub-Category Tests ---

@patch('builtins.input', side_effect=['J-Channel'])
def test_add_sub_category_new(mock_input, mock_db):
    """Verify `add_sub_category()` creates a new sub-category under an existing parent category."""
    new_id = catalog.add_sub_category(1)

    cursor = mock_db.cursor()
    cursor.execute("SELECT sub_category_name FROM sub_categories WHERE sub_category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'J-Channel'


@patch('builtins.input', side_effect=['Hero'])
def test_add_sub_category_existing(mock_input, mock_db, capsys):
    """Verify `add_sub_category()` prevents duplicates within the same parent category."""
    existing_id = catalog.add_sub_category(1)
    output = capsys.readouterr().out

    assert existing_id == 1
    assert "already exists" in output


# --- End-to-End Product Creation Tests ---

@patch('builtins.input', side_effect=[
    'Vertex Premium',  # 1. Brand search
    'Siding',          # 2. Category search
    'Hero',            # 3. Sub-Category search
    'Single-7 Siding', # 4. Product Name
    'Matte Black',     # 5. Sub-Type (Color/Style)
    'Square',          # 6. Unit of Measure
    '275.00',          # 7. Unit Price
    '160.00',          # 8. Base Cost (Wholesale)
    '50',              # 9. Initial Qty on Hand
    '20',              # 10. Incoming Qty
    '15',              # 11. Units Per Pallet
    '2030-05-15',      # 12. Expected Restock Date
    'n'                # 13. Skip immediate bin assignment
])
def test_add_product_existing_hierarchy(mock_input, mock_db):
    """Verify `add_product()` inserts both catalog and logistics rows for an existing hierarchy."""
    catalog.add_product()

    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT product_id, product_name, sub_type, unit_price, base_cost, units_per_pallet FROM products WHERE product_name = 'Single-7 Siding'")
    product = cursor.fetchone()

    assert product is not None
    new_id = product[0]
    assert product[1] == 'Single-7 Siding'
    assert product[2] == 'Matte Black'
    assert product[3] == 275.0
    assert product[4] == 160.0
    assert product[5] == 15

    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = ?",
        (new_id,))
    status = cursor.fetchone()

    assert status is not None
    assert status[0] == 50
    assert status[1] == 20
    assert status[2] == '2030-05-15'


@patch('builtins.input', side_effect=[
    'CertainTeed',  # 1. Brand search (not found -> diverts to add_brand)
    'CertainTeed',  # 2. add_brand() prompt triggered dynamically
    'Siding',       # 3. Category search (found)
    'Hero',         # 4. Sub-Category search (found)
    'Monogram',     # 5. Product Name
    'Pacific Blue', # 6. Sub-Type
    'Square',       # 7. Unit of Measure
    '300.00',       # 8. Unit Price
    '',             # 9. Base Cost (blank -> defaults to 0.0)
    '100',          # 10. Initial Qty on Hand
    '0',            # 11. Incoming Qty
    '24',           # 12. Units Per Pallet
    '',             # 13. Expected Restock Date (blank -> None)
    'n'             # 14. Skip immediate bin assignment
])
def test_add_product_dynamic_brand(mock_input, mock_db):
    """Verify `add_product()` dynamically creates a missing brand and links the new product to it."""
    catalog.add_product()

    cursor = mock_db.cursor()
    cursor.execute("SELECT brand_id FROM brands WHERE brand_name = 'CertainTeed'")
    brand_res = cursor.fetchone()
    assert brand_res is not None
    new_brand_id = brand_res[0]

    cursor.execute("SELECT product_name FROM products WHERE brand_id = ?", (new_brand_id,))
    assert cursor.fetchone()[0] == 'Monogram'


# --- Warehouse Mapping Integration Tests ---

@patch('builtins.input', side_effect=['100001'])
def test_view_product_with_bin_assignments(mock_input, mock_db, capsys):
    """Verify `view_product()` displays pallet multiplier and live Pick/Overstock bin assignments."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO warehouse_locations (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (1, 'MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-1-L1'),
               (2, 'MAIN', 'FL1', 'DRY', 'A', '1', 'L2', 'Storage', 4, 'MAIN-FL1-DRY-A-1-L2')
    """)
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40),
               (100001, 2, 0, 80)
    """)
    mock_db.commit()

    catalog.view_product()
    output = capsys.readouterr().out

    assert "Pallet Qty  : 20 Squares / pallet" in output
    assert "Pick Bin    : MAIN-FL1-DRY-A-1-L1 (Max: 40)" in output
    assert "Overstock   : MAIN-FL1-DRY-A-1-L2 (Max: 80)" in output


@patch('builtins.input', side_effect=['100001', '', '', '', '30'])
def test_update_product_syncs_bin_capacity(mock_input, mock_db):
    """Verify updating `units_per_pallet` recalculates `product_locations.max_unit_capacity`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO warehouse_locations (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (1, 'MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-1-L1')
    """)
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    catalog.update_product()

    cursor.execute("SELECT max_unit_capacity FROM product_locations WHERE product_id = 100001 AND location_id = 1")
    assert cursor.fetchone()[0] == 60


@patch('builtins.input', side_effect=['100001'])
def test_delete_product_cascades_bin_assignments(mock_input, mock_db):
    """Verify `delete_product()` cascades cleanup to `product_locations` when deleting an unsold SKU."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO warehouse_locations (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (1, 'MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2, 'MAIN-FL1-DRY-A-1-L1')
    """)
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    catalog.delete_product()

    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 0
    cursor.execute("SELECT COUNT(*) FROM product_locations WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 0


@patch('builtins.input', side_effect=[
    'Vertex Premium',      # 1. Brand search
    'Siding',              # 2. Category search
    'Hero',                # 3. Sub-Category search
    'Cedar Shake Siding',  # 4. Product Name
    'Weathered Grey',      # 5. Sub-Type
    'Square',              # 6. Unit of Measure
    '320.00',              # 7. Unit Price
    '190.00',              # 8. Base Cost
    '40',                  # 9. Initial Qty on Hand
    '0',                   # 10. Incoming Qty
    '10',                  # 11. Units Per Pallet
    '',                    # 12. Expected Restock Date
    'y',                   # 13. Assign to bin immediately
    'MAIN-FL1-DRY-B-2-L1', # 14. Destination Barcode
    'y'                    # 15. Mark as Primary Pick
])
def test_add_product_with_immediate_bin_assignment(mock_input, mock_db):
    """Verify `add_product()` can hand off directly to `warehouse.assign_product_to_bin()`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO warehouse_locations (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (10, 'MAIN', 'FL1', 'DRY', 'B', '2', 'L1', 'Pick', 3, 'MAIN-FL1-DRY-B-2-L1')
    """)
    mock_db.commit()

    catalog.add_product()

    cursor.execute("SELECT product_id FROM products WHERE product_name = 'Cedar Shake Siding'")
    new_id = cursor.fetchone()[0]

    cursor.execute("""
        SELECT location_id, is_primary_pick, max_unit_capacity
        FROM product_locations
        WHERE product_id = ?
    """, (new_id,))
    mapping = cursor.fetchone()

    assert mapping is not None
    assert mapping[0] == 10
    assert mapping[1] == 1
    assert mapping[2] == 30


# --- Display, Edge Cases, & Pricing Tests ---

@patch('builtins.input', side_effect=['Roofing', 'Hero'])
def test_remove_sub_category_scoped_by_category(mock_input, mock_db, capsys):
    """Verify `remove_sub_category()` deletes only the targeted category's sub-category."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO categories (category_id, category_name) VALUES (2, 'Roofing')")
    cursor.execute("INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 2, 'Hero')")
    mock_db.commit()

    catalog.remove_sub_category()
    output = capsys.readouterr().out

    assert "has been removed from 'Roofing'" in output
    cursor.execute("SELECT sub_category_id FROM sub_categories WHERE sub_category_name = 'Hero'")
    assert cursor.fetchall() == [(1,)]


@patch('builtins.input', side_effect=['100001'])
def test_view_product_displays_allocated_and_available(mock_input, mock_db, capsys):
    """Verify `view_product()` reports On-Hand, Allocated, and Available quantities."""
    cursor = mock_db.cursor()
    cursor.execute("UPDATE inventory_status SET quantity_allocated = 25 WHERE product_id = 100001")
    mock_db.commit()

    catalog.view_product()
    output = capsys.readouterr().out

    assert "On-Hand     : 87 Squares" in output
    assert "Allocated   : 25 Squares" in output
    assert "Available   : 62 Squares" in output


def test_display_inventory_list_hero_vs_all(mock_db, capsys):
    """Verify `display_inventory_list()` filters to Heroes when requested and shows all otherwise."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 1, 'J-Channel');
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price)
        VALUES (100002, 1, 2, 'J-Channel Trim', 'Snow White', 'PC', 17.5);
    """)
    mock_db.commit()

    catalog.display_inventory_list(only_heroes=True)
    hero_out = capsys.readouterr().out
    assert "Double-4 Siding" in hero_out
    assert "J-Channel Trim" not in hero_out

    catalog.display_inventory_list(only_heroes=False)
    all_out = capsys.readouterr().out
    assert "Double-4 Siding" in all_out
    assert "J-Channel Trim" in all_out


def test_catalog_crud_invalid_and_missing_id_paths(mock_db, capsys):
    """Verify error handling for invalid and missing Product IDs across catalog CRUD functions."""
    with patch('builtins.input', side_effect=['abc', '999999', 'abc', '999999', 'abc', '999999']):
        catalog.view_product()
        catalog.view_product()
        catalog.update_product()
        catalog.update_product()
        catalog.delete_product()
        catalog.delete_product()
    crud_out = capsys.readouterr().out
    assert "Product ID must be a number" in crud_out
    assert "not found" in crud_out


def test_add_product_dynamic_category_and_lookup_edge_cases(mock_db, capsys):
    """Verify dynamic category/sub-category creation in `add_product()` and empty/missing lookup helpers."""
    with patch('builtins.input', side_effect=[
        'Vertex Premium', # Brand found
        'Gutters',        # Category missing -> diverts to add_category()
        'Gutters',        # add_category() prompt
        'Downspout',      # Sub-Category missing -> diverts to add_sub_category()
        'Downspout',      # add_sub_category() prompt
        '3x4 Downspout',  # Product Name
        'White',          # Sub-Type
        'PC',             # Unit
        '22.50',          # Price
        '12.00',          # Base Cost
        '40',             # Qty On Hand
        '10',             # Qty Incoming
        'not-a-num',      # Units per pallet (falls back to 0)
        '',               # Restock date -> None
        'n',              # Skip bin assignment
    ]):
        catalog.add_product()

    cursor = mock_db.cursor()
    cursor.execute("SELECT product_name, units_per_pallet FROM products WHERE product_name = '3x4 Downspout'")
    assert cursor.fetchone() == ('3x4 Downspout', 0)

    with patch('builtins.input', side_effect=['', '', '']):
        assert catalog.add_brand() is None
        assert catalog.add_category() is None
        assert catalog.add_sub_category(1) is None

    with patch('builtins.input', side_effect=['GhostBrand', 'GhostCat', 'Siding', 'GhostSub', 'Siding', 'Hero']):
        catalog.remove_brand()
        catalog.remove_category()
        catalog.remove_sub_category()
        catalog.remove_sub_category()
    rem_out = capsys.readouterr().out
    assert "Brand not found" in rem_out
    assert "Category not found" in rem_out
    assert "not found" in rem_out
    assert "Cannot delete" in rem_out


def test_update_product_pricing_success_and_validation(mock_db, capsys):
    """Verify `update_product_pricing()` updates price/cost, preserves defaults, and validates input."""
    with patch('builtins.input', side_effect=[
        'abc',                  # Invalid ID
        '999999',               # Missing product
        '100001', '-10', '',    # Negative price rejected
        '100001', 'bad', '',    # Non-numeric input rejected
        '100001', '265.00', '', # Update price only; keep base_cost (150.0)
    ]):
        for _ in range(5):
            catalog.update_product_pricing()

    out = capsys.readouterr().out
    assert "Product ID must be a number" in out
    assert "not found" in out
    assert "cannot be negative" in out
    assert "Invalid numeric entry" in out
    assert "Historical invoices remain unchanged" in out

    cursor = mock_db.cursor()
    cursor.execute("SELECT unit_price, base_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone() == (265.0, 150.0)


def test_catalog_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and cleanup across `catalog.py`."""
    import database

    def _run_with_failing(fn, inputs=()):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        with patch('builtins.input', side_effect=list(inputs)):
            res = fn()
        assert conn.closed is True
        return res, conn

    _run_with_failing(catalog.display_inventory_list)
    _, c_add = _run_with_failing(catalog.add_product, ['Vertex Premium'])
    assert c_add.rollback_calls == 1
    res, _ = _run_with_failing(catalog.add_brand, ['BrandX'])
    assert res is None
    res, _ = _run_with_failing(catalog.add_category, ['CatX'])
    assert res is None
    res, _ = _run_with_failing(lambda: catalog.add_sub_category(1), ['SubX'])
    assert res is None
    _run_with_failing(catalog.view_product, ['100001'])
    _, c_upd = _run_with_failing(catalog.update_product, ['100001'])
    assert c_upd.rollback_calls == 1
    _, c_price = _run_with_failing(catalog.update_product_pricing, ['100001'])
    assert c_price.rollback_calls == 1
    _, c_del = _run_with_failing(catalog.delete_product, ['100001'])
    assert c_del.rollback_calls == 1
    _run_with_failing(catalog.remove_brand, ['BrandX'])
    _run_with_failing(catalog.remove_category, ['CatX'])
    _run_with_failing(catalog.remove_sub_category, ['CatX', 'SubX'])

    out = capsys.readouterr().out
    assert "Transaction rolled back" in out
    assert "Database Error:" in out

