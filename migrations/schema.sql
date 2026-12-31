-- =============================================================================
-- Portfolio: WMS Simulator - 3NF Normalized SQLite Database Schema
-- =============================================================================
-- Decouples static product catalog metadata, fluid warehouse logistics,
-- customer financial ledgers, immutable historical transactions, and
-- physical warehouse bin mapping into 17 core operational + 2 rulebook tables.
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
    allowed_units TEXT,              -- Optional comma-separated list of permitted selling UOMs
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
    reorder_point INTEGER NOT NULL DEFAULT 20, -- Minimum threshold before triggering PO replenishment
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

-- Strictly tokenized payment methods (never store raw card PANs or bank account numbers)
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
    account_number INTEGER NOT NULL, -- 0 represents a Guest order
    order_date TEXT NOT NULL,        -- ISO-8601 order/target fulfillment date
    order_status TEXT NOT NULL DEFAULT 'ALLOCATED', -- 'ALLOCATED', 'SHIPPED', or 'CANCELLED'
    shipped_date TEXT,               -- ISO-8601 date of Hard Fulfillment (NULL until shipped)
    created_by TEXT DEFAULT 'system', -- Operator username who entered the order
    ship_to_address TEXT,            -- Immutable delivery address snapshot captured at checkout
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
    payment_date TEXT,
    recorded_by TEXT DEFAULT 'system', -- Operator username who recorded the payment
    payment_method_summary TEXT        -- Masked display label (e.g. 'Visa •••• 4242')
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

-- -----------------------------------------------------------------------------
-- 6. Purchasing & Replenishment Layer
-- Tracks vendor Purchase Orders (keyed to `brands`) and line-level receipt
-- progress (`OPEN` -> `PARTIAL` -> `RECEIVED` / `CANCELLED`), serving as the
-- relational source of truth for inbound stock and restock ETAs.
-- -----------------------------------------------------------------------------
CREATE TABLE purchase_orders (
    po_number INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    expected_delivery_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN', -- 'OPEN', 'PARTIAL', 'RECEIVED', or 'CANCELLED'
    total_freight_cost REAL NOT NULL DEFAULT 0.0,
    received_date TEXT,
    created_by TEXT DEFAULT 'system', -- Operator username who created the PO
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

-- Multi-supplier sourcing matrix linking catalog SKUs to one or more approved vendors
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

-- Non-inventory / expense purchase orders (office supplies, pallets, wrap, PPE, maintenance)
-- Decoupled from `purchase_orders` so consumables never affect sellable stock or bin capacity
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

-- -----------------------------------------------------------------------------
-- 7. Inventory Audit Ledger & Cycle Count Books
-- Records an immutable history of physical stock movements and persisted
-- multi-SKU cycle count sheets (Random, Zone/Aisle, or ABC velocity).
-- -----------------------------------------------------------------------------
CREATE TABLE inventory_transactions (
    transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    transaction_type TEXT NOT NULL,  -- 'PO_RECEIVE', 'ORDER_SHIP', 'CYCLE_COUNT', 'BOOK_COUNT', 'INITIAL_STOCK'
    quantity_delta INTEGER NOT NULL, -- Positive for receipts/surpluses, negative for shipments/shrinkage
    quantity_before INTEGER NOT NULL,
    quantity_after INTEGER NOT NULL,
    reference_id TEXT,               -- Optional 'PO-5001', 'INV-1001', 'BOOK-1', 'MANUAL', etc.
    notes TEXT,
    created_at TEXT NOT NULL,        -- ISO-8601 timestamp ('YYYY-MM-DD HH:MM:SS')
    performed_by TEXT DEFAULT 'system', -- Operator username responsible for the stock movement
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE cycle_count_books (
    book_id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_name TEXT NOT NULL,
    strategy TEXT NOT NULL,          -- 'RANDOM', 'ZONE', 'ABC'
    scope_filter TEXT,               -- Summary of generation scope (e.g., 'Sample 10', 'Aisle A', 'Class A')
    blind_mode INTEGER NOT NULL DEFAULT 1, -- 1 = Blind Count (hide system stock), 0 = Visible Count
    status TEXT NOT NULL DEFAULT 'OPEN',   -- 'OPEN', 'COMPLETED', 'CANCELLED'
    created_at TEXT NOT NULL,
    completed_at TEXT,
    created_by TEXT DEFAULT 'system' -- Operator username who generated the book
);

CREATE TABLE cycle_count_items (
    book_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    bin_barcode TEXT,                -- Primary pick bin (or first assigned bin) snapshot for walking order
    expected_qty INTEGER,            -- Live quantity_on_hand captured at the moment of count
    counted_qty INTEGER,             -- Physical count entered by operator (NULL until counted)
    variance INTEGER,                -- counted_qty - expected_qty
    unit_landed_cost REAL,           -- Snapshot of (base_cost + avg_freight_cost) at count time
    counted_at TEXT,
    FOREIGN KEY (book_id) REFERENCES cycle_count_books(book_id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    UNIQUE(book_id, product_id)
);

-- -----------------------------------------------------------------------------
-- 8. Configurable Kit / BOM & Matching Rulebooks
-- Persisted in SQLite so users can add/edit accessory ratios and matching
-- policies for any product category without modifying code or CSV files.
-- Seeded from `data/requirements.csv` and `data/category_rules.csv` when empty.
-- -----------------------------------------------------------------------------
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

-- -----------------------------------------------------------------------------
-- 9. Users & Role-Based Access Control (RBAC)
-- Persists salted PBKDF2-HMAC-SHA256 user credentials and assigned WMS roles.
-- -----------------------------------------------------------------------------
CREATE TABLE users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL,                  -- 'ADMIN', 'SALES', 'SELECTOR', 'INVENTORY_CONTROL', 'FINANCE'
    password_hash TEXT NOT NULL,         -- Format: '<salt_hex>:<pbkdf2_sha256_hex>'
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    theme_preference TEXT NOT NULL DEFAULT 'light',
    color_vision_mode TEXT NOT NULL DEFAULT 'default'
);

-- -----------------------------------------------------------------------------
-- 10. Database Change Audit Trail (Management Investigation Log)
-- Immutable log capturing who changed what (old -> new diffs) and why across
-- inventory, pricing, product, customer, and user records.
-- -----------------------------------------------------------------------------
CREATE TABLE audit_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_role TEXT,
    entity_type TEXT NOT NULL,           -- 'INVENTORY', 'PRICING', 'PRODUCT', 'CUSTOMER', 'USER'
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT,
    changes_json TEXT NOT NULL
);
