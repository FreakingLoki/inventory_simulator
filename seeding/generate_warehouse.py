"""
Mock Warehouse Layout Generator Utility.

Bulk-populates the `warehouse_locations` table with a realistic grid of
physical bins across Building 'MAIN', Floor 'FL1', Room 'DRY' (Aisles A–Z,
Racks 1–30, Levels 1–3). Level 1 bins are designated as 2-pallet Pick faces,
while Levels 2–3 serve as 4-pallet bulk Storage racks.
"""

import os
import sqlite3
import string

# Resolve the normalized SQLite database path relative to the project root
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_FILE = os.path.join(PROJECT_ROOT, 'wms_normalized.db')


def generate_warehouse():
    """
    Generate and insert a full grid of physical bin locations into SQLite.

    Uses `INSERT OR IGNORE` so the script is idempotent and can be re-run
    safely without duplicating existing location barcodes.
    """
    connection = sqlite3.connect(DB_FILE)
    cursor = connection.cursor()

    # Define the facility grid dimensions (26 aisles x 30 racks x 3 levels = 2,340 bins)
    building = "MAIN"
    floor = "FL1"
    room = "DRY"
    aisles = list(string.ascii_uppercase)  # Aisles A through Z
    racks = range(1, 31)                   # Racks 1 through 30
    levels = range(1, 4)                   # Levels 1 through 3

    locations_added = 0

    try:
        for aisle in aisles:
            for rack in racks:
                for level in levels:
                    # Level 1 is always the active picking face; upper levels are bulk storage
                    if level == 1:
                        location_type = "Pick"
                        pallet_capacity = 2
                    else:
                        location_type = "Storage"
                        pallet_capacity = 4

                    # Generate a clean, unique RF-scannable barcode
                    barcode = f"{building}-{floor}-{room}-{aisle}-{rack}-L{level}"

                    cursor.execute("""
                        INSERT OR IGNORE INTO warehouse_locations 
                        (building, floor, room, aisle, rack, level, location_type, pallet_capacity, barcode)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (building, floor, room, aisle, str(rack), f"L{level}", location_type, pallet_capacity,
                          barcode))

                    # Count only newly inserted rows (ignored duplicates report rowcount == 0)
                    if cursor.rowcount > 0:
                        locations_added += 1

        connection.commit()
        print(f"[SUCCESS] Generated {locations_added} mock warehouse locations in '{building}'.")

    except sqlite3.Error as e:
        print(f"[!] Database Error: {e}")
    finally:
        connection.close()


if __name__ == "__main__":
    generate_warehouse()
