"""
ETL Migration Script: Legacy Flat CSVs to 3NF SQLite Database.

Reads legacy flat CSV files (`products.csv`, `customers.csv`, `orders.csv`),
initializes the normalized SQLite schema from `schema.sql`, extracts unique
lookup hierarchies (`brands`, `categories`, `sub_categories`), and populates
the relational catalog, inventory, customer, and order tables.
"""

import os
import sqlite3
import csv
from datetime import datetime

# Resolve paths relative to this script so migration works from any working directory
MIGRATIONS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(MIGRATIONS_DIR)
DATA_DIR = os.path.join(PROJECT_ROOT, "data")

DB_FILE = os.path.join(PROJECT_ROOT, "wms_normalized.db")
SCHEMA_FILE = os.path.join(MIGRATIONS_DIR, "schema.sql")
PRODUCTS_CSV = os.path.join(DATA_DIR, "products.csv")
CUSTOMERS_CSV = os.path.join(DATA_DIR, "customers.csv")
ORDERS_CSV = os.path.join(DATA_DIR, "orders.csv")


# Default pallet unit multipliers when migrating legacy CSVs that omit units_per_pallet
DEFAULT_UNITS_PER_PALLET = {
    ("Siding", "Hero"): 12,
    ("Roofing", "Hero"): 36,
    ("Roofing", "Ridge Cap"): 40,
    ("Sheetrock", "Hero"): 30,
    ("Sheetrock", "Mud"): 36,
    ("Insulation", "Hero"): 24,
}
CATEGORY_DEFAULT_PALLET_UNITS = {
    "Siding": 50,
    "Roofing": 20,
    "Sheetrock": 60,
    "Insulation": 40,
}


def _default_units_per_pallet(category, sub_category):
    """Return a fallback units-per-pallet value for legacy CSV rows without one."""
    return DEFAULT_UNITS_PER_PALLET.get(
        (category, sub_category),
        CATEGORY_DEFAULT_PALLET_UNITS.get(category, 25),
    )


def format_date(date_str):
    """
    Convert a legacy MM/DD/YYYY date string into SQLite-friendly ISO-8601 (YYYY-MM-DD).

    Strips any trailing timestamp portion and treats blank or sentinel placeholder
    values ('0/00/0000', '00/00/0000') as SQL NULL (`None`).

    Args:
        date_str (str | None): Raw date string from legacy CSV data.

    Returns:
        str | None: Normalized 'YYYY-MM-DD' string, or None if invalid/empty.
    """
    if not date_str or date_str in ["0/00/0000", "00/00/0000"]:
        return None
    try:
        # Some legacy dates include trailing timestamps; isolate just the date token
        clean_date = date_str.split()[0]
        dt = datetime.strptime(clean_date, "%m/%d/%Y")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        return None


