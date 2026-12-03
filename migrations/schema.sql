-- =============================================================================
-- Portfolio: WMS Simulator - 3NF Normalized SQLite Database Schema
-- =============================================================================
-- Decouples static product catalog metadata, fluid warehouse logistics,
-- customer financial ledgers, immutable historical transactions, and
-- physical warehouse bin mapping into 10 core relational tables.
-- =============================================================================

-- Enforce referential integrity constraints across all foreign keys in SQLite
PRAGMA foreign_keys = ON;

-- -----------------------------------------------------------------------------
-- 1. Lookup Tables (Independent Product Hierarchy)
-- Allows brands, categories, and sub-categories to exist independently
-- without requiring active products.
-- -----------------------------------------------------------------------------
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
    UNIQUE(category_id, sub_category_name) -- Prevent duplicate sub-categories within the same parent category
);

-- -----------------------------------------------------------------------------
-- 2. Core Product Catalog (Static Profile & Cost Baselines)
-- Holds unchanging item descriptions, pricing, and moving-average freight cost
-- used to calculate fully landed cost at point of sale.
-- -----------------------------------------------------------------------------
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    brand_id INTEGER,
    sub_category_id INTEGER,
    product_name TEXT,
    sub_type TEXT,                   -- Flexible modifier (color, R-Value, board spec, or 'Universal')
    unit TEXT,                       -- Sellable unit of measure (Square, Bundle, Sheet, Bag, PC)
    unit_price REAL,
    base_cost REAL DEFAULT 0.0,      -- Wholesale material cost before freight
    avg_freight_cost REAL DEFAULT 0.0, -- Moving-average inbound freight cost per unit
    units_per_pallet INTEGER DEFAULT 0 -- Units fitting on a single pallet (used for bin capacity math)
);

-- -----------------------------------------------------------------------------
-- 3. Logistics & Live Inventory Layer
-- Separates frequently changing stock counts and incoming PO ETAs from static
-- catalog records to avoid update anomalies.
-- -----------------------------------------------------------------------------
CREATE TABLE inventory_status (
    product_id INTEGER PRIMARY KEY,
    quantity_on_hand INTEGER NOT NULL DEFAULT 0,
    quantity_allocated INTEGER NOT NULL DEFAULT 0, -- Soft-reserved stock awaiting truck loading
    quantity_incoming INTEGER NOT NULL DEFAULT 0,
    expected_restock_date TEXT, -- SQLite stores ISO-8601 dates ('YYYY-MM-DD') as TEXT
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

-- -----------------------------------------------------------------------------
-- 4. Customers, Orders, Line Items & Payments (Transactional Ledger)
-- Locks in point-of-sale prices and landed costs on order_items so future
-- catalog changes never rewrite historical invoices or gross profit reports.
-- -----------------------------------------------------------------------------
CREATE TABLE customers (
    account_number INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL,
    credit_limit REAL NOT NULL,
    unpaid_balance REAL NOT NULL,
    last_payment_date TEXT
);

CREATE TABLE orders (
    invoice_number INTEGER PRIMARY KEY,
    account_number INTEGER NOT NULL, -- 0 represents a Guest order
    order_date TEXT NOT NULL,        -- ISO-8601 order/target fulfillment date
    order_status TEXT NOT NULL DEFAULT 'ALLOCATED', -- 'ALLOCATED', 'SHIPPED', or 'CANCELLED'
    shipped_date TEXT,               -- ISO-8601 date of Hard Fulfillment (NULL until shipped)
    FOREIGN KEY (account_number) REFERENCES customers(account_number)
);

CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY,
    invoice_number INTEGER,
    product_id INTEGER,
    quantity REAL,
    price_at_sale REAL,              -- Permanently locked selling price per unit
    cost_at_sale REAL DEFAULT 0.0    -- Permanently locked fully landed cost (base_cost + avg_freight_cost)
);

CREATE TABLE payments (
    payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_number INTEGER,
    payment_amount REAL,
    payment_date TEXT
);

-- -----------------------------------------------------------------------------
-- 5. Physical Warehouse Mapping & Putaway Layer
-- Decouples physical racks/bins from catalog products and tracks spatial
-- capacities via composite RF-scannable barcodes.
-- -----------------------------------------------------------------------------
CREATE TABLE warehouse_locations (
    location_id INTEGER PRIMARY KEY AUTOINCREMENT,
    building TEXT NOT NULL,
    floor TEXT,
    room TEXT,
    aisle TEXT,
    rack TEXT,
    level TEXT,
    location_type TEXT NOT NULL,     -- e.g., 'Pick' (active pick face) or 'Storage' (bulk overstock)
    pallet_capacity INTEGER NOT NULL,
    barcode TEXT UNIQUE NOT NULL     -- Unique RF-scannable coordinate (BUILDING-FLOOR-ROOM-AISLE-RACK-LEVEL)
);

-- Junction table linking products to physical bins ("Putaway" layer)
CREATE TABLE product_locations (
    product_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    is_primary_pick BOOLEAN DEFAULT 0, -- 1 = Primary Pick slot; 0 = Overstock/Bulk bin
    max_unit_capacity INTEGER NOT NULL, -- Derived as products.units_per_pallet * warehouse_locations.pallet_capacity
    FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
    FOREIGN KEY (location_id) REFERENCES warehouse_locations(location_id) ON DELETE CASCADE,
    PRIMARY KEY (product_id, location_id)
);
