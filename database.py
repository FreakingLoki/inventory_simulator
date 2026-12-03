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
DB_FILE = 'wms_normalized.db'


def initialize_local_database():
    """
    Ensure the local SQLite database and operational rulebook tables exist.

    On a first launch (when DB_FILE is missing), runs the migration ETL pipeline
    to create and populate the 3NF schema from legacy CSV files. Afterwards,
    refreshes the `requirements` and `rules` helper tables from their respective
    CSV rulebooks in `data/` so quoting logic always reflects the latest rules.
    """
    # Auto-install and populate the normalized database on first launch
    if not os.path.exists(DB_FILE):
        print("First launch detected. Building and populating the warehouse database...")
        migrate.migrate_data()
        print("Warehouse database built successfully!")

    connection = None
    try:
        connection = sqlite3.connect(DB_FILE)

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
            connection = sqlite3.connect(DB_FILE)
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
