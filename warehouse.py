"""
Warehouse Facility Mapping & Putaway Management Module.

Provides CRUD operations for physical warehouse bin locations (`warehouse_locations`)
and handles the "Putaway" workflow (`product_locations`) that links catalog items
to primary pick-slots and overstock storage bins with calculated unit capacities.
"""

import sqlite3
import database


def add_location():
    """
    Interactively create a new physical warehouse bin location.

    Prompts for spatial coordinates (building, floor, room/zone, aisle, rack,
    level), location type (Pick vs. Storage), and pallet capacity. Synthesizes
    a standardized RF-scannable barcode (`BUILDING-FLOOR-ROOM-AISLE-RACK-LEVEL`)
    and inserts the new bin into `warehouse_locations`.
    """
    print("\n--- Create New Bin Location ---")

    # Collect spatial coordinates and normalize casing for uniform barcode formatting
    building = input("Building (e.g., MAIN): ").strip().upper()
    floor = input("Floor (e.g., FL1): ").strip().upper()
    room = input("Room/Zone (e.g., DRY, COLD): ").strip().upper()
    aisle = input("Aisle (e.g., A, B): ").strip().upper()
    rack = input("Rack Number: ").strip()
    level = input("Level (e.g., L1, L2): ").strip().upper()

    if not all([building, floor, room, aisle, rack, level]):
        print("[!] All location coordinate fields are required.")
        return

    location_type = input("Location Type (Pick or Storage): ").strip().capitalize()
    if location_type not in ("Pick", "Storage"):
        print("[!] Invalid location type. Must be 'Pick' or 'Storage'.")
        return

    # Validate that pallet capacity is a positive integer
    try:
        pallet_capacity = int(input("Pallet Capacity (e.g., 2, 4): "))
        if pallet_capacity <= 0:
            print("[!] Pallet capacity must be greater than zero.")
            return
    except ValueError:
        print("[!] Invalid capacity. Must be a whole number.")
        return

    # Construct the unique composite barcode identifier for this bin
    barcode = f"{building}-{floor}-{room}-{aisle}-{rack}-{level}"

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        cursor.execute("""
            INSERT INTO warehouse_locations 
            (building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode))

        connection.commit()
        print(f"\n[SUCCESS] Location created with Barcode: {barcode}")

    except sqlite3.IntegrityError:
        # UNIQUE constraint on barcode prevents duplicate physical coordinates
        print(f"\n[!] Error: A location with barcode '{barcode}' already exists.")
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def view_location():
    """
    Look up a warehouse bin by barcode and display its specs and assigned products.

    Queries `warehouse_locations` for structural metadata (type, zone, pallet
    capacity) and joins `product_locations` with `products` to list every item
    currently mapped to the bin along with its max unit capacity and pick-slot role.
    """
    print("\n--- Location Lookup ---")
    barcode = input("Enter Location Barcode (e.g., MAIN-FL1-DRY-A-1-L1): ").strip().upper()

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Fetch the physical bin metadata
        cursor.execute("SELECT * FROM warehouse_locations WHERE barcode = ?", (barcode,))
        location = cursor.fetchone()

        if not location:
            print(f"[!] Location '{barcode}' not found.")
            return

        # Display bin header and structural attributes
        print(f"\n==========================================")
        print(f" LOCATION: {location['barcode']}")
        print(f"==========================================")
        print(f" Type     : {location['location_type']}")
        print(f" Zone     : {location['room']}")
        print(f" Capacity : {location['pallet_capacity']} Pallets")
        print(f"------------------------------------------")
        print(f" ASSIGNED PRODUCTS:")

        # Retrieve all catalog products currently mapped to this bin via the junction table
        cursor.execute("""
            SELECT p.product_name, p.sub_type, pl.max_unit_capacity, pl.is_primary_pick 
            FROM product_locations pl
            JOIN products p ON pl.product_id = p.product_id
            WHERE pl.location_id = ?
        """, (location['location_id'],))

        assigned_products = cursor.fetchall()

        if not assigned_products:
            print(" [Empty - No products assigned]")
        else:
            for prod in assigned_products:
                pick_flag = "(PRIMARY PICK)" if prod['is_primary_pick'] else "(OVERSTOCK)"
                print(
                    f" - {prod['product_name']} ({prod['sub_type']}) | Max Units: {prod['max_unit_capacity']} {pick_flag}")
        print(f"==========================================\n")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def update_location():
    """
    Modify mutable operational specs of an existing warehouse bin location.

    Allows updating a bin's `location_type`, `room` (zone), and `pallet_capacity`
    while preserving its physical coordinates and barcode. Pressing Enter at any
    prompt retains the existing value.
    """
    print("\n--- Update Location ---")
    barcode = input("Enter Location Barcode to update: ").strip().upper()

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Look up the current bin configuration
        cursor.execute(
            "SELECT location_id, location_type, room, pallet_capacity FROM warehouse_locations WHERE barcode = ?",
            (barcode,))
        location = cursor.fetchone()

        if not location:
            print(f"[!] Location '{barcode}' not found.")
            return

        # Prompt for updated values, defaulting to existing values on blank input
        print("\nEnter new values, or press Enter to keep the current value.")
        new_type = input(f"Location Type [{location['location_type']}]: ").strip().capitalize() or location[
            'location_type']
        if new_type not in ("Pick", "Storage"):
            print("[!] Invalid location type. Must be 'Pick' or 'Storage'.")
            return
        new_zone = input(f"Room/Zone [{location['room']}]: ").strip().upper() or location['room']

        new_cap_input = input(f"Pallet Capacity [{location['pallet_capacity']}]: ").strip()
        new_capacity = int(new_cap_input) if new_cap_input else location['pallet_capacity']
        if new_capacity <= 0:
            print("[!] Pallet capacity must be greater than zero.")
            return

        # Persist the updated bin specifications
        cursor.execute("""
            UPDATE warehouse_locations 
            SET location_type = ?, room = ?, pallet_capacity = ?
            WHERE location_id = ?
        """, (new_type, new_zone, new_capacity, location['location_id']))

        # Keep mapped product capacities in sync if the bin's pallet capacity changed
        if new_capacity != location['pallet_capacity']:
            cursor.execute("""
                UPDATE product_locations
                SET max_unit_capacity = ? * (
                    SELECT units_per_pallet
                    FROM products
                    WHERE products.product_id = product_locations.product_id
                )
                WHERE location_id = ?
            """, (new_capacity, location['location_id']))

        connection.commit()
        print(f"\n[SUCCESS] Location '{barcode}' has been updated.")

    except ValueError:
        print("[!] Invalid entry. Capacity must be a number.")
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def delete_location():
    """
    Permanently decommission and remove an empty warehouse bin location.

    Enforces a referential safety check against `product_locations` so bins
    with actively assigned products cannot be deleted until those items are
    reassigned or removed. Requires explicit user confirmation before deletion.
    """
    print("\n--- Decommission Location ---")
    barcode = input("Enter Location Barcode to permanently delete: ").strip().upper()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Verify the target bin exists
        cursor.execute("SELECT location_id FROM warehouse_locations WHERE barcode = ?", (barcode,))
        location = cursor.fetchone()

        if not location:
            print(f"[!] Location '{barcode}' not found.")
            return

        location_id = location[0]

        # Safety check: block deletion if any products are still mapped to this bin
        cursor.execute("SELECT COUNT(*) FROM product_locations WHERE location_id = ?", (location_id,))
        active_links = cursor.fetchone()[0]

        if active_links > 0:
            print(f"\n[!] DELETION BLOCKED: There are {active_links} product(s) actively assigned to this bin.")
            print("You must reassign or remove those products before decommissioning this rack.")
            return

        # Confirm permanent deletion with the user before removing the record
        confirm = input(f"Are you sure you want to permanently delete {barcode}? (y/n): ").strip().lower()
        if confirm == 'y':
            cursor.execute("DELETE FROM warehouse_locations WHERE location_id = ?", (location_id,))
            connection.commit()
            print(f"\n[SUCCESS] Location '{barcode}' successfully decommissioned.")
        else:
            print("Deletion cancelled.")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def assign_product_to_bin(prod_id=None):
    """
    Map a catalog product to a physical warehouse bin (Putaway workflow).

    Validates both the product and destination bin, dynamically calculates the
    bin's `max_unit_capacity` (`units_per_pallet * pallet_capacity`), prompts
    whether the slot serves as the product's primary pick location (demoting
    any prior primary pick slot for the same product to enforce a single
    primary pick bin per SKU), and records the mapping in `product_locations`.

    Args:
        prod_id (int | None): Optional Product Catalog ID to pre-select when
            invoked from another workflow (e.g., `catalog.add_product()`).
            If None, prompts the user interactively.
    """
    print("\n--- Bin Assignment (Putaway) ---")
    if prod_id is None:
        try:
            prod_id = int(input("Enter Product ID to assign: "))
        except ValueError:
            print("[!] Invalid entry. Product ID must be a number.")
            return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # 1. Verify the product exists and retrieve its pallet multiplier
        cursor.execute("SELECT product_name, sub_type, units_per_pallet FROM products WHERE product_id = ?", (prod_id,))
        product = cursor.fetchone()

        if not product:
            print(f"[!] Product ID #{prod_id} not found.")
            return

        if product['units_per_pallet'] == 0:
            print("[!] Warning: This product has 0 units per pallet. Max capacity will be calculated as 0.")

        print(
            f"Product: {product['product_name']} ({product['sub_type']}) | Pallet Multiplier: {product['units_per_pallet']}")

        # 2. Verify the destination bin exists and retrieve its pallet capacity
        barcode = input("Enter Destination Barcode (e.g. MAIN-FL1-DRY-A-1-L1): ").strip().upper()
        cursor.execute("SELECT location_id, location_type, pallet_capacity FROM warehouse_locations WHERE barcode = ?",
                       (barcode,))
        location = cursor.fetchone()

        if not location:
            print(f"[!] Location '{barcode}' not found.")
            return

        print(f"Location: {barcode} | Type: {location['location_type']} | Space: {location['pallet_capacity']} pallets")

        # 3. Dynamically calculate maximum unit capacity for this product-bin pairing
        max_units = product['units_per_pallet'] * location['pallet_capacity']
        print(f"Calculated Max Unit Capacity: {max_units}")

        # 4. Determine whether this bin acts as the primary pick face or overstock storage
        is_primary = input("Is this the primary pick location for this product? (y/n): ").strip().lower() == 'y'

        # Enforce a single primary pick slot per product by demoting any previous primary bin
        if is_primary:
            cursor.execute("""
                UPDATE product_locations
                SET is_primary_pick = 0
                WHERE product_id = ? AND is_primary_pick = 1
            """, (prod_id,))

        # 5. Persist the putaway mapping in the junction table
        cursor.execute("""
            INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
            VALUES (?, ?, ?, ?)
        """, (prod_id, location['location_id'], is_primary, max_units))

        connection.commit()
        print(f"\n[SUCCESS] '{product['product_name']}' successfully assigned to '{barcode}'.")

    except sqlite3.IntegrityError:
        # Composite primary key (product_id, location_id) prevents duplicate bin assignments
        if connection:
            connection.rollback()
        print(f"\n[!] Error: This product is already assigned to this specific bin.")
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def remove_product_from_bin():
    """
    Unassign a catalog product from a specific physical warehouse bin.

    Looks up the target bin by barcode and deletes the matching row from
    `product_locations`, allowing warehouse staff to clear bins before
    re-slotting products or decommissioning racks via `delete_location()`.
    """
    print("\n--- Remove Product from Bin ---")
    try:
        prod_id = int(input("Enter Product ID to remove: "))
    except ValueError:
        print("[!] Invalid entry. Product ID must be a number.")
        return

    barcode = input("Enter Location Barcode (e.g., MAIN-FL1-DRY-A-1-L1): ").strip().upper()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Resolve the location_id from the entered barcode
        cursor.execute("SELECT location_id FROM warehouse_locations WHERE barcode = ?", (barcode,))
        location = cursor.fetchone()

        if not location:
            print(f"[!] Location '{barcode}' not found.")
            return

        location_id = location[0]

        # Delete the specific product-bin assignment
        cursor.execute("""
            DELETE FROM product_locations
            WHERE product_id = ? AND location_id = ?
        """, (prod_id, location_id))

        if cursor.rowcount == 0:
            print(f"[!] Product ID #{prod_id} is not currently assigned to '{barcode}'.")
            return

        connection.commit()
        print(f"\n[SUCCESS] Product ID #{prod_id} has been removed from '{barcode}'.")

    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def list_locations():
    """
    Browse or search physical warehouse bins by occupancy, type, aisle, or zone.

    Supports four filter modes:
        - `01`: Occupied bins joined with their assigned product(s) and capacities.
        - `02`: Empty `Pick` slots available for primary slotting.
        - `03`: Empty `Storage` bins available for bulk overstock.
        - `04`: Search across all bins filtered by optional Aisle and/or Room/Zone.

    Displays up to 50 matching rows with a total count summary so large
    warehouse grids remain readable in the terminal.
    """
    print("\n--- Warehouse Bin Directory & Search ---")
    print("01: Occupied Bins (with Assigned Products)")
    print("02: Empty Pick Slots")
    print("03: Empty Storage Bins")
    print("04: Search by Aisle or Zone")

    choice = input("\nSelect Filter: ").strip()
    if choice not in ('01', '02', '03', '04'):
        print("Invalid selection.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        if choice == '01':
            cursor.execute("""
                SELECT wl.barcode, wl.location_type, wl.pallet_capacity,
                       p.product_name, p.sub_type, pl.max_unit_capacity, pl.is_primary_pick
                FROM product_locations pl
                JOIN warehouse_locations wl ON pl.location_id = wl.location_id
                JOIN products p ON pl.product_id = p.product_id
                ORDER BY wl.building, wl.floor, wl.room, wl.aisle, CAST(wl.rack AS INTEGER), wl.level
            """)
            rows = cursor.fetchall()
            if not rows:
                print("\n[!] No occupied bins found.")
                return

            print("\n" + "=" * 96)
            print(f"{'OCCUPIED WAREHOUSE BINS':^96}")
            print("=" * 96)
            print(f"{'Barcode':<22} | {'Type':<8} | {'Assigned Product':<36} | {'Role':<12} | {'Max Units'}")
            print("-" * 96)
            for row in rows[:50]:
                role = "PRIMARY PICK" if row['is_primary_pick'] else "OVERSTOCK"
                prod_label = f"{row['product_name']} ({row['sub_type']})"[:36]
                print(
                    f"{row['barcode']:<22} | {row['location_type']:<8} | {prod_label:<36} | "
                    f"{role:<12} | {row['max_unit_capacity']}"
                )
            print("=" * 96)
            print(f"Showing {min(len(rows), 50)} of {len(rows)} matching locations.\n")
            return

        # Modes 02, 03, and 04 display physical bin specs from warehouse_locations
        if choice == '02':
            title = "EMPTY PICK SLOTS"
            cursor.execute("""
                SELECT barcode, location_type, room, pallet_capacity
                FROM warehouse_locations
                WHERE location_type = 'Pick'
                  AND location_id NOT IN (SELECT location_id FROM product_locations)
                ORDER BY building, floor, room, aisle, CAST(rack AS INTEGER), level
            """)
        elif choice == '03':
            title = "EMPTY STORAGE BINS"
            cursor.execute("""
                SELECT barcode, location_type, room, pallet_capacity
                FROM warehouse_locations
                WHERE location_type = 'Storage'
                  AND location_id NOT IN (SELECT location_id FROM product_locations)
                ORDER BY building, floor, room, aisle, CAST(rack AS INTEGER), level
            """)
        else:
            aisle_filter = input("Enter Aisle (or press Enter for all): ").strip().upper()
            zone_filter = input("Enter Room/Zone (or press Enter for all): ").strip().upper()
            title = "WAREHOUSE BIN SEARCH RESULTS"
            sql = """
                SELECT barcode, location_type, room, pallet_capacity
                FROM warehouse_locations
                WHERE 1=1
            """
            params = []
            if aisle_filter:
                sql += " AND UPPER(aisle) = ?"
                params.append(aisle_filter)
            if zone_filter:
                sql += " AND UPPER(room) = ?"
                params.append(zone_filter)
            sql += " ORDER BY building, floor, room, aisle, CAST(rack AS INTEGER), level"
            cursor.execute(sql, tuple(params))

        rows = cursor.fetchall()
        if not rows:
            print("\n[!] No matching locations found.")
            return

        print("\n" + "=" * 68)
        print(f"{title:^68}")
        print("=" * 68)
        print(f"{'Barcode':<24} | {'Type':<10} | {'Zone':<10} | {'Pallet Capacity'}")
        print("-" * 68)
        for row in rows[:50]:
            print(f"{row['barcode']:<24} | {row['location_type']:<10} | {row['room']:<10} | {row['pallet_capacity']} Pallets")
        print("=" * 68)
        print(f"Showing {min(len(rows), 50)} of {len(rows)} matching locations.\n")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def facility_management_menu():
    """
    Display and handle the interactive Facility Management submenu.

    Loops until the user selects '99' to return to the Main Menu, exposing
    warehouse bin CRUD operations, directory/search, and putaway/removal tools.
    """
    while True:
        print("\n--- Facility Management ---")
        print("01: View Location / Bin Status")
        print("02: Create New Bin Location")
        print("03: Update Location Specs")
        print("04: Decommission Location")
        print("05: Assign Product to Bin (Putaway)")
        print("06: Remove Product from Bin")
        print("07: List / Search Locations")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ").strip()

        match choice:
            case '01':
                view_location()
            case '02':
                add_location()
            case '03':
                update_location()
            case '04':
                delete_location()
            case '05':
                assign_product_to_bin()
            case '06':
                remove_product_from_bin()
            case '07':
                list_locations()
            case '99':
                break
            case _:
                print("Invalid selection.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_locations(filter_mode='all', aisle=None, room=None, search=None):
    """Return physical warehouse bins filtered by occupancy, type, aisle, zone, or search term."""
    mode = (filter_mode or 'all').strip().lower()
    search_term = f"%{str(search).strip().lower()}%" if search and str(search).strip() else None
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        if mode == 'occupied':
            clauses = []
            params = []
            if aisle and aisle.strip():
                clauses.append("UPPER(wl.aisle) = ?")
                params.append(aisle.strip().upper())
            if room and room.strip():
                clauses.append("UPPER(wl.room) = ?")
                params.append(room.strip().upper())
            if search_term:
                clauses.append(
                    "(LOWER(wl.barcode) LIKE ? OR CAST(pl.product_id AS TEXT) LIKE ? "
                    "OR LOWER(p.product_name) LIKE ? OR LOWER(p.sub_type) LIKE ?)"
                )
                params.extend([search_term, search_term, search_term, search_term])
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            cursor.execute(f"""
                SELECT wl.location_id, wl.barcode, wl.building, wl.floor, wl.room,
                       wl.aisle, wl.rack, wl.level, wl.location_type, wl.pallet_capacity,
                       pl.product_id, p.product_name, p.sub_type,
                       pl.max_unit_capacity, pl.is_primary_pick
                FROM product_locations pl
                JOIN warehouse_locations wl ON pl.location_id = wl.location_id
                JOIN products p ON pl.product_id = p.product_id
                {where_sql}
                ORDER BY wl.building, wl.floor, wl.room, wl.aisle, CAST(wl.rack AS INTEGER), wl.level
            """, tuple(params))
            return [dict(r) for r in cursor.fetchall()]

        clauses = ["1=1"]
        params = []
        if mode == 'empty_pick':
            clauses.append("wl.location_type = 'Pick'")
            clauses.append("wl.location_id NOT IN (SELECT location_id FROM product_locations)")
        elif mode == 'empty_storage':
            clauses.append("wl.location_type = 'Storage'")
            clauses.append("wl.location_id NOT IN (SELECT location_id FROM product_locations)")
        if aisle and aisle.strip():
            clauses.append("UPPER(wl.aisle) = ?")
            params.append(aisle.strip().upper())
        if room and room.strip():
            clauses.append("UPPER(wl.room) = ?")
            params.append(room.strip().upper())
        if search_term:
            clauses.append(
                "(LOWER(wl.barcode) LIKE ? OR EXISTS ("
                "  SELECT 1 FROM product_locations pl2 "
                "  JOIN products p2 ON pl2.product_id = p2.product_id "
                "  WHERE pl2.location_id = wl.location_id "
                "    AND (CAST(p2.product_id AS TEXT) LIKE ? OR LOWER(p2.product_name) LIKE ? OR LOWER(p2.sub_type) LIKE ?)"
                "))"
            )
            params.extend([search_term, search_term, search_term, search_term])

        cursor.execute(f"""
            SELECT wl.location_id, wl.barcode, wl.building, wl.floor, wl.room,
                   wl.aisle, wl.rack, wl.level, wl.location_type, wl.pallet_capacity,
                   COUNT(pl.product_id) AS assigned_count,
                   GROUP_CONCAT(p.product_name || ' (#' || p.product_id || ')', ', ') AS assigned_summary
            FROM warehouse_locations wl
            LEFT JOIN product_locations pl ON wl.location_id = pl.location_id
            LEFT JOIN products p ON pl.product_id = p.product_id
            WHERE {' AND '.join(clauses)}
            GROUP BY wl.location_id
            ORDER BY wl.building, wl.floor, wl.room, wl.aisle, CAST(wl.rack AS INTEGER), wl.level
        """, tuple(params))
        return [dict(r) for r in cursor.fetchall()]
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def get_warehouse_capacity_summary(horizon='month', as_of_date=None):
    """
    Compute current warehouse bin/pallet utilization AND projected occupancy after incoming POs.

    Filters the incoming PO pipeline by `horizon`:
      - `'day'`: expected deliveries within the next 1 day
      - `'week'`: expected deliveries within the next 7 days
      - `'month'`: expected deliveries within the next 30 days (default)
      - `'all'`: all open incoming POs regardless of ETA

    Allows capacity to exceed 100% (`over_bin_capacity` / `over_pallet_capacity`)
    so warehouse and fulfillment managers spot overflow risk before trucks arrive.
    """
    import math
    from datetime import datetime, timedelta

    key = (horizon or 'month').strip().lower()
    horizon_days = {'day': 1, 'week': 7, 'month': 30, 'all': None}
    if key not in horizon_days:
        raise ValueError(f"Invalid horizon '{horizon}'. Choose day, week, month, or all.")

    ref = datetime.strptime(as_of_date, '%Y-%m-%d') if as_of_date else datetime.now()
    cutoff_date = (
        (ref + timedelta(days=horizon_days[key])).strftime('%Y-%m-%d')
        if horizon_days[key] is not None
        else None
    )

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_bins,
                COALESCE(SUM(pallet_capacity), 0) AS total_pallet_capacity,
                COALESCE(SUM(CASE WHEN location_id IN (SELECT location_id FROM product_locations) THEN 1 ELSE 0 END), 0) AS occupied_bins,
                COALESCE(SUM(CASE WHEN location_type = 'Pick' AND location_id NOT IN (SELECT location_id FROM product_locations) THEN 1 ELSE 0 END), 0) AS empty_pick_bins,
                COALESCE(SUM(CASE WHEN location_type = 'Storage' AND location_id NOT IN (SELECT location_id FROM product_locations) THEN 1 ELSE 0 END), 0) AS empty_storage_bins
            FROM warehouse_locations
        """)
        b = cursor.fetchone()
        total_bins = int(b['total_bins'] or 0)
        occupied_bins = int(b['occupied_bins'] or 0)
        empty_pick = int(b['empty_pick_bins'] or 0)
        empty_storage = int(b['empty_storage_bins'] or 0)
        empty_bins = max(0, total_bins - occupied_bins)
        total_pallet_cap = int(b['total_pallet_capacity'] or 0)

        avg_pallets_per_bin = (total_pallet_cap / total_bins) if total_bins > 0 else 2.0

        # Identify SKUs backed by open PO lines so we avoid double-counting scalar inventory_status.quantity_incoming
        cursor.execute("""
            SELECT DISTINCT pi.product_id
            FROM po_items pi
            JOIN purchase_orders po ON pi.po_number = po.po_number
            WHERE po.status IN ('OPEN', 'PARTIAL') AND pi.quantity_ordered > pi.quantity_received
        """)
        po_tracked_pids = {int(r[0]) for r in cursor.fetchall()}

        if cutoff_date:
            cursor.execute("""
                SELECT pi.product_id, SUM(pi.quantity_ordered - pi.quantity_received) AS rem_qty
                FROM po_items pi
                JOIN purchase_orders po ON pi.po_number = po.po_number
                WHERE po.status IN ('OPEN', 'PARTIAL')
                  AND pi.quantity_ordered > pi.quantity_received
                  AND po.expected_delivery_date <= ?
                GROUP BY pi.product_id
            """, (cutoff_date,))
            po_incoming_by_pid = {int(r['product_id']): int(r['rem_qty'] or 0) for r in cursor.fetchall()}
            cursor.execute(
                "SELECT COUNT(*) FROM purchase_orders WHERE status IN ('OPEN', 'PARTIAL') AND expected_delivery_date <= ?",
                (cutoff_date,),
            )
            active_po_count = int(cursor.fetchone()[0])
        else:
            cursor.execute("""
                SELECT pi.product_id, SUM(pi.quantity_ordered - pi.quantity_received) AS rem_qty
                FROM po_items pi
                JOIN purchase_orders po ON pi.po_number = po.po_number
                WHERE po.status IN ('OPEN', 'PARTIAL') AND pi.quantity_ordered > pi.quantity_received
                GROUP BY pi.product_id
            """)
            po_incoming_by_pid = {int(r['product_id']): int(r['rem_qty'] or 0) for r in cursor.fetchall()}
            cursor.execute("SELECT COUNT(*) FROM purchase_orders WHERE status IN ('OPEN', 'PARTIAL')")
            active_po_count = int(cursor.fetchone()[0])

        # Estimate current & horizon-scoped incoming pallets from stock / units_per_pallet
        cursor.execute("""
            SELECT p.product_id, p.units_per_pallet, i.quantity_on_hand,
                   i.quantity_incoming, i.expected_restock_date
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
        """)
        current_pallets = 0.0
        incoming_units = 0
        incoming_pallets = 0.0
        for row in cursor.fetchall():
            pid = int(row['product_id'])
            upp = int(row['units_per_pallet'] or 0)
            divisor = float(upp) if upp > 0 else 20.0
            on_hand = int(row['quantity_on_hand'] or 0)
            if on_hand > 0:
                current_pallets += on_hand / divisor

            if pid in po_tracked_pids:
                inc = po_incoming_by_pid.get(pid, 0)
            else:
                eta = row['expected_restock_date']
                raw_inc = int(row['quantity_incoming'] or 0)
                if cutoff_date is None or (eta and eta <= cutoff_date):
                    inc = raw_inc
                else:
                    inc = 0
            if inc > 0:
                incoming_units += inc
                incoming_pallets += inc / divisor

        cur_pallets_round = round(current_pallets, 1)
        inc_pallets_round = round(incoming_pallets, 1)
        proj_pallets = round(current_pallets + incoming_pallets, 1)

        additional_bins_needed = int(math.ceil(incoming_pallets / avg_pallets_per_bin)) if incoming_pallets > 0 else 0
        proj_occupied_bins = occupied_bins + additional_bins_needed

        bin_occ_pct = round((occupied_bins / total_bins) * 100.0, 1) if total_bins > 0 else 0.0
        proj_bin_pct = round((proj_occupied_bins / total_bins) * 100.0, 1) if total_bins > 0 else 0.0
        cur_pallet_pct = round((current_pallets / total_pallet_cap) * 100.0, 1) if total_pallet_cap > 0 else 0.0
        proj_pallet_pct = round((proj_pallets / total_pallet_cap) * 100.0, 1) if total_pallet_cap > 0 else 0.0

        return {
            'horizon': key,
            'cutoff_date': cutoff_date,
            'total_bins': total_bins,
            'occupied_bins': occupied_bins,
            'empty_bins': empty_bins,
            'empty_pick_bins': empty_pick,
            'empty_storage_bins': empty_storage,
            'bin_occupancy_pct': bin_occ_pct,
            'total_pallet_capacity': total_pallet_cap,
            'current_pallets_used': cur_pallets_round,
            'current_pallet_pct': cur_pallet_pct,
            'incoming_units': incoming_units,
            'incoming_pallets': inc_pallets_round,
            'additional_bins_needed': additional_bins_needed,
            'projected_occupied_bins': proj_occupied_bins,
            'projected_bin_occupancy_pct': proj_bin_pct,
            'over_bin_capacity': proj_occupied_bins > total_bins and total_bins > 0,
            'overflow_bins': max(0, proj_occupied_bins - total_bins),
            'projected_pallets': proj_pallets,
            'projected_pallet_pct': proj_pallet_pct,
            'over_pallet_capacity': proj_pallets > total_pallet_cap and total_pallet_cap > 0,
            'overflow_pallets': round(max(0.0, proj_pallets - total_pallet_cap), 1),
            'active_po_count': active_po_count,
        }
    except sqlite3.Error:
        return {
            'horizon': key, 'cutoff_date': cutoff_date,
            'total_bins': 0, 'occupied_bins': 0, 'empty_bins': 0,
            'empty_pick_bins': 0, 'empty_storage_bins': 0, 'bin_occupancy_pct': 0.0,
            'total_pallet_capacity': 0, 'current_pallets_used': 0.0, 'current_pallet_pct': 0.0,
            'incoming_units': 0, 'incoming_pallets': 0.0, 'additional_bins_needed': 0,
            'projected_occupied_bins': 0, 'projected_bin_occupancy_pct': 0.0,
            'over_bin_capacity': False, 'overflow_bins': 0,
            'projected_pallets': 0.0, 'projected_pallet_pct': 0.0,
            'over_pallet_capacity': False, 'overflow_pallets': 0.0, 'active_po_count': 0,
        }
    finally:
        if connection:
            connection.close()


