"""
Unit Tests for Database Initialization, Schema Upgrades & Integrity Checks (`database.py`).

Uses `tmp_path` isolated SQLite files so the live `wms_normalized.db` is never
modified during testing.
"""

import os
import sqlite3
import database


def _create_db_from_schema(db_path):
    """Create a fresh SQLite database file initialized from `migrations/schema.sql`."""
    schema_path = os.path.join(database.PROJECT_ROOT, 'migrations', 'schema.sql')
    with open(schema_path, 'r', encoding='utf-8') as f:
        schema_sql = f.read()
    conn = sqlite3.connect(db_path)
    conn.executescript(schema_sql)
    conn.close()


def test_ensure_schema_updates_upgrades_legacy_db_idempotently(tmp_path):
    """Verify `ensure_schema_updates()` adds missing columns and backfills historical orders safely."""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT
        );
        CREATE TABLE inventory_status (
            product_id INTEGER PRIMARY KEY,
            quantity_on_hand INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE orders (
            invoice_number INTEGER PRIMARY KEY,
            account_number INTEGER NOT NULL,
            order_date TEXT NOT NULL
        );
        CREATE TABLE payments (
            payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_number INTEGER,
            payment_amount REAL,
            payment_date TEXT
        );
        CREATE TABLE customers (
            account_number INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            credit_limit REAL NOT NULL,
            unpaid_balance REAL NOT NULL,
            last_payment_date TEXT
        );
        CREATE TABLE users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        INSERT INTO orders (invoice_number, account_number, order_date)
        VALUES (1001, 0, '2025-11-20');
    """)

    # Run upgrade twice to confirm idempotency
    database.ensure_schema_updates(conn)
    database.ensure_schema_updates(conn)

    cursor = conn.cursor()
    prod_cols = {row[1] for row in cursor.execute("PRAGMA table_info(products);")}
    inv_cols = {row[1] for row in cursor.execute("PRAGMA table_info(inventory_status);")}
    order_cols = {row[1] for row in cursor.execute("PRAGMA table_info(orders);")}

    assert 'units_per_pallet' in prod_cols
    assert {'quantity_allocated', 'reorder_point'}.issubset(inv_cols)
    assert {'order_status', 'shipped_date', 'created_by'}.issubset(order_cols)

    tables = {row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")}
    assert {
        'purchase_orders', 'po_items',
        'product_vendors', 'expense_purchase_orders', 'expense_po_items',
        'customer_addresses', 'customer_payment_methods',
        'inventory_transactions', 'cycle_count_books', 'cycle_count_items',
        'requirements', 'rules', 'users', 'audit_logs',
    }.issubset(tables)

    pay_cols = {row[1] for row in cursor.execute("PRAGMA table_info(payments);")}
    cust_cols = {row[1] for row in cursor.execute("PRAGMA table_info(customers);")}
    po_cols = {row[1] for row in cursor.execute("PRAGMA table_info(purchase_orders);")}
    txn_cols = {row[1] for row in cursor.execute("PRAGMA table_info(inventory_transactions);")}
    book_cols = {row[1] for row in cursor.execute("PRAGMA table_info(cycle_count_books);")}
    user_cols = {row[1] for row in cursor.execute("PRAGMA table_info(users);")}
    assert {'recorded_by', 'payment_method_summary'}.issubset(pay_cols)
    assert {'primary_contact_name', 'phone', 'fax', 'email', 'billing_terms', 'crm_notes'}.issubset(cust_cols)
    assert 'ship_to_address' in order_cols
    assert 'created_by' in po_cols
    assert 'performed_by' in txn_cols
    assert 'created_by' in book_cols
    assert {'theme_preference', 'color_vision_mode'}.issubset(user_cols)

    # Verify legacy order was backfilled as SHIPPED with shipped_date = order_date
    cursor.execute("SELECT order_status, shipped_date FROM orders WHERE invoice_number = 1001")
    assert cursor.fetchone() == ('SHIPPED', '2025-11-20')
    conn.close()


def test_check_setup_missing_file(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` returns False when the target database file does not exist."""
    monkeypatch.setattr(database, 'DB_FILE', str(tmp_path / "missing.db"))
    assert database.check_setup() is False
    assert "Not found" in capsys.readouterr().out


def test_check_setup_missing_tables(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` returns False and lists missing core tables."""
    db_path = tmp_path / "partial.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE brands (brand_id INTEGER PRIMARY KEY, brand_name TEXT);")
    conn.close()

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    assert database.check_setup() is False
    assert "Missing tables" in capsys.readouterr().out


def test_check_setup_valid_schema(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` returns True when all 19 tables, columns, and integrity checks pass."""
    db_path = tmp_path / "valid.db"
    _create_db_from_schema(db_path)

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    assert database.check_setup() is True
    assert "Database Integrity: Good" in capsys.readouterr().out


def test_initialize_local_database_loads_rulebooks(tmp_path, monkeypatch):
    """Verify `initialize_local_database()` upgrades schema and loads CSV rulebooks from `data/`."""
    db_path = tmp_path / "app.db"
    _create_db_from_schema(db_path)

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    conn = sqlite3.connect(db_path)
    req_count = conn.execute("SELECT COUNT(*) FROM requirements;").fetchone()[0]
    rule_count = conn.execute("SELECT COUNT(*) FROM rules;").fetchone()[0]
    conn.close()

    assert req_count > 0
    assert rule_count > 0


def test_initialize_local_database_preserves_custom_kit_rules(tmp_path, monkeypatch):
    """Verify re-running `initialize_local_database()` preserves custom user-added Kit/BOM rules."""
    db_path = tmp_path / "custom_rules.db"
    _create_db_from_schema(db_path)

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO requirements (category, required_accessory, quantity_multiplier) VALUES (?, ?, ?);",
        ('Decking', 'Hidden Fasteners', 0.5),
    )
    conn.execute(
        "INSERT INTO rules (category, color_matching_type) VALUES (?, ?);",
        ('Decking', 'Ignore'),
    )
    conn.commit()
    conn.close()

    # Re-initialize on startup — custom rules must NOT be wiped out
    database.initialize_local_database()

    conn = sqlite3.connect(db_path)
    custom_req = conn.execute(
        "SELECT quantity_multiplier FROM requirements WHERE category = 'Decking' AND required_accessory = 'Hidden Fasteners';"
    ).fetchone()
    custom_rule = conn.execute(
        "SELECT color_matching_type FROM rules WHERE category = 'Decking';"
    ).fetchone()
    conn.close()

    assert custom_req == (0.5,)
    assert custom_rule == ('Ignore',)


def test_initialize_local_database_seeds_default_admin_once(tmp_path, monkeypatch):
    """Verify `initialize_local_database()` seeds `admin`/`admin123` only when `users` is empty."""
    import auth

    db_path = tmp_path / "admin_seed.db"
    _create_db_from_schema(db_path)

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    admin = auth.authenticate_user('admin', 'admin123')
    assert admin is not None
    assert admin['role'] == 'ADMIN'

    # Change password and re-initialize -> password change must survive restart
    assert auth.change_password('admin', 'customPass99') is True
    database.initialize_local_database()
    assert auth.authenticate_user('admin', 'admin123') is None
    assert auth.authenticate_user('admin', 'customPass99') is not None


def test_get_connection_enables_foreign_keys_and_row_factory(tmp_path, monkeypatch):
    """Verify `get_connection()` enables `PRAGMA foreign_keys = ON` and optional `sqlite3.Row`."""
    db_path = tmp_path / "conn_test.db"
    _create_db_from_schema(db_path)
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))

    conn = database.get_connection()
    fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
    assert fk_enabled == 1
    assert conn.row_factory is None
    conn.close()

    row_conn = database.get_connection(row_factory=True)
    assert row_conn.row_factory is sqlite3.Row
    assert row_conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
    row_conn.close()


def test_check_setup_missing_rulebook_csv(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` fails gracefully when required CSV rulebooks are absent."""
    db_path = tmp_path / "valid.db"
    _create_db_from_schema(db_path)
    empty_data_dir = tmp_path / "empty_data"
    empty_data_dir.mkdir()

    monkeypatch.setattr(database, 'DATA_DIR', str(empty_data_dir))
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))

    assert database.check_setup() is False
    assert "Missing required CSV files" in capsys.readouterr().out


