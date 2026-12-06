"""
Database Initialization & Environment Integrity Module.

Manages first-launch bootstrapping of the local 3NF SQLite database,
loads CSV-based quoting rulebooks into SQLite tables for fast querying,
and validates runtime environment and schema integrity before startup.
"""

import os
import sys
import sqlite3
import pandas as pd
from migrations import migrate

# Resolve project paths relative to this module so lookups work from any working directory
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')

# Path to the primary normalized SQLite database file
DB_FILE = os.path.join(PROJECT_ROOT, 'wms_normalized.db')


def get_connection(row_factory=False):
    """
    Open a SQLite connection to `DB_FILE` with foreign-key enforcement enabled.

    Centralizes connection creation across all application modules so every
    query resolves the anchored database path and enforces `PRAGMA foreign_keys = ON`.
    Calls `sqlite3.connect(DB_FILE)` directly so pytest's `mock_db` fixture
    transparently redirects connections to the in-memory test database.

    Args:
        row_factory (bool): When True, attaches `sqlite3.Row` so rows support
                            dict-style column name access.

    Returns:
        sqlite3.Connection: Configured SQLite connection.
    """
    connection = sqlite3.connect(DB_FILE)
    connection.execute("PRAGMA foreign_keys = ON;")
    if row_factory:
        connection.row_factory = sqlite3.Row
    return connection


def ensure_schema_updates(connection):
    """
    Apply idempotent incremental column upgrades to an existing SQLite database.

    Ensures pre-existing local databases created before the Order Allocation vs.
    Fulfillment update receive `inventory_status.quantity_allocated`,
    `orders.order_status`, and `orders.shipped_date` without losing live data.
    Historical orders that existed prior to this upgrade are backfilled as
    `'SHIPPED'` with `shipped_date = order_date`.

    Args:
        connection (sqlite3.Connection): Open connection to the target database.
    """
    cursor = connection.cursor()

    # 1. Ensure inventory_status tracks soft-allocated stock
    cursor.execute("PRAGMA table_info(inventory_status);")
    inv_cols = {row[1] for row in cursor.fetchall()}
    if 'quantity_allocated' not in inv_cols:
        cursor.execute("ALTER TABLE inventory_status ADD COLUMN quantity_allocated INTEGER NOT NULL DEFAULT 0;")

    # 2. Ensure orders tracks fulfillment lifecycle status and actual shipped date
    cursor.execute("PRAGMA table_info(orders);")
    order_cols = {row[1] for row in cursor.fetchall()}
    if 'order_status' not in order_cols:
        # Backfill legacy orders as SHIPPED so they do not appear as unshipped allocations
        cursor.execute("ALTER TABLE orders ADD COLUMN order_status TEXT NOT NULL DEFAULT 'SHIPPED';")
    if 'shipped_date' not in order_cols:
        cursor.execute("ALTER TABLE orders ADD COLUMN shipped_date TEXT;")
        cursor.execute("UPDATE orders SET shipped_date = order_date WHERE order_status = 'SHIPPED' AND shipped_date IS NULL;")

    # 3. Ensure products includes units_per_pallet for warehouse capacity calculations
    cursor.execute("PRAGMA table_info(products);")
    prod_cols = {row[1] for row in cursor.fetchall()}
    if 'units_per_pallet' not in prod_cols:
        cursor.execute("ALTER TABLE products ADD COLUMN units_per_pallet INTEGER DEFAULT 0;")

    connection.commit()


def initialize_local_database():
    """
    Ensure the local SQLite database and operational rulebook tables exist.

    On a first launch (when DB_FILE is missing), runs the migration ETL pipeline
    to create and populate the 3NF schema from legacy CSV files. Afterwards,
    applies any idempotent schema upgrades and refreshes the `requirements` and
    `rules` helper tables from their respective CSV rulebooks in `data/`.
    """
    # Auto-install and populate the normalized database on first launch
    if not os.path.exists(DB_FILE):
        print("First launch detected. Building and populating the warehouse database...")
        migrate.migrate_data()
        print("Warehouse database built successfully!")

    connection = None
    try:
        connection = get_connection()

        # Apply any missing incremental columns to existing local databases
        ensure_schema_updates(connection)

        # Load CSV rulebooks from data/ into SQLite tables via pandas for SQL-based quote lookups
        requirements_csv = os.path.join(DATA_DIR, 'requirements.csv')
        if os.path.exists(requirements_csv):
            requirements_df = pd.read_csv(requirements_csv)
            requirements_df.to_sql('requirements', connection, if_exists='replace', index=False)

        category_rules_csv = os.path.join(DATA_DIR, 'category_rules.csv')
        if os.path.exists(category_rules_csv):
            rules_df = pd.read_csv(category_rules_csv)
            rules_df.to_sql('rules', connection, if_exists='replace', index=False)
    except Exception as e:
        print(f"Rules initialization error:\n{e}")
    finally:
        if connection:
            connection.close()


def check_setup():
    """
    Verify Python runtime environment and SQLite database table integrity.

    Reports whether the app is running inside a virtual environment, confirms
    that the database file exists, and verifies that all core normalized tables
    are present in `sqlite_master`.

    Returns:
        bool: True if the database exists and contains every expected table;
              False otherwise (preventing the application from launching into a
              broken state).
    """
    print("--- Environment Check ---")

    # Detect whether an isolated virtual environment is active
    if sys.prefix != sys.base_prefix:
        print("Virtual Environment: Active")
    else:
        print("Running in Global Python")

    # Verify the database file exists and inspect its table schema
    if os.path.exists(DB_FILE):
        print(f"{DB_FILE}: Found\nVerifying integrity of database...")
        connection = None
        try:
            connection = get_connection()
            cursor = connection.cursor()

            # Retrieve all existing table names from SQLite's internal schema catalog
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = [row[0] for row in cursor.fetchall()]

            # Core 3NF tables required for all WMS modules to operate cleanly
            expected_tables = [
                'brands', 'categories', 'sub_categories', 'products', 'inventory_status',
                'customers', 'orders', 'order_items', 'payments', 'warehouse_locations',
                'product_locations'
            ]

            if all(table in tables for table in expected_tables):
                print("Database: All core normalized tables found\nDatabase Integrity: Good")
                return True
            else:
                # Report any missing tables to aid troubleshooting
                missing = [table for table in expected_tables if table not in tables]
                print(f"Database: Missing tables\n{missing}")
                return False
        except sqlite3.Error as e:
            print(f"Database verification error:\n{e}")
            return False
        finally:
            if connection:
                connection.close()
    else:
        print(f"{DB_FILE}: Not found. Please run migrate.py first.")
        return False
