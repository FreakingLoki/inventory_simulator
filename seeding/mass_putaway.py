"""
Bulk Product Putaway Utility.

Automatically assigns every unassigned catalog product to an available empty
'Pick' bin in `warehouse_locations`, recording each mapping as a primary pick
location in `product_locations` with its dynamically computed `max_unit_capacity`.
"""

import os
import sqlite3

# Resolve the normalized SQLite database path relative to the project root
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_FILE = os.path.join(PROJECT_ROOT, 'wms_normalized.db')


def mass_putaway():
    """
    Assign all unmapped products to open primary Pick slots in a single batch.

    Queries for products that have no entry in `product_locations` and matches
    them one-to-one against empty 'Pick' bins in `warehouse_locations`. Stops
    early if the warehouse runs out of empty pick slots, committing all
    completed assignments.
    """
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    try:
        # 1. Fetch all catalog products not yet mapped to any physical bin
        cursor.execute("""
            SELECT p.product_id, p.product_name, p.units_per_pallet 
            FROM products p 
            LEFT JOIN product_locations pl ON p.product_id = pl.product_id 
            WHERE pl.location_id IS NULL
        """)
        unassigned_products = cursor.fetchall()

        if not unassigned_products:
            print("All products are already assigned to a location.")
            return

        # 2. Fetch all unoccupied 'Pick' bins available for primary slotting
        cursor.execute("""
            SELECT location_id, barcode, pallet_capacity 
            FROM warehouse_locations 
            WHERE location_type = 'Pick' AND location_id NOT IN (SELECT location_id FROM product_locations)
        """)
        empty_pick_locations = cursor.fetchall()

        assignments = 0

        # 3. Pair each unassigned product with the next open pick slot
        for product in unassigned_products:
            if not empty_pick_locations:
                print(f"\n[!] Ran out of empty pick locations after assigning {assignments} products.")
                break

            location = empty_pick_locations.pop(0)
            # Compute bin unit capacity from the product's pallet multiplier and bin pallet space
            max_units = product['units_per_pallet'] * location['pallet_capacity']

            cursor.execute("""
                INSERT INTO product_locations (product_id, location_id, is_primary_pick, max_unit_capacity)
                VALUES (?, ?, ?, ?)
            """, (product['product_id'], location['location_id'], True, max_units))

            assignments += 1

        connection.commit()
        print(f"\n[SUCCESS] Successfully assigned {assignments} products to primary pick slots.")

    except sqlite3.Error as e:
        print(f"[!] Database Error: {e}")
    finally:
        connection.close()


if __name__ == "__main__":
    mass_putaway()
