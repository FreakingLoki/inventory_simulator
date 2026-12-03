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
    assert 'quantity_allocated' in inv_cols
    assert {'order_status', 'shipped_date'}.issubset(order_cols)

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
    """Verify `check_setup()` returns True when all 11 core normalized tables exist."""
    db_path = tmp_path / "valid.db"
    _create_db_from_schema(db_path)

    monkeypatch.setattr(database, 'DB_FILE', str(db_path))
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
