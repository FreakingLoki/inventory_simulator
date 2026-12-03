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