def test_check_setup_missing_required_columns(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` detects missing columns on existing tables via `PRAGMA table_info`."""
    db_path = tmp_path / "stale_cols.db"
    _create_db_from_schema(db_path)
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    # Recreate `products` missing `units_per_pallet` to simulate an un-migrated table
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        PRAGMA foreign_keys = OFF;
        DROP TABLE products;
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            brand_id INTEGER,
            sub_category_id INTEGER,
            product_name TEXT,
            sub_type TEXT,
            unit TEXT,
            unit_price REAL
        );
    """)
    conn.close()

    assert database.check_setup() is False
    out = capsys.readouterr().out
    assert "Missing required columns" in out
    assert "products" in out


def test_check_setup_detects_foreign_key_violation(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` catches orphaned rows via `PRAGMA foreign_key_check`."""
    db_path = tmp_path / "fk_broken.db"
    _create_db_from_schema(db_path)
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    # Insert an orphaned inventory_status row with foreign_keys disabled
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO inventory_status (product_id, quantity_on_hand) VALUES (999999, 5);"
    )
    conn.commit()
    conn.close()

    assert database.check_setup() is False
    assert "Integrity violations detected" in capsys.readouterr().out


def test_check_setup_python_version_global_env_and_corrupt_integrity(tmp_path, monkeypatch, capsys):
    """Verify `check_setup()` checks Python version, reports global env, and catches corrupt integrity."""
    import sys

    # 1. Python version < MIN_PYTHON_VERSION
    monkeypatch.setattr(sys, 'version_info', (3, 9, 0, 'final', 0))
    assert database.check_setup() is False
    assert "Requires Python 3.10+" in capsys.readouterr().out

    # Restore real Python version and force global Python environment detection
    monkeypatch.undo()
    db_path = tmp_path / "integrity_fail.db"
    _create_db_from_schema(db_path)
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
    database.initialize_local_database()

    monkeypatch.setattr(sys, 'prefix', sys.base_prefix)

    # Proxy cursor/connection simulating non-'ok' PRAGMA integrity_check result
    real_conn = sqlite3.connect(db_path)

    class _IntegrityProxyCursor:
        def __init__(self, inner):
            self._inner = inner
            self._last_sql = ""

        def execute(self, sql, *args, **kwargs):
            self._last_sql = sql
            return self._inner.execute(sql, *args, **kwargs)

        def fetchall(self):
            if "integrity_check" in self._last_sql.lower():
                return [('row 1 missing from index idx_fake',)]
            return self._inner.fetchall()

        def __getattr__(self, name):
            return getattr(self._inner, name)

    class _IntegrityProxyConn:
        def __init__(self, inner):
            self._inner = inner

        def cursor(self):
            return _IntegrityProxyCursor(self._inner.cursor())

        def close(self):
            self._inner.close()

    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: _IntegrityProxyConn(real_conn))
    assert database.check_setup() is False
    out = capsys.readouterr().out
    assert "Running in Global Python" in out
    assert "Database Integrity: Failed" in out


def test_database_error_catches_in_check_setup_and_init(tmp_path, monkeypatch, failing_db_factory, capsys):
    """Verify `check_setup()` and `initialize_local_database()` catch and report SQLite errors cleanly."""
    db_path = tmp_path / "err.db"
    _create_db_from_schema(db_path)
    monkeypatch.setattr(database, 'DB_FILE', str(db_path))

    conn_check = failing_db_factory("boom check")
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn_check)
    assert database.check_setup() is False
    assert conn_check.closed is True

    conn_init = failing_db_factory("boom init")
    monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn_init)
    database.initialize_local_database()
    assert conn_init.closed is True

    out = capsys.readouterr().out
    assert "Database verification error" in out
    assert "Rules initialization error" in out


