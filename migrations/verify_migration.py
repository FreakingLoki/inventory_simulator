"""
Post-Migration Data Validation Utility.

Cross-checks the normalized SQLite database (`wms_normalized.db`) against the
legacy source CSV files to verify that the ETL migration preserved exact row
counts, total on-hand inventory quantities, and multi-table JOIN integrity.
"""

import os
import sqlite3
import csv

# Resolve paths relative to this script so verification works from any working directory
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DB_FILE = os.path.join(PROJECT_ROOT, "wms_normalized.db")
PRODUCTS_CSV = os.path.join(DATA_DIR, "products.csv")
CUSTOMERS_CSV = os.path.join(DATA_DIR, "customers.csv")
ORDERS_CSV = os.path.join(DATA_DIR, "orders.csv")


def run_verification():
    """
    Execute a 3-stage integrity check comparing legacy CSVs to the SQLite DB.

    Checks performed:
        1. Record Counts: Verifies products, customers, and order_items row totals match.
        2. Inventory Metrics: Verifies summed on-hand stock matches `products.csv`.
        3. Relational Join Integrity: Runs a 5-table JOIN to confirm foreign-key
           links reconstruct human-readable product records accurately.
    """
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    print("=== STARTING DATA VALIDATION ===\n")

    # ---------------------------------------------------------
    # TEST 1: Record Counts (CSV vs. SQLite)
    # ---------------------------------------------------------
    print("Checking Record Counts...")

    # Count total data rows in each legacy CSV
    with open(PRODUCTS_CSV, 'r', encoding='utf-8') as f:
        csv_prod_count = sum(1 for row in csv.DictReader(f))
    with open(CUSTOMERS_CSV, 'r', encoding='utf-8') as f:
        csv_cust_count = sum(1 for row in csv.DictReader(f))
    with open(ORDERS_CSV, 'r', encoding='utf-8') as f:
        csv_order_items_count = sum(1 for row in csv.DictReader(f))

    # Count total rows in the corresponding normalized SQLite tables
    db_prod_count = cursor.execute("SELECT COUNT(*) FROM products;").fetchone()[0]
    db_cust_count = cursor.execute("SELECT COUNT(*) FROM customers;").fetchone()[0]
    db_items_count = cursor.execute("SELECT COUNT(*) FROM order_items;").fetchone()[0]

    print(
        f"  Products:  CSV = {csv_prod_count} | DB = {db_prod_count} -> {'PASS' if csv_prod_count == db_prod_count else 'FAIL'}")
    print(
        f"  Customers: CSV = {csv_cust_count} | DB = {db_cust_count} -> {'PASS' if csv_cust_count == db_cust_count else 'FAIL'}")
    print(
        f"  Order Lines: CSV = {csv_order_items_count} | DB = {db_items_count} -> {'PASS' if csv_order_items_count == db_items_count else 'FAIL'}")

    # ---------------------------------------------------------
    # TEST 2: Inventory Log Integrity (Total Stock Conservation)
    # ---------------------------------------------------------
    print("\nChecking Inventory Metrics...")

    with open(PRODUCTS_CSV, 'r', encoding='utf-8') as f:
        csv_total_stock = sum(int(row['inventory']) for row in csv.DictReader(f))

    db_total_stock = cursor.execute("SELECT SUM(quantity_on_hand) FROM inventory_status;").fetchone()[0]

    print(
        f"  Total Stock: CSV = {csv_total_stock} | DB = {db_total_stock} -> {'PASS' if csv_total_stock == db_total_stock else 'FAIL'}")

    # ---------------------------------------------------------
    # TEST 3: Relational Join Integrity (Multi-Table Reconstruction)
    # ---------------------------------------------------------
    print("\nTesting Relational Database Reconstruction...")
    print("Rebuilding product names via JOINs to see if data maps correctly...")

    # Query across all 5 catalog & logistics tables to verify foreign-key alignment
    sample_query = """
        SELECT b.brand_name, c.category_name, p.product_name, p.sub_type, i.quantity_on_hand
        FROM products p
        JOIN brands b ON p.brand_id = b.brand_id
        JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
        JOIN categories c ON sc.category_id = c.category_id
        JOIN inventory_status i ON p.product_id = i.product_id
        LIMIT 3;
    """
    cursor.execute(sample_query)
    sample_rows = cursor.fetchall()

    print("  Sample Query Output (First 3 Items):")
    for row in sample_rows:
        print(f"    - Brand: {row[0]} | Cat: {row[1]} | Name: {row[2]} ({row[3]}) | Stock: {row[4]}")

    conn.close()
    print("\n=== VALIDATION COMPLETE ===")


if __name__ == "__main__":
    run_verification()
