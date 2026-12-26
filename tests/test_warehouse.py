"""
Unit Tests for Warehouse Facility Mapping & Putaway Tools (`warehouse.py`).

Covers physical bin CRUD (`add_location`, `view_location`, `update_location`,
`delete_location`), capacity synchronization when bin pallet limits change,
product putaway with single primary-pick enforcement, and product removal
from bins prior to decommissioning racks.
"""

from unittest.mock import patch
import warehouse


def _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2):
    """Helper to insert a warehouse bin directly into the in-memory mock database."""
    barcode = f"MAIN-FL1-DRY-{aisle}-{rack}-{level}"
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO warehouse_locations
        (location_id, building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
        VALUES (?, 'MAIN', 'FL1', 'DRY', ?, ?, ?, ?, ?, ?)
    """, (loc_id, aisle, rack, level, loc_type, capacity, barcode))
    mock_db.commit()
    return barcode


@patch('builtins.input', side_effect=['main', 'fl1', 'dry', 'c', '5', 'l1', 'pick', '2'])
def test_add_location_success(mock_input, mock_db):
    """Verify `add_location()` normalizes coordinates and inserts a unique RF barcode."""
    warehouse.add_location()

    cursor = mock_db.cursor()
    cursor.execute("SELECT location_type, pallet_capacity, barcode FROM warehouse_locations")
    row = cursor.fetchone()

    assert row is not None
    assert row[0] == 'Pick'
    assert row[1] == 2
    assert row[2] == 'MAIN-FL1-DRY-C-5-L1'


@patch('builtins.input', side_effect=['MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', '2'])
def test_add_location_duplicate_barcode(mock_input, mock_db, capsys):
    """Verify `add_location()` rejects duplicate location barcodes gracefully."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1')

    warehouse.add_location()
    output = capsys.readouterr().out

    assert "already exists" in output


@patch('builtins.input', side_effect=['MAIN-FL1-DRY-A-1-L1'])
def test_view_location_displays_assigned_products(mock_input, mock_db, capsys):
    """Verify `view_location()` shows bin specs and any products mapped to that bin."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2)
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    warehouse.view_location()
    output = capsys.readouterr().out

    assert "LOCATION: MAIN-FL1-DRY-A-1-L1" in output
    assert "Double-4 Siding (Snow White) | Max Units: 40 (PRIMARY PICK)" in output


@patch('builtins.input', side_effect=['MAIN-FL1-DRY-A-1-L1', '', '', '5'])
def test_update_location_syncs_product_capacity(mock_input, mock_db):
    """Verify changing `pallet_capacity` recalculates `product_locations.max_unit_capacity`."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2)
    cursor = mock_db.cursor()
    # Seeded product #100001 has units_per_pallet = 20; initially 20 * 2 = 40
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    # Update pallet capacity from 2 -> 5; expected max_unit_capacity = 20 * 5 = 100
    warehouse.update_location()

    cursor.execute("SELECT pallet_capacity FROM warehouse_locations WHERE location_id = 1")
    assert cursor.fetchone()[0] == 5

    cursor.execute("SELECT max_unit_capacity FROM product_locations WHERE product_id = 100001 AND location_id = 1")
    assert cursor.fetchone()[0] == 100


@patch('builtins.input', side_effect=['100001', 'MAIN-FL1-DRY-A-1-L1', 'y', '100001', 'MAIN-FL1-DRY-A-2-L1', 'y'])
def test_assign_product_to_bin_enforces_single_primary_pick(mock_input, mock_db):
    """Verify assigning a new primary pick bin demotes the previous primary pick bin."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2)
    _seed_location(mock_db, loc_id=2, aisle='A', rack='2', level='L1', loc_type='Pick', capacity=3)

    # First assignment sets location 1 as primary pick (20 * 2 = 40)
    warehouse.assign_product_to_bin()
    # Second assignment sets location 2 as primary pick (20 * 3 = 60) and demotes location 1
    warehouse.assign_product_to_bin()

    cursor = mock_db.cursor()
    cursor.execute("""
        SELECT location_id, is_primary_pick, max_unit_capacity
        FROM product_locations
        WHERE product_id = 100001
        ORDER BY location_id
    """)
    rows = cursor.fetchall()

    assert rows == [
        (1, 0, 40),  # Demoted to Overstock
        (2, 1, 60),  # Active Primary Pick
    ]


@patch('builtins.input', side_effect=['MAIN-FL1-DRY-A-1-L1'])
def test_delete_location_blocked_when_occupied(mock_input, mock_db, capsys):
    """Verify `delete_location()` refuses to decommission a bin with assigned products."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1')
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    warehouse.delete_location()
    output = capsys.readouterr().out

    assert "DELETION BLOCKED" in output
    cursor.execute("SELECT COUNT(*) FROM warehouse_locations WHERE location_id = 1")
    assert cursor.fetchone()[0] == 1


@patch('builtins.input', side_effect=['100001', 'MAIN-FL1-DRY-A-1-L1', 'MAIN-FL1-DRY-A-1-L1', 'y'])
def test_remove_product_from_bin_enables_decommission(mock_input, mock_db):
    """Verify `remove_product_from_bin()` clears a bin so `delete_location()` can succeed."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1')
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    # Step 1: Unassign the product from the bin
    warehouse.remove_product_from_bin()
    cursor.execute("SELECT COUNT(*) FROM product_locations WHERE location_id = 1")
    assert cursor.fetchone()[0] == 0

    # Step 2: Decommission the now-empty bin
    warehouse.delete_location()
    cursor.execute("SELECT COUNT(*) FROM warehouse_locations WHERE location_id = 1")
    assert cursor.fetchone()[0] == 0


def test_add_location_validation(mock_db, capsys):
    """Verify `add_location()` rejects invalid location types and non-positive pallet capacities."""
    # Invalid location_type ('Overflow')
    with patch('builtins.input', side_effect=['MAIN', 'FL1', 'DRY', 'D', '1', 'L1', 'Overflow']):
        warehouse.add_location()
    assert "Must be 'Pick' or 'Storage'" in capsys.readouterr().out

    # Non-positive pallet_capacity (0)
    with patch('builtins.input', side_effect=['MAIN', 'FL1', 'DRY', 'D', '1', 'L1', 'Pick', '0']):
        warehouse.add_location()
    assert "must be greater than zero" in capsys.readouterr().out

    cursor = mock_db.cursor()
    cursor.execute("SELECT COUNT(*) FROM warehouse_locations")
    assert cursor.fetchone()[0] == 0


def test_warehouse_error_and_edge_paths(mock_db, capsys):
    """Verify validation and not-found edge cases across `warehouse.py` operations."""
    # add_location: blank coordinate and non-numeric capacity
    with patch('builtins.input', side_effect=['MAIN', '', 'DRY', 'A', '1', 'L1']):
        warehouse.add_location()
    with patch('builtins.input', side_effect=['MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 'abc']):
        warehouse.add_location()
    out = capsys.readouterr().out
    assert "coordinate fields are required" in out
    assert "Invalid capacity" in out

    # Seed empty bin #1
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1')

    # view_location: missing bin + empty bin
    with patch('builtins.input', side_effect=['MISSING', 'MAIN-FL1-DRY-A-1-L1']):
        warehouse.view_location()
        warehouse.view_location()
    view_out = capsys.readouterr().out
    assert "not found" in view_out
    assert "[Empty - No products assigned]" in view_out

    # update_location: missing bin, invalid type, non-positive cap, non-numeric cap
    with patch('builtins.input', side_effect=[
        'MISSING',
        'MAIN-FL1-DRY-A-1-L1', 'Overflow',
        'MAIN-FL1-DRY-A-1-L1', '', '', '0',
        'MAIN-FL1-DRY-A-1-L1', '', '', 'abc',
    ]):
        for _ in range(4):
            warehouse.update_location()
    upd_out = capsys.readouterr().out
    assert "not found" in upd_out
    assert "Must be 'Pick' or 'Storage'" in upd_out
    assert "greater than zero" in upd_out
    assert "Capacity must be a number" in upd_out

    # delete_location: missing bin + cancelled confirmation ('n')
    with patch('builtins.input', side_effect=['MISSING', 'MAIN-FL1-DRY-A-1-L1', 'n']):
        warehouse.delete_location()
        warehouse.delete_location()
    del_out = capsys.readouterr().out
    assert "not found" in del_out
    assert "Deletion cancelled" in del_out


def test_assign_and_remove_bin_edge_cases(mock_db, capsys):
    """Verify edge cases for `assign_product_to_bin()` and `remove_product_from_bin()`."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2)
    cursor = mock_db.cursor()
    # Add a product with 0 units_per_pallet
    cursor.execute("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, units_per_pallet)
        VALUES (100002, 1, 1, 'Custom Trim', 'White', 'PC', 15.0, 0)
    """)
    mock_db.commit()

    # assign_product_to_bin: invalid id, missing product, missing bin, 0-pallet warning + duplicate IntegrityError
    with patch('builtins.input', side_effect=[
        'abc',
        '999999',
        '100001', 'NO-SUCH-BIN',
        '100002', 'MAIN-FL1-DRY-A-1-L1', 'n',
        '100002', 'MAIN-FL1-DRY-A-1-L1', 'n',
    ]):
        for _ in range(5):
            warehouse.assign_product_to_bin()
    assign_out = capsys.readouterr().out
    assert "Product ID must be a number" in assign_out
    assert "Product ID #999999 not found" in assign_out
    assert "Location 'NO-SUCH-BIN' not found" in assign_out
    assert "0 units per pallet" in assign_out
    assert "already assigned to this specific bin" in assign_out

    # remove_product_from_bin: invalid id, missing bin, product not assigned to bin
    with patch('builtins.input', side_effect=[
        'abc',
        '100001', 'NO-SUCH-BIN',
        '100001', 'MAIN-FL1-DRY-A-1-L1',
    ]):
        for _ in range(3):
            warehouse.remove_product_from_bin()
    rem_out = capsys.readouterr().out
    assert "Product ID must be a number" in rem_out
    assert "Location 'NO-SUCH-BIN' not found" in rem_out
    assert "not currently assigned" in rem_out


def test_list_locations_all_filters(mock_db, capsys):
    """Verify `list_locations()` filters occupied bins, empty pick/storage bins, and aisle/zone search."""
    _seed_location(mock_db, loc_id=1, aisle='A', rack='1', level='L1', loc_type='Pick', capacity=2)
    _seed_location(mock_db, loc_id=2, aisle='A', rack='2', level='L1', loc_type='Pick', capacity=2)
    _seed_location(mock_db, loc_id=3, aisle='B', rack='1', level='L2', loc_type='Storage', capacity=4)
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
        VALUES (100001, 1, 1, 40)
    """)
    mock_db.commit()

    # 1. Invalid filter selection
    with patch('builtins.input', side_effect=['99']):
        warehouse.list_locations()
    assert "Invalid selection" in capsys.readouterr().out

    # 2. Occupied bins
    with patch('builtins.input', side_effect=['01']):
        warehouse.list_locations()
    occ_out = capsys.readouterr().out
    assert "OCCUPIED WAREHOUSE BINS" in occ_out
    assert "MAIN-FL1-DRY-A-1-L1" in occ_out
    assert "Showing 1 of 1 matching locations" in occ_out

    # 3. Empty Pick slots (should show A-2-L1, not occupied A-1-L1)
    with patch('builtins.input', side_effect=['02']):
        warehouse.list_locations()
    pick_out = capsys.readouterr().out
    assert "EMPTY PICK SLOTS" in pick_out
    assert "MAIN-FL1-DRY-A-2-L1" in pick_out
    assert "MAIN-FL1-DRY-A-1-L1" not in pick_out

    # 4. Empty Storage bins (should show B-1-L2)
    with patch('builtins.input', side_effect=['03']):
        warehouse.list_locations()
    stor_out = capsys.readouterr().out
    assert "EMPTY STORAGE BINS" in stor_out
    assert "MAIN-FL1-DRY-B-1-L2" in stor_out

    # 5. Search by Aisle='B' and Zone='DRY'
    with patch('builtins.input', side_effect=['04', 'B', 'DRY']):
        warehouse.list_locations()
    search_out = capsys.readouterr().out
    assert "MAIN-FL1-DRY-B-1-L2" in search_out
    assert "Showing 1 of 1 matching locations" in search_out


def test_facility_management_menu_routes_all_options(capsys):
    """Verify `facility_management_menu()` dispatches options 01-07, invalid choice, and 99."""
    inputs = ['01', '02', '03', '04', '05', '06', '07', 'bad', '99']
    with patch('builtins.input', side_effect=inputs), \
         patch('warehouse.view_location') as m1, \
         patch('warehouse.add_location') as m2, \
         patch('warehouse.update_location') as m3, \
         patch('warehouse.delete_location') as m4, \
         patch('warehouse.assign_product_to_bin') as m5, \
         patch('warehouse.remove_product_from_bin') as m6, \
         patch('warehouse.list_locations') as m7:
        warehouse.facility_management_menu()

    m1.assert_called_once()
    m2.assert_called_once()
    m3.assert_called_once()
    m4.assert_called_once()
    m5.assert_called_once()
    m6.assert_called_once()
    m7.assert_called_once()
    assert "Invalid selection" in capsys.readouterr().out


def test_warehouse_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and cleanup across `warehouse.py`."""
    import database

    def _run_with_failing(fn, inputs=()):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        with patch('builtins.input', side_effect=list(inputs)):
            fn()
        assert conn.closed is True
        return conn

    _run_with_failing(warehouse.add_location, ['MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', '2'])
    _run_with_failing(warehouse.view_location, ['MAIN-FL1-DRY-A-1-L1'])
    c_upd = _run_with_failing(warehouse.update_location, ['MAIN-FL1-DRY-A-1-L1'])
    assert c_upd.rollback_calls == 1
    _run_with_failing(warehouse.delete_location, ['MAIN-FL1-DRY-A-1-L1'])
    c_assign = _run_with_failing(lambda: warehouse.assign_product_to_bin(100001))
    assert c_assign.rollback_calls == 1
    c_rem = _run_with_failing(warehouse.remove_product_from_bin, ['100001', 'MAIN-FL1-DRY-A-1-L1'])
    assert c_rem.rollback_calls == 1
    _run_with_failing(warehouse.list_locations, ['01'])

    assert "Database Error:" in capsys.readouterr().out



