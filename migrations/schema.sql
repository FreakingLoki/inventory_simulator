-- enable foreign key support in SQLite
PRAGMA foreign_keys = ON;

-- 1. Lookup Tables
CREATE TABLE brands (
    brand_id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_name TEXT NOT NULL UNIQUE
);

CREATE TABLE categories (
    category_id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_name TEXT NOT NULL UNIQUE
);

CREATE TABLE sub_categories (
    sub_category_id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    sub_category_name TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories(category_id),
    UNIQUE(category_id, sub_category_name)
);

-- 2. Clean Product Profile
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    brand_id INTEGER,
    sub_category_id INTEGER,
    product_name TEXT,
    sub_type TEXT,
    unit TEXT,
    unit_price REAL,
    base_cost REAL DEFAULT 0.0,
    avg_freight_cost REAL DEFAULT 0.0
);

-- 3. Logistics & Live Data
CREATE TABLE inventory_status (
    product_id INTEGER PRIMARY KEY,
    quantity_on_hand INTEGER NOT NULL DEFAULT 0,
    quantity_incoming INTEGER NOT NULL DEFAULT 0,
    expected_restock_date TEXT, -- SQLite handles dates as TEXT (ISO8601 strings)
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

-- 4. Transactions
CREATE TABLE customers (
    account_number INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL,
    credit_limit REAL NOT NULL,
    unpaid_balance REAL NOT NULL,
    last_payment_date TEXT
);

CREATE TABLE orders (
    invoice_number INTEGER PRIMARY KEY,
    account_number INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    FOREIGN KEY (account_number) REFERENCES customers(account_number)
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
    payment_date TEXT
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