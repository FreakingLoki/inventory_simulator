"""
Unit Tests for Inventory Logistics & Product Catalog CRUD (`inventory.py`).

Covers dock receiving (`receive_po` partial/full deliveries & moving-average
freight cost), manual cycle-count reconciliation, multi-table product profile
lookups, catalog updates, referential-integrity deletion safeguards, and
dynamic Brand/Category/Sub-Category creation flows.
"""

from unittest.mock import patch
import inventory


# --- Logistics Tests ---

@patch('builtins.input', side_effect=['100001', '32', '160'])
def test_receive_po_partial_delivery(mock_input, mock_db):
    """Verify receiving a partial shipment updates on-hand/incoming counts and moving freight avg."""
    # 1. Execute receive_po() with mocked inputs: Product ID, Qty Received, Freight Bill
    inventory.receive_po()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    # 3. Assert logistics outcomes (87 + 32 = 119 on-hand; 62 - 32 = 30 remaining incoming)
    assert on_hand == 119
    assert incoming == 30

    # 4. Assert financial outcome ($160 / 32 = $5/unit; moving avg with $15 = ($15 + $5) / 2 = $10)
    assert avg_freight == 10.0


@patch('builtins.input', side_effect=['100001', '62', '310'])
def test_receive_po_full_delivery(mock_input, mock_db):
    """Verify a full delivery clears the incoming pipeline and resets `expected_restock_date`."""
    # 1. Execute receive_po() for the full expected 62 units
    inventory.receive_po()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming, restock_date = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    # 3. Assert logistics outcomes (87 + 62 = 149 on-hand; incoming pipeline cleared)
    assert on_hand == 149
    assert incoming == 0
    assert restock_date is None

    # 4. Assert financial outcome ($310 / 62 = $5/unit; moving avg with $15 = $10)
    assert avg_freight == 10.0


@patch('builtins.input', side_effect=['100001', '105'])
def test_cycle_count_adjustment(mock_input, mock_db):
    """Verify a manual cycle count overrides the system's recorded on-hand quantity."""
    # 1. Execute cycle_count() with physical floor count of 105
    inventory.cycle_count()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    on_hand = cursor.fetchone()[0]

    # 3. Assert system stock was adjusted from 87 to 105
    assert on_hand == 105


# --- Catalog CRUD Tests ---

@patch('builtins.input', side_effect=['100001'])
def test_view_product(mock_input, mock_db, capsys):
    """Verify `view_product()` joins catalog, logistics, and lifetime sales into its display card."""
    # 1. Execute view_product() for seeded item #100001
    inventory.view_product()

    # 2. Capture printed terminal output via pytest's capsys fixture
    captured = capsys.readouterr()
    output = captured.out

    # 3. Assert static catalog details reconstructed via 3NF JOINs
    assert "ITEM PROFILE: #100001 | Vertex Premium" in output
    assert "Description : Double-4 Siding (Snow White)" in output
    assert "Hierarchy   : Siding > Hero" in output
    assert "Unit/Price  : Square / $252.00" in output

    # 4. Assert active logistics data
    assert "On-Hand     : 87 Squares" in output
    assert "Incoming    : 62 (ETA: 2030-04-28)" in output

    # 5. Assert lifetime sales aggregation (0 sales in fresh mock_db)
    assert "Total Sold  : 0 Squares (Lifetime)" in output


@patch('builtins.input', side_effect=['100001', 'Premium Vinyl Siding', 'Midnight Blue', 'Box', '25'])
def test_update_product(mock_input, mock_db):
    """Verify `update_product()` persists modified product name, sub-type, unit, and units_per_pallet."""
    # 1. Execute update_product() with mocked prompts
    inventory.update_product()

    # 2. Query updated catalog row
    cursor = mock_db.cursor()
    cursor.execute("SELECT product_name, sub_type, unit, units_per_pallet FROM products WHERE product_id = 100001")
    name, sub_type, unit, units_per_pallet = cursor.fetchone()

    # 3. Assert changes were saved
    assert name == 'Premium Vinyl Siding'
    assert sub_type == 'Midnight Blue'
    assert unit == 'Box'
    assert units_per_pallet == 25


