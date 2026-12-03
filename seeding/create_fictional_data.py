"""
Unified Fictional Data & Warehouse Simulation Runner.

Provides an interactive CLI to generate a complete simulated dataset for
Portfolio: WMS Simulator—either end-to-end in a single guided pipeline or
step-by-step using the individual generators in `seeding/` and `migrations/`.

Usage:
    python seeding/create_fictional_data.py
"""

import os
import sys

# Ensure the project root is importable regardless of the caller's working directory
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import database
from migrations import migrate
from seeding import generate_warehouse, mass_putaway, randomize_inventory, seed_inventory

DB_FILE = os.path.join(PROJECT_ROOT, "wms_normalized.db")


def _confirm_and_reset_database():
    """
    Confirm with the user before deleting an existing `wms_normalized.db` file.

    Returns:
        bool: True if it is safe to proceed with a fresh migration (either no DB
              existed or the user confirmed overwriting it); False if cancelled.
    """
    if os.path.exists(DB_FILE):
        print(f"\n[!] WARNING: Existing database found at '{DB_FILE}'.")
        confirm = input("Rebuilding will permanently erase and recreate it. Continue? (y/n): ").strip().lower()
        if confirm != 'y':
            print("Database rebuild cancelled.")
            return False
        os.remove(DB_FILE)
        print("Existing database removed.")
    return True


def rebuild_database():
    """
    Rebuild `wms_normalized.db` from the CSV datasets in `data/`.

    Prompts before overwriting an existing database, executes the 3NF ETL
    migration (`migrations.migrate.migrate_data()`), and refreshes the
    operational rulebook tables via `database.initialize_local_database()`.

    Returns:
        bool: True if the rebuild completed; False if cancelled by the user.
    """
    if not _confirm_and_reset_database():
        return False

    migrate.migrate_data()
    # Populate the SQLite `requirements` and `rules` helper tables from data/ CSVs
    database.initialize_local_database()
    return True


def run_full_pipeline():
    """
    Execute the complete end-to-end fictional dataset generation pipeline.

    Steps performed:
        1. Confirm database overwrite if `wms_normalized.db` already exists.
        2. Generate `data/products.csv` and `data/requirements.csv`.
        3. Randomize on-hand stock, incoming shipments, and restock ETAs.
        4. Migrate all CSV datasets into a fresh 3NF `wms_normalized.db`.
        5. Generate the mock warehouse bin grid (`warehouse_locations`).
        6. Slot all catalog products into primary Pick bins (`product_locations`).
    """
    print("\n=== Full Fictional Data Pipeline ===")
    if not _confirm_and_reset_database():
        return

    print("\n[1/5] Generating product catalog and quote requirements CSVs...")
    seed_inventory.seed_catalog()

    print("\n[2/5] Randomizing inventory levels and incoming delivery schedules...")
    randomize_inventory.randomize_inventory()

    print("\n[3/5] Building and migrating 3NF SQLite database...")
    migrate.migrate_data()
    database.initialize_local_database()

    print("\n[4/5] Generating physical warehouse bin grid...")
    generate_warehouse.generate_warehouse()

    print("\n[5/5] Running mass putaway to slot products into Pick bins...")
    mass_putaway.mass_putaway()

    print("\n[SUCCESS] Full fictional warehouse environment is ready! Launch with: python main.py")


def fictional_data_menu():
    """
    Display and handle the interactive Fictional Data Generator menu.

    Allows running the complete simulation rebuild or triggering individual
    seeding, randomization, migration, and warehouse-slotting steps on demand.
    """
    while True:
        print("\n --- Fictional Data Generator ---")
        print("01: Full Fictional Data Rebuild (CSVs -> DB -> Warehouse -> Putaway)")
        print("02: Seed Catalog & Requirements CSVs (data/products.csv)")
        print("03: Randomize Inventory Levels (data/products.csv)")
        print("04: Rebuild SQLite Database from CSVs (wms_normalized.db)")
        print("05: Generate Warehouse Bin Layout (warehouse_locations)")
        print("06: Run Mass Putaway (Assign Products to Pick Bins)")
        print("99: Exit")

        choice = input("\nEnter Selection: ").strip()

        match choice:
            case '01':
                run_full_pipeline()
            case '02':
                seed_inventory.seed_catalog()
            case '03':
                randomize_inventory.randomize_inventory()
            case '04':
                rebuild_database()
            case '05':
                generate_warehouse.generate_warehouse()
            case '06':
                mass_putaway.mass_putaway()
            case '99':
                print("Exiting Fictional Data Generator...")
                break
            case _:
                print("Invalid selection.")


if __name__ == "__main__":
    fictional_data_menu()
