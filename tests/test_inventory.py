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