@patch('builtins.input', side_effect=['100001'])
def test_delete_product_safeguard(mock_input, mock_db, capsys):
    """Verify `delete_product()` blocks deletion when historical sales exist in `order_items`."""
    # 1. Setup: inject a historical sale for product #100001
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale) 
        VALUES (9999, 100001, 10, 252.0, 165.0)
    """)
    mock_db.commit()

    # 2. Attempt to delete product #100001
    inventory.delete_product()

    # 3. Capture terminal output and verify safeguard error message
    captured = capsys.readouterr()
    output = captured.out
    assert "ERROR: Cannot delete" in output
    assert "historical invoice" in output

    # 4. Verify neither catalog nor inventory rows were removed
    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1

    cursor.execute("SELECT COUNT(*) FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1


# --- Brand & Category Hierarchy Tests ---

@patch('builtins.input', side_effect=['Atlas Roofing'])
def test_add_brand_new(mock_input, mock_db):
    """Verify `add_brand()` inserts a brand-new manufacturer and returns its new ID."""
    new_id = inventory.add_brand()

    cursor = mock_db.cursor()
    cursor.execute("SELECT brand_name FROM brands WHERE brand_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'Atlas Roofing'


@patch('builtins.input', side_effect=['Vertex Premium'])
def test_add_brand_existing(mock_input, mock_db, capsys):
    """Verify `add_brand()` returns the existing ID and prevents duplicate entries."""
    # 'Vertex Premium' is pre-seeded as brand_id = 1 in mock_db
    existing_id = inventory.add_brand()
    output = capsys.readouterr().out

    assert existing_id == 1
    assert "already exists" in output


@patch('builtins.input', side_effect=['Vertex Premium'])
def test_remove_brand_safeguard(mock_input, mock_db, capsys):
    """Verify `remove_brand()` refuses to delete a brand that still owns active products."""
    inventory.remove_brand()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Brand'])
def test_remove_brand_success(mock_input, mock_db, capsys):
    """Verify `remove_brand()` deletes an unreferenced brand cleanly."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO brands (brand_name) VALUES ('Empty Brand')")
    mock_db.commit()

    inventory.remove_brand()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Siding'])
def test_remove_category_safeguard(mock_input, mock_db, capsys):
    """Verify `remove_category()` refuses to delete a category with active sub-categories."""
    inventory.remove_category()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Category'])
def test_remove_category_success(mock_input, mock_db, capsys):
    """Verify `remove_category()` deletes an unreferenced category cleanly."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO categories (category_name) VALUES ('Empty Category')")
    mock_db.commit()

    inventory.remove_category()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Roofing'])
def test_add_category_new(mock_input, mock_db):
    """Verify `add_category()` inserts a new top-level category and returns its ID."""
    new_id = inventory.add_category()

    cursor = mock_db.cursor()
    cursor.execute("SELECT category_name FROM categories WHERE category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'Roofing'


@patch('builtins.input', side_effect=['Siding'])
def test_add_category_existing(mock_input, mock_db, capsys):
    """Verify `add_category()` returns the existing ID and prevents duplicate categories."""
    existing_id = inventory.add_category()
    output = capsys.readouterr().out

    # 'Siding' is pre-seeded as category_id = 1 in mock_db
    assert existing_id == 1
    assert "already exists" in output


# --- Sub-Category Tests ---

@patch('builtins.input', side_effect=['J-Channel'])
def test_add_sub_category_new(mock_input, mock_db):
    """Verify `add_sub_category()` creates a new sub-category under an existing parent category."""
    # Pass category_id = 1 ('Siding')
    new_id = inventory.add_sub_category(1)

    cursor = mock_db.cursor()
    cursor.execute("SELECT sub_category_name FROM sub_categories WHERE sub_category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'J-Channel'


@patch('builtins.input', side_effect=['Hero'])
def test_add_sub_category_existing(mock_input, mock_db, capsys):
    """Verify `add_sub_category()` prevents duplicates within the same parent category."""
    # Category 1 ('Siding') already contains 'Hero' as sub_category_id = 1
    existing_id = inventory.add_sub_category(1)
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
    # 1. Execute add_product()
    inventory.add_product()

    # 2. Query the products catalog for the newly added item
    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT product_id, product_name, sub_type, unit_price, base_cost, units_per_pallet FROM products WHERE product_name = 'Single-7 Siding'")
    product = cursor.fetchone()

    # 3. Assert static catalog details saved correctly
    assert product is not None
    new_id = product[0]  # Expected to auto-increment to 100002 in mock_db
    assert product[1] == 'Single-7 Siding'
    assert product[2] == 'Matte Black'
    assert product[3] == 275.0
    assert product[4] == 160.0
    assert product[5] == 15

    # 4. Query and assert the detached inventory_status logistics row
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
    # 1. Execute add_product()
    inventory.add_product()

    cursor = mock_db.cursor()

    # 2. Assert the missing brand was created in `brands`
    cursor.execute("SELECT brand_id FROM brands WHERE brand_name = 'CertainTeed'")
    brand_res = cursor.fetchone()
    assert brand_res is not None
    new_brand_id = brand_res[0]

    # 3. Assert the new product is linked to the newly created brand_id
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

    inventory.view_product()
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

    # Change units_per_pallet from 20 -> 30; 30 * 2 pallets = 60 max units
    inventory.update_product()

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

    inventory.delete_product()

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

    inventory.add_product()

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
    assert mapping[2] == 30  # 10 units/pallet * 3 pallets


# --- Regression Tests for Validation & Edge Cases ---

@patch('builtins.input', side_effect=['100001', '0'])
def test_receive_po_zero_quantity_cancels_cleanly(mock_input, mock_db):
    """Verify receiving 0 units cancels before freight division and leaves stock/cost untouched."""
    inventory.receive_po()

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (87, 62)

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 15.0


@patch('builtins.input', side_effect=['100001', '-5'])
def test_cycle_count_rejects_negative_stock(mock_input, mock_db, capsys):
    """Verify `cycle_count()` rejects negative physical counts without modifying inventory."""
    inventory.cycle_count()
    output = capsys.readouterr().out

    assert "cannot be negative" in output
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 87


@patch('builtins.input', side_effect=['Roofing', 'Hero'])
def test_remove_sub_category_scoped_by_category(mock_input, mock_db, capsys):
    """Verify `remove_sub_category()` deletes only the targeted category's sub-category."""
    cursor = mock_db.cursor()
    # Add an empty 'Roofing' > 'Hero' alongside the populated 'Siding' > 'Hero'
    cursor.execute("INSERT INTO categories (category_id, category_name) VALUES (2, 'Roofing')")
    cursor.execute("INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 2, 'Hero')")
    mock_db.commit()

    inventory.remove_sub_category()
    output = capsys.readouterr().out

    assert "has been removed from 'Roofing'" in output
    # 'Siding' > 'Hero' (id=1) must remain intact while 'Roofing' > 'Hero' (id=2) is gone
    cursor.execute("SELECT sub_category_id FROM sub_categories WHERE sub_category_name = 'Hero'")
    assert cursor.fetchall() == [(1,)]


