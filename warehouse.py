"""
Warehouse Facility Mapping & Putaway Management Module.

Provides CRUD operations for physical warehouse bin locations (`warehouse_locations`)
and handles the "Putaway" workflow (`product_locations`) that links catalog items
to primary pick-slots and overstock storage bins with calculated unit capacities.
"""

import sqlite3

# Path to the primary normalized SQLite database file
DB_FILE = 'wms_normalized.db'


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
        connection = sqlite3.connect(DB_FILE)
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
        connection = sqlite3.connect(DB_FILE)
        connection.row_factory = sqlite3.Row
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
        connection = sqlite3.connect(DB_FILE)
        connection.row_factory = sqlite3.Row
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
        connection = sqlite3.connect(DB_FILE)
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
            invoked from another workflow (e.g., `inventory.add_product()`).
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
        connection = sqlite3.connect(DB_FILE)
        connection.row_factory = sqlite3.Row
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
        connection = sqlite3.connect(DB_FILE)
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


def facility_management_menu():
    """
    Display and handle the interactive Facility Management submenu.

    Loops until the user selects '99' to return to the Main Menu, exposing
    warehouse bin CRUD operations and product putaway/removal tools.
    """
    while True:
        print("\n--- Facility Management ---")
        print("01: View Location / Bin Status")
        print("02: Create New Bin Location")
        print("03: Update Location Specs")
        print("04: Decommission Location")
        print("05: Assign Product to Bin (Putaway)")
        print("06: Remove Product from Bin")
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
            case '99':
                break
            case _:
                print("Invalid selection.")