def get_location_detail(barcode):
    """Return bin metadata and all assigned products for `barcode`, or None."""
    clean = (barcode or '').strip().upper()
    if not clean:
        return None
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM warehouse_locations WHERE barcode = ?", (clean,))
        loc = cursor.fetchone()
        if not loc:
            return None
        detail = dict(loc)
        cursor.execute("""
            SELECT p.product_id, p.product_name, p.sub_type, pl.max_unit_capacity, pl.is_primary_pick
            FROM product_locations pl
            JOIN products p ON pl.product_id = p.product_id
            WHERE pl.location_id = ?
            ORDER BY pl.is_primary_pick DESC, p.product_id ASC
        """, (detail['location_id'],))
        detail['assigned_products'] = [dict(r) for r in cursor.fetchall()]
        return detail
    except sqlite3.Error:
        return None
    finally:
        if connection:
            connection.close()


def create_location(building, floor, room, aisle, rack, level, location_type, pallet_capacity):
    """Create a new warehouse bin with synthesized RF barcode."""
    bldg = (building or '').strip().upper()
    flr = (floor or '').strip().upper()
    rm = (room or '').strip().upper()
    ais = (aisle or '').strip().upper()
    rck = (rack or '').strip()
    lvl = (level or '').strip().upper()
    if not all([bldg, flr, rm, ais, rck, lvl]):
        return {'ok': False, 'barcode': None, 'message': 'All location coordinate fields are required.'}

    loc_type = (location_type or '').strip().capitalize()
    if loc_type not in ('Pick', 'Storage'):
        return {'ok': False, 'barcode': None, 'message': "Location type must be 'Pick' or 'Storage'."}

    try:
        cap = int(pallet_capacity)
    except (TypeError, ValueError):
        return {'ok': False, 'barcode': None, 'message': 'Pallet capacity must be a whole number.'}
    if cap <= 0:
        return {'ok': False, 'barcode': None, 'message': 'Pallet capacity must be greater than zero.'}

    barcode = f"{bldg}-{flr}-{rm}-{ais}-{rck}-{lvl}"
    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("""
            INSERT INTO warehouse_locations
            (building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (bldg, flr, rm, ais, rck, lvl, loc_type, cap, barcode))
        connection.commit()
        return {'ok': True, 'location_id': int(cursor.lastrowid), 'barcode': barcode, 'message': f"Location '{barcode}' created."}
    except sqlite3.IntegrityError:
        return {'ok': False, 'barcode': barcode, 'message': f"Location '{barcode}' already exists."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'barcode': None, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def update_location_specs(barcode, location_type=None, room=None, pallet_capacity=None):
    """Update mutable bin specs and synchronize mapped product capacities when resized."""
    clean = (barcode or '').strip().upper()
    if not clean:
        return {'ok': False, 'message': 'Barcode is required.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT location_id, location_type, room, pallet_capacity FROM warehouse_locations WHERE barcode = ?",
            (clean,),
        )
        loc = cursor.fetchone()
        if not loc:
            return {'ok': False, 'message': f"Location '{clean}' not found."}

        new_type = loc['location_type'] if not location_type else str(location_type).strip().capitalize()
        if new_type not in ('Pick', 'Storage'):
            return {'ok': False, 'message': "Location type must be 'Pick' or 'Storage'."}
        new_room = loc['room'] if not room else str(room).strip().upper()

        if pallet_capacity is None:
            new_cap = int(loc['pallet_capacity'])
        else:
            try:
                new_cap = int(pallet_capacity)
            except (TypeError, ValueError):
                return {'ok': False, 'message': 'Pallet capacity must be a whole number.'}
            if new_cap <= 0:
                return {'ok': False, 'message': 'Pallet capacity must be greater than zero.'}

        cursor.execute(
            "UPDATE warehouse_locations SET location_type = ?, room = ?, pallet_capacity = ? WHERE location_id = ?",
            (new_type, new_room, new_cap, loc['location_id']),
        )
        if new_cap != loc['pallet_capacity']:
            cursor.execute("""
                UPDATE product_locations
                SET max_unit_capacity = ? * (
                    SELECT units_per_pallet FROM products
                    WHERE products.product_id = product_locations.product_id
                )
                WHERE location_id = ?
            """, (new_cap, loc['location_id']))
        connection.commit()
        return {'ok': True, 'barcode': clean, 'message': f"Location '{clean}' updated."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_location_by_barcode(barcode):
    """Delete an empty warehouse bin; blocks deletion if products are assigned."""
    clean = (barcode or '').strip().upper()
    if not clean:
        return {'ok': False, 'message': 'Barcode is required.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT location_id FROM warehouse_locations WHERE barcode = ?", (clean,))
        loc = cursor.fetchone()
        if not loc:
            return {'ok': False, 'message': f"Location '{clean}' not found."}
        loc_id = loc[0]
        cursor.execute("SELECT COUNT(*) FROM product_locations WHERE location_id = ?", (loc_id,))
        active_links = cursor.fetchone()[0]
        if active_links > 0:
            return {'ok': False, 'message': f"Cannot delete '{clean}': {active_links} product(s) actively assigned."}
        cursor.execute("DELETE FROM warehouse_locations WHERE location_id = ?", (loc_id,))
        connection.commit()
        return {'ok': True, 'message': f"Location '{clean}' decommissioned."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def assign_product_to_location(product_id, barcode, is_primary_pick=False):
    """Assign a product to a warehouse bin, enforcing a single primary pick bin per SKU."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID.'}
    clean = (barcode or '').strip().upper()
    if not clean:
        return {'ok': False, 'message': 'Barcode is required.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT product_name, units_per_pallet FROM products WHERE product_id = ?", (pid,))
        prod = cursor.fetchone()
        if not prod:
            return {'ok': False, 'message': f"Product #{pid} not found."}
        cursor.execute("SELECT location_id, pallet_capacity FROM warehouse_locations WHERE barcode = ?", (clean,))
        loc = cursor.fetchone()
        if not loc:
            return {'ok': False, 'message': f"Location '{clean}' not found."}

        max_units = int(prod['units_per_pallet'] or 0) * int(loc['pallet_capacity'] or 0)
        primary_flag = 1 if is_primary_pick else 0
        if primary_flag:
            cursor.execute(
                "UPDATE product_locations SET is_primary_pick = 0 WHERE product_id = ? AND is_primary_pick = 1",
                (pid,),
            )
        cursor.execute("""
            INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
            VALUES (?, ?, ?, ?)
        """, (pid, loc['location_id'], primary_flag, max_units))
        connection.commit()
        return {
            'ok': True, 'product_id': pid, 'barcode': clean, 'max_unit_capacity': max_units,
            'message': f"Assigned '{prod['product_name']}' to '{clean}'.",
        }
    except sqlite3.IntegrityError:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': 'Product is already assigned to this bin.'}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def unassign_product_from_location(product_id, barcode):
    """Remove a product assignment from a warehouse bin."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID.'}
    clean = (barcode or '').strip().upper()
    if not clean:
        return {'ok': False, 'message': 'Barcode is required.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT location_id FROM warehouse_locations WHERE barcode = ?", (clean,))
        loc = cursor.fetchone()
        if not loc:
            return {'ok': False, 'message': f"Location '{clean}' not found."}
        cursor.execute("DELETE FROM product_locations WHERE product_id = ? AND location_id = ?", (pid, loc[0]))
        if cursor.rowcount == 0:
            return {'ok': False, 'message': f"Product #{pid} is not assigned to '{clean}'."}
        connection.commit()
        return {'ok': True, 'message': f"Removed Product #{pid} from '{clean}'."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()