@patch('builtins.input', side_effect=['100001'])
def test_check_stock_status_displays_on_hand_and_eta(mock_input, mock_db, capsys):
    """Verify `check_stock_status()` uses `get_stock_level()` and `get_restock_info()`."""
    inventory.check_stock_status()
    output = capsys.readouterr().out

    assert "Product #100001 | On-Hand: 87 units" in output
    assert "Incoming Shipment: 62 units (ETA: 2030-04-28)" in output


@patch('builtins.input', side_effect=['100001'])
def test_view_product_displays_allocated_and_available(mock_input, mock_db, capsys):
    """Verify `view_product()` reports On-Hand, Allocated, and Available quantities."""
    cursor = mock_db.cursor()
    cursor.execute("UPDATE inventory_status SET quantity_allocated = 25 WHERE product_id = 100001")
    mock_db.commit()

    inventory.view_product()
    output = capsys.readouterr().out

    assert "On-Hand     : 87 Squares" in output
    assert "Allocated   : 25 Squares" in output
    assert "Available   : 62 Squares" in output


@patch('builtins.input', side_effect=['100001', '20'])
def test_cycle_count_warns_below_allocated(mock_input, mock_db, capsys):
    """Verify `cycle_count()` warns when physical stock drops below active soft allocations."""
    cursor = mock_db.cursor()
    cursor.execute("UPDATE inventory_status SET quantity_allocated = 30 WHERE product_id = 100001")
    mock_db.commit()

    inventory.cycle_count()
    output = capsys.readouterr().out

    assert "below currently allocated stock (30)" in output
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 20


def test_display_inventory_list_hero_vs_all(mock_db, capsys):
    """Verify `display_inventory_list()` filters to Heroes when requested and shows all otherwise."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (2, 1, 'J-Channel');
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price)
        VALUES (100002, 1, 2, 'J-Channel Trim', 'Snow White', 'PC', 17.5);
    """)
    mock_db.commit()

    inventory.display_inventory_list(only_heroes=True)
    hero_out = capsys.readouterr().out
    assert "Double-4 Siding" in hero_out
    assert "J-Channel Trim" not in hero_out

    inventory.display_inventory_list(only_heroes=False)
    all_out = capsys.readouterr().out
    assert "Double-4 Siding" in all_out
    assert "J-Channel Trim" in all_out


