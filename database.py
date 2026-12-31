"""
Database Initialization & Environment Integrity Module.

Manages first-launch bootstrapping of the local 3NF SQLite database,
loads CSV-based quoting rulebooks into SQLite tables for fast querying,
and validates runtime environment and schema integrity before startup.
"""

import csv
import os
import sys
import sqlite3
from migrations import migrate

# Resolve project paths relative to this module so lookups work from any working directory
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')

# Path to the primary normalized SQLite database file
DB_FILE = os.path.join(PROJECT_ROOT, 'wms_normalized.db')

# Minimum supported Python runtime and required operational CSV rulebooks
MIN_PYTHON_VERSION = (3, 10)
REQUIRED_RULEBOOK_FILES = ('requirements.csv', 'category_rules.csv')

# Expected 3NF schema + dynamic rulebook tables and their required columns
REQUIRED_TABLES_AND_COLUMNS = {
    'brands': ('brand_id', 'brand_name'),
    'categories': ('category_id', 'category_name'),
    'sub_categories': ('sub_category_id', 'category_id', 'sub_category_name'),
    'products': (
        'product_id', 'brand_id', 'sub_category_id', 'product_name',
        'sub_type', 'unit', 'unit_price', 'base_cost', 'avg_freight_cost',
        'units_per_pallet',
    ),
    'inventory_status': (
        'product_id', 'quantity_on_hand', 'quantity_allocated',
        'quantity_incoming', 'expected_restock_date', 'reorder_point',
    ),
    'customers': (
        'account_number', 'customer_name', 'credit_limit',
        'unpaid_balance', 'last_payment_date',
        'primary_contact_name', 'phone', 'fax', 'email', 'billing_terms', 'crm_notes',
    ),
    'customer_addresses': (
        'address_id', 'account_number', 'address_type', 'label',
        'recipient_name', 'street_line1', 'street_line2', 'city',
        'state', 'postal_code', 'delivery_instructions', 'is_default',
    ),
    'customer_payment_methods': (
        'method_id', 'account_number', 'method_type', 'provider_brand',
        'masked_last4', 'processor_token', 'exp_month', 'exp_year',
        'billing_name', 'is_default', 'created_at',
    ),
    'orders': (
        'invoice_number', 'account_number', 'order_date',
        'order_status', 'shipped_date', 'created_by', 'ship_to_address',
    ),
    'order_items': (
        'order_item_id', 'invoice_number', 'product_id',
        'quantity', 'price_at_sale', 'cost_at_sale',
    ),
    'payments': (
        'payment_id', 'account_number', 'payment_amount',
        'payment_date', 'recorded_by', 'payment_method_summary',
    ),
    'warehouse_locations': (
        'location_id', 'building', 'floor', 'room', 'aisle', 'rack',
        'level', 'location_type', 'pallet_capacity', 'barcode',
    ),
    'product_locations': (
        'product_id', 'location_id', 'is_primary_pick', 'max_unit_capacity',
    ),
    'purchase_orders': (
        'po_number', 'brand_id', 'order_date', 'expected_delivery_date',
        'status', 'total_freight_cost', 'received_date', 'created_by',
    ),
    'po_items': (
        'po_item_id', 'po_number', 'product_id', 'quantity_ordered',
        'quantity_received', 'unit_cost',
    ),
    'product_vendors': (
        'product_id', 'brand_id', 'vendor_sku', 'vendor_cost',
        'lead_time_days', 'is_preferred', 'notes',
    ),
    'expense_purchase_orders': (
        'epo_number', 'vendor_name', 'department', 'order_date',
        'expected_delivery_date', 'status', 'ap_status', 'shipping_tax_cost',
        'notes', 'created_by', 'approved_by', 'approved_at',
        'received_date', 'paid_date',
    ),
    'expense_po_items': (
        'expense_item_id', 'epo_number', 'expense_category', 'description',
        'unit', 'quantity', 'unit_cost',
    ),
    'inventory_transactions': (
        'transaction_id', 'product_id', 'transaction_type', 'quantity_delta',
        'quantity_before', 'quantity_after', 'reference_id', 'notes', 'created_at',
        'performed_by',
    ),
    'cycle_count_books': (
        'book_id', 'book_name', 'strategy', 'scope_filter',
        'blind_mode', 'status', 'created_at', 'completed_at', 'created_by',
    ),
    'cycle_count_items': (
        'book_item_id', 'book_id', 'product_id', 'bin_barcode',
        'expected_qty', 'counted_qty', 'variance', 'unit_landed_cost', 'counted_at',
    ),
    'requirements': ('category', 'required_accessory', 'quantity_multiplier'),
    'rules': ('category', 'color_matching_type'),
    'users': (
        'user_id', 'username', 'full_name', 'role',
        'password_hash', 'is_active', 'created_at',
        'theme_preference', 'color_vision_mode',
    ),
    'audit_logs': (
        'log_id', 'created_at', 'actor', 'actor_role',
        'entity_type', 'entity_id', 'action', 'reason', 'changes_json',
    ),
}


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
    Apply idempotent incremental column and table upgrades to an existing SQLite database.

    Ensures pre-existing local databases receive incremental columns
    (`inventory_status.quantity_allocated`, `inventory_status.reorder_point`,
    `orders.order_status`, `orders.shipped_date`, `products.units_per_pallet`)
    and new relational tables (`purchase_orders`, `po_items`,
    `inventory_transactions`, `cycle_count_books`, `cycle_count_items`) without
    losing live data. Historical orders that existed prior to order lifecycle
    tracking are backfilled as `'SHIPPED'` with `shipped_date = order_date`.

    Args:
        connection (sqlite3.Connection): Open connection to the target database.
    """
    cursor = connection.cursor()

    # 1. Ensure inventory_status tracks soft-allocated stock and reorder thresholds
    cursor.execute("PRAGMA table_info(inventory_status);")
    inv_cols = {row[1] for row in cursor.fetchall()}
    if 'quantity_allocated' not in inv_cols:
        cursor.execute("ALTER TABLE inventory_status ADD COLUMN quantity_allocated INTEGER NOT NULL DEFAULT 0;")
    if 'reorder_point' not in inv_cols:
        cursor.execute("ALTER TABLE inventory_status ADD COLUMN reorder_point INTEGER NOT NULL DEFAULT 20;")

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
    if 'allowed_units' not in prod_cols:
        cursor.execute("ALTER TABLE products ADD COLUMN allowed_units TEXT;")

    # 4. Ensure Purchasing & Replenishment tables exist on pre-existing local databases
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS purchase_orders (
            po_number INTEGER PRIMARY KEY AUTOINCREMENT,
            brand_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            expected_delivery_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            total_freight_cost REAL NOT NULL DEFAULT 0.0,
            received_date TEXT,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS po_items (
            po_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            po_number INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity_ordered INTEGER NOT NULL,
            quantity_received INTEGER NOT NULL DEFAULT 0,
            unit_cost REAL NOT NULL,
            FOREIGN KEY (po_number) REFERENCES purchase_orders(po_number) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(product_id),
            UNIQUE(po_number, product_id)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS product_vendors (
            product_id INTEGER NOT NULL,
            brand_id INTEGER NOT NULL,
            vendor_sku TEXT,
            vendor_cost REAL NOT NULL,
            lead_time_days INTEGER NOT NULL DEFAULT 14,
            is_preferred INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id) ON DELETE CASCADE,
            PRIMARY KEY (product_id, brand_id)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS expense_purchase_orders (
            epo_number INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT 'Warehouse',
            order_date TEXT NOT NULL,
            expected_delivery_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
            ap_status TEXT NOT NULL DEFAULT 'UNBILLED',
            shipping_tax_cost REAL NOT NULL DEFAULT 0.0,
            notes TEXT,
            created_by TEXT DEFAULT 'system',
            approved_by TEXT,
            approved_at TEXT,
            received_date TEXT,
            paid_date TEXT
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS expense_po_items (
            expense_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            epo_number INTEGER NOT NULL,
            expense_category TEXT NOT NULL DEFAULT 'Warehouse Consumables',
            description TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'EA',
            quantity REAL NOT NULL,
            unit_cost REAL NOT NULL,
            FOREIGN KEY (epo_number) REFERENCES expense_purchase_orders(epo_number) ON DELETE CASCADE
        );
    """)

    # 5. Ensure Inventory Audit Ledger & Cycle Count Book tables exist on pre-existing DBs
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS inventory_transactions (
            transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            quantity_delta INTEGER NOT NULL,
            quantity_before INTEGER NOT NULL,
            quantity_after INTEGER NOT NULL,
            reference_id TEXT,
            notes TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (product_id) REFERENCES products(product_id)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cycle_count_books (
            book_id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_name TEXT NOT NULL,
            strategy TEXT NOT NULL,
            scope_filter TEXT,
            blind_mode INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL,
            completed_at TEXT
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cycle_count_items (
            book_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            bin_barcode TEXT,
            expected_qty INTEGER,
            counted_qty INTEGER,
            variance INTEGER,
            unit_landed_cost REAL,
            counted_at TEXT,
            FOREIGN KEY (book_id) REFERENCES cycle_count_books(book_id) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(product_id),
            UNIQUE(book_id, product_id)
        );
    """)

    # 6. Ensure configurable Kit/BOM & matching rulebook tables exist persistently
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS requirements (
            category TEXT NOT NULL,
            required_accessory TEXT NOT NULL,
            quantity_multiplier REAL NOT NULL,
            UNIQUE(category, required_accessory)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rules (
            category TEXT PRIMARY KEY,
            color_matching_type TEXT NOT NULL DEFAULT 'Required'
        );
    """)

    # 7. Ensure RBAC users table and operator attribution columns exist
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            theme_preference TEXT NOT NULL DEFAULT 'light',
            color_vision_mode TEXT NOT NULL DEFAULT 'default'
        );
    """)
    cursor.execute("PRAGMA table_info(users);")
    user_cols = {row[1] for row in cursor.fetchall()}
    if 'theme_preference' not in user_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN theme_preference TEXT NOT NULL DEFAULT 'light';")
    if 'color_vision_mode' not in user_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN color_vision_mode TEXT NOT NULL DEFAULT 'default';")

    attribution_upgrades = (
        ('orders', 'created_by'),
        ('payments', 'recorded_by'),
        ('purchase_orders', 'created_by'),
        ('inventory_transactions', 'performed_by'),
        ('cycle_count_books', 'created_by'),
    )
    for table_name, col_name in attribution_upgrades:
        cursor.execute(f"SELECT name FROM sqlite_master WHERE type='table' AND name=?;", (table_name,))
        if not cursor.fetchone():
            continue
        cursor.execute(f"PRAGMA table_info({table_name});")
        existing = {row[1] for row in cursor.fetchall()}
        if col_name not in existing:
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} TEXT DEFAULT 'system';")

    # 8. Ensure Customer Service & CRM tables and extended columns exist
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS customer_addresses (
            address_id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_number INTEGER NOT NULL,
            address_type TEXT NOT NULL DEFAULT 'DELIVERY',
            label TEXT NOT NULL,
            recipient_name TEXT,
            street_line1 TEXT NOT NULL,
            street_line2 TEXT,
            city TEXT NOT NULL,
            state TEXT NOT NULL,
            postal_code TEXT NOT NULL,
            delivery_instructions TEXT,
            is_default INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (account_number) REFERENCES customers(account_number) ON DELETE CASCADE
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS customer_payment_methods (
            method_id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_number INTEGER NOT NULL,
            method_type TEXT NOT NULL,
            provider_brand TEXT NOT NULL,
            masked_last4 TEXT NOT NULL,
            processor_token TEXT NOT NULL UNIQUE,
            exp_month INTEGER,
            exp_year INTEGER,
            billing_name TEXT,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (account_number) REFERENCES customers(account_number) ON DELETE CASCADE
        );
    """)

    crm_column_upgrades = (
        ('customers', 'primary_contact_name', 'TEXT'),
        ('customers', 'phone', 'TEXT'),
        ('customers', 'fax', 'TEXT'),
        ('customers', 'email', 'TEXT'),
        ('customers', 'billing_terms', "TEXT NOT NULL DEFAULT 'Net 30'"),
        ('customers', 'crm_notes', 'TEXT'),
        ('orders', 'ship_to_address', 'TEXT'),
        ('payments', 'payment_method_summary', 'TEXT'),
    )
    for table_name, col_name, col_def in crm_column_upgrades:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?;", (table_name,))
        if not cursor.fetchone():
            continue
        cursor.execute(f"PRAGMA table_info({table_name});")
        existing = {row[1] for row in cursor.fetchall()}
        if col_name not in existing:
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def};")

    # 9. Ensure immutable database change audit log table exists
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            actor_role TEXT,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            action TEXT NOT NULL,
            reason TEXT,
            changes_json TEXT NOT NULL
        );
    """)

    connection.commit()


def initialize_local_database():
    """
    Ensure the local SQLite database and persistent rulebook tables exist.

    On a first launch (when DB_FILE is missing), runs the migration ETL pipeline
    to create and populate the 3NF schema from legacy CSV files. Afterwards,
    applies idempotent schema upgrades and seeds `requirements` and `rules`
    from `data/` CSVs using stdlib `csv` ONLY when each table is empty, so any
    user-customized Kit/BOM rules persist across restarts.
    """
    # Auto-install and populate the normalized database on first launch
    if not os.path.exists(DB_FILE):
        print("First launch detected. Building and populating the warehouse database...")
        migrate.migrate_data()
        print("Warehouse database built successfully!")

    connection = None
    try:
        connection = get_connection()

        # Apply any missing incremental columns and tables to existing local databases
        ensure_schema_updates(connection)
        cursor = connection.cursor()

        # Seed CSV rulebooks only when tables are empty to preserve user edits
        cursor.execute("SELECT COUNT(*) FROM requirements;")
        if cursor.fetchone()[0] == 0:
            requirements_csv = os.path.join(DATA_DIR, 'requirements.csv')
            if os.path.exists(requirements_csv):
                with open(requirements_csv, mode='r', encoding='utf-8', newline='') as f:
                    for row in csv.DictReader(f):
                        cursor.execute(
                            """INSERT OR IGNORE INTO requirements
                               (category, required_accessory, quantity_multiplier)
                               VALUES (?, ?, ?);""",
                            (
                                row['category'].strip(),
                                row['required_accessory'].strip(),
                                float(row['quantity_multiplier']),
                            ),
                        )

        cursor.execute("SELECT COUNT(*) FROM rules;")
        if cursor.fetchone()[0] == 0:
            category_rules_csv = os.path.join(DATA_DIR, 'category_rules.csv')
            if os.path.exists(category_rules_csv):
                with open(category_rules_csv, mode='r', encoding='utf-8', newline='') as f:
                    for row in csv.DictReader(f):
                        cursor.execute(
                            """INSERT OR IGNORE INTO rules
                               (category, color_matching_type)
                               VALUES (?, ?);""",
                            (
                                row['category'].strip(),
                                row['color_matching_type'].strip(),
                            ),
                        )

        connection.commit()

        # Seed default bootstrap ADMIN user only when the users table is empty
        import auth
        auth.ensure_default_admin(connection)
    except Exception as e:
        print(f"Rules initialization error:\n{e}")
    finally:
        if connection:
            connection.close()


def check_setup():
    """
    Verify Python runtime, operational rulebook CSVs, and SQLite database integrity.

    Performs progressive environment validation before launching the interactive CLI:
        1. Confirms Python version meets `MIN_PYTHON_VERSION` (>= 3.10).
        2. Reports whether a virtual environment is active.
        3. Confirms required operational rulebook CSVs (`requirements.csv`,
           `category_rules.csv`) exist under `DATA_DIR`.
        4. Verifies `DB_FILE` exists on disk.
        5. Verifies all 19 required tables (17 core 3NF tables + `requirements`
           + `rules`) exist in SQLite.
        6. Inspects `PRAGMA table_info` for each required table to ensure no
           critical columns are missing.
        7. Executes `PRAGMA integrity_check` and `PRAGMA foreign_key_check` to
           detect database corruption or orphaned relational keys.

    Returns:
        bool: True if the environment and database pass all integrity checks,
              False otherwise (preventing the application from launching into a
              broken state).
    """
    print("--- Environment Check ---")

    # 1. Verify minimum supported Python runtime version
    if sys.version_info < MIN_PYTHON_VERSION:
        print(
            f"Python Version: {sys.version.split()[0]} "
            f"(Requires Python {MIN_PYTHON_VERSION[0]}.{MIN_PYTHON_VERSION[1]}+)"
        )
        return False
    print(f"Python Version: {sys.version.split()[0]} (OK)")

    # 2. Detect whether an isolated virtual environment is active (informational)
    if sys.prefix != sys.base_prefix:
        print("Virtual Environment: Active")
    else:
        print("Running in Global Python")

    # 3. Verify operational CSV rulebooks exist in DATA_DIR
    missing_rulebooks = [
        filename
        for filename in REQUIRED_RULEBOOK_FILES
        if not os.path.exists(os.path.join(DATA_DIR, filename))
    ]
    if missing_rulebooks:
        print(f"Rulebooks: Missing required CSV files in {DATA_DIR}: {missing_rulebooks}")
        return False
    print("Rulebooks: Found requirements.csv & category_rules.csv")

    # 4. Verify the database file exists before opening a connection
    if not os.path.exists(DB_FILE):
        print(
            f"{DB_FILE}: Not found. Please run python seeding/create_fictional_data.py "
            "or python migrations/migrate.py first."
        )
        return False

    print(f"{DB_FILE}: Found\nVerifying integrity of database...")
    connection = None
    try:
        connection = get_connection()
        cursor = connection.cursor()

        # 5. Retrieve all existing table names from SQLite's internal schema catalog
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {row[0] for row in cursor.fetchall()}

        missing_tables = [
            table for table in REQUIRED_TABLES_AND_COLUMNS if table not in tables
        ]
        if missing_tables:
            print(f"Database: Missing tables\n{missing_tables}")
            return False

        # 6. Validate required columns for every required table
        missing_columns = {}
        for table_name, expected_cols in REQUIRED_TABLES_AND_COLUMNS.items():
            cursor.execute(f"PRAGMA table_info({table_name});")
            existing_cols = {row[1] for row in cursor.fetchall()}
            absent = [col for col in expected_cols if col not in existing_cols]
            if absent:
                missing_columns[table_name] = absent

        if missing_columns:
            print(f"Database: Missing required columns\n{missing_columns}")
            return False

        # 7. Run SQLite structural integrity check
        cursor.execute("PRAGMA integrity_check;")
        integrity_results = [row[0] for row in cursor.fetchall()]
        if integrity_results != ['ok']:
            print(f"Database Integrity: Failed ({integrity_results})")
            return False

        # 8. Run SQLite foreign-key referential integrity check
        cursor.execute("PRAGMA foreign_key_check;")
        fk_violations = cursor.fetchall()
        if fk_violations:
            print(
                "Database Foreign Keys: Integrity violations detected "
                f"({len(fk_violations)} row(s))"
            )
            return False

        print("Database: All core normalized & rulebook tables verified\nDatabase Integrity: Good")
        return True
    except sqlite3.Error as e:
        print(f"Database verification error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()
