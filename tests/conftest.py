"""
Shared Pytest Fixtures & In-Memory Database Sandbox Configuration.

Intercepts all `sqlite3.connect` calls during test execution and redirects
them to a shared in-memory SQLite instance (`file::memory:?cache=shared`)
seeded with a baseline 3NF schema and sample product data. This guarantees
fast, isolated test runs without touching the live `wms_normalized.db` file.
"""

import sys
import os

# Add the project root to sys.path so test modules can import application packages directly
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import sqlite3
import pytest
from unittest.mock import patch


@pytest.fixture
def mock_db():
    """
    Provide an isolated, pre-seeded in-memory SQLite database for a single test.

    Holds a master connection open to keep the shared-cache in-memory database
    alive across multiple `sqlite3.connect()` calls made by application code
    (which opens and closes its own connections per operation). Patches
    `sqlite3.connect` for the duration of the test and tears down the in-memory
    database when the test finishes.

    Yields:
        sqlite3.Connection: Master connection to the seeded in-memory database
                            for direct test setup and state assertions.
    """
    # 1. Create a shared in-memory database URI so multiple connections see the same state
    db_uri = 'file::memory:?cache=shared'

    # Capture the real sqlite3.connect before monkey-patching it below
    real_connect = sqlite3.connect

    # 2. Keep a master connection open so SQLite does not drop the in-memory DB between calls
    master_conn = real_connect(db_uri, uri=True, check_same_thread=False)
    cursor = master_conn.cursor()

    # 3. Build the core 3NF schema structure and seed one baseline Hero product (#100001)
    cursor.executescript("""
        CREATE TABLE brands (
            brand_id INTEGER PRIMARY KEY,
            brand_name TEXT
        );
        
        CREATE TABLE categories (
            category_id INTEGER PRIMARY KEY,
            category_name TEXT
        );
        
        CREATE TABLE sub_categories (
            sub_category_id INTEGER PRIMARY KEY,
            category_id INTEGER,
            sub_category_name TEXT
        );
        
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY, 
            brand_id INTEGER, 
            sub_category_id INTEGER, 
            product_name TEXT, 
            sub_type TEXT, 
            unit TEXT, 
            allowed_units TEXT,
            unit_price REAL,
            base_cost REAL DEFAULT 0.0,
            avg_freight_cost REAL DEFAULT 0.0,
            units_per_pallet INTEGER DEFAULT 0
        );
        
        CREATE TABLE inventory_status (
            product_id INTEGER PRIMARY KEY,
            quantity_on_hand INTEGER,
            quantity_allocated INTEGER DEFAULT 0,
            quantity_incoming INTEGER,
            expected_restock_date TEXT,
            reorder_point INTEGER NOT NULL DEFAULT 20
        );
        
        CREATE TABLE customers (
            account_number INTEGER PRIMARY KEY,
            customer_name TEXT,
            credit_limit REAL,
            unpaid_balance REAL,
            last_payment_date TEXT,
            primary_contact_name TEXT,
            phone TEXT,
            fax TEXT,
            email TEXT,
            billing_terms TEXT NOT NULL DEFAULT 'Net 30',
            crm_notes TEXT
        );

        CREATE TABLE customer_addresses (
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

        CREATE TABLE customer_payment_methods (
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
        
        CREATE TABLE orders (
            invoice_number INTEGER PRIMARY KEY,
            account_number INTEGER,
            order_date TEXT,
            order_status TEXT DEFAULT 'ALLOCATED',
            shipped_date TEXT,
            created_by TEXT DEFAULT 'system',
            ship_to_address TEXT
        );
        
        CREATE TABLE order_items (
            order_item_id INTEGER PRIMARY KEY, 
            invoice_number INTEGER, 
            product_id INTEGER, 
            quantity REAL, 
            price_at_sale REAL,
            cost_at_sale REAL DEFAULT 0.0
        );
        
        CREATE TABLE payments (
            payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_number INTEGER,
            payment_amount REAL,
            payment_date TEXT,
            recorded_by TEXT DEFAULT 'system',
            payment_method_summary TEXT
        );
        
        CREATE TABLE warehouse_locations (
            location_id INTEGER PRIMARY KEY AUTOINCREMENT,
            building TEXT NOT NULL,       
            floor TEXT,                   
            room TEXT,                    
            aisle TEXT,                   
            rack TEXT,                    
            level TEXT,                   
            location_type TEXT NOT NULL,  
            pallet_capacity INTEGER NOT NULL,
            barcode TEXT UNIQUE NOT NULL
        );

        CREATE TABLE product_locations (
            product_id INTEGER NOT NULL,
            location_id INTEGER NOT NULL,
            is_primary_pick BOOLEAN DEFAULT 0,
            max_unit_capacity INTEGER NOT NULL,
            FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
            FOREIGN KEY (location_id) REFERENCES warehouse_locations(location_id) ON DELETE CASCADE,
            PRIMARY KEY (product_id, location_id)
        );

        CREATE TABLE purchase_orders (
            po_number INTEGER PRIMARY KEY AUTOINCREMENT,
            brand_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            expected_delivery_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            total_freight_cost REAL NOT NULL DEFAULT 0.0,
            received_date TEXT,
            created_by TEXT DEFAULT 'system',
            FOREIGN KEY (brand_id) REFERENCES brands(brand_id)
        );

        CREATE TABLE po_items (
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

        CREATE TABLE product_vendors (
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

        CREATE TABLE expense_purchase_orders (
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

        CREATE TABLE expense_po_items (
            expense_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            epo_number INTEGER NOT NULL,
            expense_category TEXT NOT NULL DEFAULT 'Warehouse Consumables',
            description TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'EA',
            quantity REAL NOT NULL,
            unit_cost REAL NOT NULL,
            FOREIGN KEY (epo_number) REFERENCES expense_purchase_orders(epo_number) ON DELETE CASCADE
        );

        CREATE TABLE inventory_transactions (
            transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            quantity_delta INTEGER NOT NULL,
            quantity_before INTEGER NOT NULL,
            quantity_after INTEGER NOT NULL,
            reference_id TEXT,
            notes TEXT,
            created_at TEXT NOT NULL,
            performed_by TEXT DEFAULT 'system',
            FOREIGN KEY (product_id) REFERENCES products(product_id)
        );

        CREATE TABLE cycle_count_books (
            book_id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_name TEXT NOT NULL,
            strategy TEXT NOT NULL,
            scope_filter TEXT,
            blind_mode INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL,
            completed_at TEXT,
            created_by TEXT DEFAULT 'system'
        );

        CREATE TABLE cycle_count_items (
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

        CREATE TABLE requirements (
            category TEXT NOT NULL,
            required_accessory TEXT NOT NULL,
            quantity_multiplier REAL NOT NULL,
            UNIQUE(category, required_accessory)
        );

        CREATE TABLE rules (
            category TEXT PRIMARY KEY,
            color_matching_type TEXT NOT NULL DEFAULT 'Required'
        );

        CREATE TABLE users (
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

        CREATE TABLE audit_logs (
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

        -- Seed baseline hierarchy and Hero product (#100001) used across unit tests
        INSERT INTO brands (brand_id, brand_name) VALUES (1, 'Vertex Premium');
        INSERT INTO categories (category_id, category_name) VALUES (1, 'Siding');
        INSERT INTO sub_categories (sub_category_id, category_id, sub_category_name) VALUES (1, 1, 'Hero');

        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet) 
        VALUES (100001, 1, 1, 'Double-4 Siding', 'Snow White', 'Square', 252.0, 150.0, 15.0, 20);

        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date)
        VALUES (100001, 87, 0, 62, '2030-04-28');
    """)
    master_conn.commit()

    # 4. Patch sqlite3.connect so application modules transparently connect to the shared memory DB
    def mock_connect(*args, **kwargs):
        """Return a new connection pointing to the shared in-memory test database."""
        return real_connect(db_uri, uri=True, check_same_thread=False)

    with patch('sqlite3.connect', side_effect=mock_connect):
        yield master_conn  # Hand the master connection to the test function

    # 5. Teardown: close the master connection, erasing the in-memory database completely
    master_conn.close()