def test_inventory_logistics_and_crud_edge_paths(mock_db, capsys):
    """Verify error handling and edge cases across `inventory.py` logistics and CRUD helpers."""
    # receive_po: missing product, negative freight, non-numeric qty, and 0-incoming product
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price)
        VALUES (100002, 1, 1, 'No Incoming Item', 'White', 'PC', 10.0)
    """)
    cursor.execute("""
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date)
        VALUES (100002, 10, 0, NULL)
    """)
    mock_db.commit()

    with patch('builtins.input', side_effect=[
        '999999',
        '100002',
        '100001', '10', '-50',
        '100001', 'abc',
    ]):
        for _ in range(4):
            inventory.receive_po()
    rec_out = capsys.readouterr().out
    assert "not found in inventory" in rec_out
    assert "No incoming stock expected" in rec_out
    assert "Freight cost cannot be negative" in rec_out
    assert "Must be a whole number" in rec_out

    # cycle_count: missing product, matching count, non-numeric count
    with patch('builtins.input', side_effect=['999999', '100001', '87', '100001', 'abc']):
        for _ in range(3):
            inventory.cycle_count()
    cc_out = capsys.readouterr().out
    assert "not found" in cc_out
    assert "Count matches system" in cc_out
    assert "Must be a whole number" in cc_out

    # view_product / update_product / delete_product invalid & missing IDs
    with patch('builtins.input', side_effect=['abc', '999999', 'abc', '999999', 'abc', '999999']):
        inventory.view_product()
        inventory.view_product()
        inventory.update_product()
        inventory.update_product()
        inventory.delete_product()
        inventory.delete_product()
    crud_out = capsys.readouterr().out
    assert "Product ID must be a number" in crud_out
    assert "not found" in crud_out

    # check_stock_status: missing product and 0-incoming product
    with patch('builtins.input', side_effect=['999999', '100002']):
        inventory.check_stock_status()
        inventory.check_stock_status()
    stock_out = capsys.readouterr().out
    assert "not found in inventory" in stock_out
    assert "Incoming Shipment: None scheduled" in stock_out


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
        inventory.add_product()

    cursor = mock_db.cursor()
    cursor.execute("SELECT product_name, units_per_pallet FROM products WHERE product_name = '3x4 Downspout'")
    assert cursor.fetchone() == ('3x4 Downspout', 0)

    # Blank inputs and missing lookups for brand/category/sub-category helpers
    with patch('builtins.input', side_effect=['', '', '']):
        assert inventory.add_brand() is None
        assert inventory.add_category() is None
        assert inventory.add_sub_category(1) is None

    with patch('builtins.input', side_effect=['GhostBrand', 'GhostCat', 'Siding', 'GhostSub', 'Siding', 'Hero']):
        inventory.remove_brand()
        inventory.remove_category()
        inventory.remove_sub_category()
        inventory.remove_sub_category()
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
            inventory.update_product_pricing()

    out = capsys.readouterr().out
    assert "Product ID must be a number" in out
    assert "not found" in out
    assert "cannot be negative" in out
    assert "Invalid numeric entry" in out
    assert "Historical invoices remain unchanged" in out

    cursor = mock_db.cursor()
    cursor.execute("SELECT unit_price, base_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone() == (265.0, 150.0)


def test_inventory_management_menu_routes_all_options(capsys):
    """Verify `inventory_management_menu()` dispatches options 01-11, invalid selection, and 99."""
    inputs = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', 'bad', '99']
    with patch('builtins.input', side_effect=inputs), \
         patch('inventory.view_product') as m1, \
         patch('inventory.receive_po') as m2, \
         patch('inventory.cycle_count') as m3, \
         patch('inventory.add_product') as m4, \
         patch('inventory.update_product') as m5, \
         patch('inventory.delete_product') as m6, \
         patch('inventory.remove_brand') as m7, \
         patch('inventory.remove_category') as m8, \
         patch('inventory.remove_sub_category') as m9, \
         patch('inventory.check_stock_status') as m10, \
         patch('inventory.update_product_pricing') as m11:
        inventory.inventory_management_menu()

    for m in (m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11):
        m.assert_called_once()
    assert "Invalid selection" in capsys.readouterr().out