def migrate_data():
    """
    Execute the full Extract-Transform-Load (ETL) migration into `wms_normalized.db`.

    Steps performed:
        1. Execute `schema.sql` to create all 3NF relational tables.
        2A. Deduplicate and seed `brands`, `categories`, and `sub_categories`.
        2B. Split `products.csv` into static `products` profiles and fluid
            `inventory_status` records while caching baseline prices.
        2C. Load `customers`, deduplicate invoice headers into `orders`, and
            populate individual line items in `order_items` with locked prices.
    """
    # 1. Connect to SQLite and apply the 3NF schema blueprint
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    print("--- Step 1: Initializing Schema ---")
    with open(SCHEMA_FILE, "r", encoding="utf-8") as schema_file:
        schema_script = schema_file.read()
        cursor.executescript(schema_script)
    print("Database tables created successfully from schema.sql.")

    # Enable foreign key enforcement explicitly for this migration session
    cursor.execute("PRAGMA foreign_keys = ON;")

    print("--- Step 2A: Seeding Lookup Tables (Brands & Categories) ---")

    # Use sets to deduplicate lookup entities from the flat products CSV
    unique_brands = set()
    unique_categories = set()
    unique_sub_categories = set()  # Tuple pairs: (category_name, sub_category_name)

    with open(PRODUCTS_CSV, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            unique_brands.add(row['brand'].strip())
            unique_categories.add(row['category'].strip())
            unique_sub_categories.add((row['category'].strip(), row['sub_category'].strip()))

    # Insert unique Brands into the brands lookup table
    for brand in unique_brands:
        cursor.execute("INSERT OR IGNORE INTO brands (brand_name) VALUES (?);", (brand,))

    # Insert unique Categories into the categories lookup table
    for cat in unique_categories:
        cursor.execute("INSERT OR IGNORE INTO categories (category_name) VALUES (?);", (cat,))

    conn.commit()  # Commit parent tables so generated category_ids can be queried next

    # Insert unique Sub-Categories linked to their parent category_id
    for cat_name, sub_cat_name in unique_sub_categories:
        cursor.execute("SELECT category_id FROM categories WHERE category_name = ?;", (cat_name,))
        cat_id = cursor.fetchone()[0]
        cursor.execute(
            "INSERT OR IGNORE INTO sub_categories (category_id, sub_category_name) VALUES (?, ?);",
            (cat_id, sub_cat_name)
        )

    conn.commit()
    print("Successfully seeded all lookup configurations.")

    print("\n--- Step 2B: Migrating Products & Inventory Status ---")

    # Cache catalog unit prices and landed costs by product_id to backfill historical order_items
    product_price_map = {}
    product_cost_map = {}

    with open(PRODUCTS_CSV, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            p_id = int(row['id'])
            b_name = row['brand'].strip()
            cat_name = row['category'].strip()
            sub_cat_name = row['sub_category'].strip()
            price = float(row['price'])
            base_cost = float(row['base_cost']) if row.get('base_cost') else round(price * 0.60, 2)
            avg_freight_cost = float(row['avg_freight_cost']) if row.get('avg_freight_cost') else round(price * 0.06, 2)
            units_per_pallet = (
                int(row['units_per_pallet'])
                if row.get('units_per_pallet')
                else _default_units_per_pallet(cat_name, sub_cat_name)
            )

            # Save baseline catalog price and landed cost for Step 2C order resolution
            product_price_map[p_id] = price
            product_cost_map[p_id] = round(base_cost + avg_freight_cost, 2)

            # Resolve foreign key integer IDs from lookup tables (scoping sub_category by parent category)
            cursor.execute("SELECT brand_id FROM brands WHERE brand_name = ?;", (b_name,))
            brand_id = cursor.fetchone()[0]

            cursor.execute("SELECT category_id FROM categories WHERE category_name = ?;", (cat_name,))
            cat_id = cursor.fetchone()[0]

            cursor.execute(
                "SELECT sub_category_id FROM sub_categories WHERE sub_category_name = ? AND category_id = ?;",
                (sub_cat_name, cat_id)
            )
            sub_cat_id = cursor.fetchone()[0]

            # Populate the static 3NF 'products' catalog table with pricing, costs, and pallet multiplier
            cursor.execute(
                """INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet) 
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);""",
                (p_id, brand_id, sub_cat_id, row['name'].strip(), row['sub_type'].strip(), row['unit'].strip(),
                 price, base_cost, avg_freight_cost, units_per_pallet)
            )

            # Populate the detached 'inventory_status' logistics layer
            clean_restock_date = format_date(row['restock_date'])
            cursor.execute(
                """INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date) 
                   VALUES (?, ?, ?, ?);""",
                (p_id, int(row['inventory']), int(row['incoming']), clean_restock_date)
            )

    conn.commit()
    print("Successfully migrated products catalog and operational inventory layers.")

    print("\n--- Step 2C: Migrating Customers, Orders, and Order Items ---")

    # 1. Populate the Customers table directly from customers.csv
    with open(CUSTOMERS_CSV, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            cursor.execute(
                """INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date) 
                   VALUES (?, ?, ?, ?, ?);""",
                (int(row['account_number']), row['customer_name'].strip(),
                 float(row['credit_limit']), float(row['unpaid_balance']), format_date(row['last_payment_date']))
            )

    # 2. Split denormalized orders.csv rows into Invoice Headers (`orders`) and Line Items (`order_items`)
    unique_invoices = set()

    with open(ORDERS_CSV, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        orders_rows = list(reader)  # Materialize rows so we can make two clean passes

        # Pass 1: Insert deduplicated Invoice Headers first to satisfy foreign keys
        # Legacy CSV orders represent completed historical sales, so mark them as SHIPPED
        for row in orders_rows:
            inv_num = int(row['invoice_number'])
            if inv_num not in unique_invoices:
                unique_invoices.add(inv_num)
                order_dt = format_date(row['date'])
                cursor.execute(
                    """INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date)
                       VALUES (?, ?, ?, 'SHIPPED', ?);""",
                    (inv_num, int(row['account_number']), order_dt, order_dt)
                )

        # Pass 2: Insert individual Order Line Items with locked-in historical unit prices & landed costs
        for row in orders_rows:
            inv_num = int(row['invoice_number'])
            p_id = int(row['product_id'])
            qty = float(row['quantity'])

            # Look up baseline catalog price and landed cost captured during Step 2B
            historical_price = product_price_map.get(p_id, 0.0)
            historical_cost = product_cost_map.get(p_id, 0.0)

            cursor.execute(
                """INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale) 
                   VALUES (?, ?, ?, ?, ?);""",
                (inv_num, p_id, qty, historical_price, historical_cost)
            )

    conn.commit()
    print("Successfully parsed operational invoices, ledger balances, and line items!")

    # Close out the connection cleanly
    conn.close()
    print("\nMigration Completed Successfully! Your database is fully 3NF normalized.")


if __name__ == "__main__":
    migrate_data()