class _FailingCursor:
    """Stub SQLite cursor that raises `sqlite3.Error` on every query execution."""

    def __init__(self, error_message="simulated db error"):
        self._error_message = error_message

    def execute(self, *args, **kwargs):
        raise sqlite3.Error(self._error_message)

    def executescript(self, *args, **kwargs):
        raise sqlite3.Error(self._error_message)

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _FailingConnection:
    """Stub SQLite connection tracking `rollback()` and `close()` calls on DB failures."""

    def __init__(self, error_message="simulated db error"):
        self._error_message = error_message
        self.rollback_calls = 0
        self.commit_calls = 0
        self.closed = False

    def cursor(self):
        return _FailingCursor(self._error_message)

    def execute(self, *args, **kwargs):
        raise sqlite3.Error(self._error_message)

    def rollback(self):
        self.rollback_calls += 1

    def commit(self):
        self.commit_calls += 1

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.rollback()
        self.close()
        return False


@pytest.fixture
def failing_db_factory():
    """
    Provide a factory creating stub connections whose queries raise `sqlite3.Error`.

    Each returned connection records `rollback_calls` and `closed` so tests can
    verify transactional rollbacks and connection cleanup without modifying
    production code or touching real database files.
    """
    def _factory(error_message="simulated db error"):
        return _FailingConnection(error_message)

    return _factory

