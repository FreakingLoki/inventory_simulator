# Building Products Quote Generator

A tool for generating quotes for construction jobs with fictitious pricing and recommended add-ons based on a fictitious
warehouse environment with incoming and outgoing orders.

## Project Motivation

### The Inspiration
A simple calculator often isn't enough for generating a quote for certain products supplied by the building products
company I currently work for. A siding job (the original inspiration) may require a multitude of accessories depending
on the structure being sided. Door, window, and gable vent openings have an effect on the overall amount of required
material and accessories (such as J-Channel, Finish Trim, etc.) that goes beyond a simple ratio.

### The Goal
The ultimate goal for this project is to provide a tool for calculating the required materials for any siding, roofing,
insulation, or sheetrock project. The final quote generation step will recommend add-ons for each job that complement
the main "hero" product with the aim to generate additional sales for the company.

Additionally, this application will provide data analysis of fictionalized sales records, product trends, and other
metrics so that users have access to the best information for decision-making for the business.

## Key Features

### Accessory Mapping
The accessories that match up with a specific hero product category are automatically added to a quote if that quote is
for a hero product. For example, an order of 15 square (a square being 100 square feet) of a specific type of siding
requires a specific amount of J-channel to finish the top edge of the wall, with more to go around openings in the wall
such as doors and windows. Other accessories are added to the quote depending on other information gathered from the
customer by the user.

### Color Matching
Depending on the type of hero product category, the accessories can vary in color, either matching, or contrasting, or
not being applicable (in insulation and sheetrock). The quote generator has appropriate options for the user depending
on which product category they are generating a quote for.

### Smart Inventory Alerts
The quote generator warns users of inventory shortages and displays expected restock ETAs whenever a quote exceeds
unallocated available stock (`quantity_on_hand - quantity_allocated`). Alerts automatically refresh as quantities are
adjusted inside `modify_quote()`.

### Fully Normalized Relational Database Backend
The application runs on a robust, Third Normal Form (3NF) normalized SQLite database. This architecture cleanly
separates static product catalog descriptions from active warehouse logistics (inventory on hand, incoming shipments)
and historical transactions. By utilizing standard SQL `JOIN` queries, the application retrieves dynamic layouts rapidly
without risking data redundancy or update anomalies.

### Precision Quoting & Multi-Line Order Cart
The quoting and order-entry engine decouples category-specific estimation from core invoice logic so distributors can
sell standalone SKUs (e.g., spray foam, corrugated roofing, specialty trim) and full estimated job packages on the same
invoice:
- **Multi-Line Order Cart (`orders.py`, `quotes.py`):** Combine any mix of standalone SKUs and kit/site-estimated
packages in one cart with automatic duplicate-SKU merging, live line-item editing/removal, and cart-wide
Available-To-Promise (ATP) stock alerts.
- **Four Calculation Modes per Package:** Standard (database-driven BOM ratios), Site-Specific (pluggable geometry
estimators), Custom (manual accessory counts), and Skip (main item only).
- **Pluggable Estimator Registry (`estimators.py`):** Uses a Strategy + Registry pattern (`BaseEstimator`) separating
pure estimation math from CLI input collection so new categories can plug in without modifying `quotes.py`.
- **Persistent Kit / BOM Rule Management:** Accessory ratios (`requirements`) and sub-type matching policies (`rules`)
are persisted in SQLite (seeded once from `data/` CSVs when empty) and editable inside **Inventory Management → Option 13**.

### Inventory Seeding and Randomization
All synthetic dataset generators and warehouse layout utilities live in the `seeding/` package (`seed_inventory.py`,
`randomize_inventory.py`, `generate_warehouse.py`, and `mass_putaway.py`), with CSV datasets and operational rulebooks
organized under `data/`. You can run `python seeding/create_fictional_data.py` to interactively rebuild the entire
simulated warehouse environment (CSVs, 3NF SQLite database, physical bin grid, and initial putaway) or run individual
steps on demand.

### Order History
When a user generates a quote for a customer, they can modify hero/accessory quantities (`modify_quote()`), discard the
quote, or submit it as an allocated order. Submitted orders securely map relational ties between the customer ledger and
the purchased items. Because historical invoices lock in the "price at point-of-sale," changing catalog prices in the
future will not retroactively alter past financial records. Submitting an order soft-allocates `quantity_allocated` to
prevent double-selling, while physical `quantity_on_hand` is deducted upon truck loading in `fulfillment.py`.

### Tracking Fully Landed Cost
The system calculates and permanently locks in the "Fully Landed Cost" of an item at the exact moment of sale. The
`receive_po()` workflow captures outside carrier freight costs when a truck arrives and updates the item's moving
average cost. When a quote is finalized, the base material cost plus the current freight cost is saved directly to the
invoice, ensuring that future freight cost increases do not artificially shrink historical gross profit reports.

### Inventory Control & Product Catalog CRUD
The application includes a comprehensive suite of inventory and catalog management tools:
- **Product Management:** Inventory specialists can Create, Read, Update (details, pricing, and wholesale base cost),
and Delete products from the catalog directly via the terminal (with referential safeguards blocking deletion of items
with historical invoices, and cascading cleanup across inventory and warehouse bin mappings).
- **Logistics:** Users can check quick on-hand/allocated/available stock and restock ETAs, process incoming shipments
(including partial deliveries), and perform physical cycle counts to manually adjust inventory discrepancies.

### Warehouse Mapping & Putaway Tools
Physical warehouse infrastructure is decoupled from the product catalog via dedicated facility mapping tables:
- **Facility Layout CRUD & Directory:** Users can create, inspect, update, decommission, and search physical bin
locations (filtering occupied bins, empty Pick/Storage slots, or specific aisles/zones) identified by unique
RF-scannable barcodes (`BUILDING-FLOOR-ROOM-AISLE-RACK-LEVEL`).
- **Putaway & Capacity Tracking:** Products are mapped to bins with dynamically calculated `max_unit_capacity`
(`units_per_pallet * pallet_capacity`), enforced single primary pick slots per SKU, and automatic capacity
recalculation whenever either a product's pallet multiplier or a bin's pallet capacity changes.
- **Catalog Integration & Batch Utilities:** Product lookups (`view_product()`) display live Primary Pick and Overstock
bin assignments, new products can be slotted immediately upon creation, and `seeding/generate_warehouse.py` /
`seeding/mass_putaway.py` (orchestrated via `seeding/create_fictional_data.py`) provide bulk layout generation and
initial slotting.

### Order Allocation vs. Fulfillment (Shipping & Pick Tickets)
To keep system inventory aligned with physical warehouse floor space, orders are split into two distinct stages:
- **Soft Allocation (`orders.py`):** Submitting a quote validates Available-To-Promise (ATP) stock
(`(on_hand - allocated) + incoming`), logs the order as `ALLOCATED`, and increments `quantity_allocated` without
prematurely deducting physical stock or mutating incoming PO counts.
- **Geographically Sorted Pick Tickets (`fulfillment.py`):** Warehouse selectors can view the open allocation queue
(`READY TO SHIP` vs. `AWAITING STOCK`) and generate Pick Tickets sorted by `building -> floor -> room -> aisle -> rack -> level`
from `warehouse_locations`.
- **Hard Fulfillment & Cancellation (`fulfillment.py`):** Shipping an order atomically verifies physical `quantity_on_hand`,
deducts floor stock, releases `quantity_allocated`, and records `order_status = 'SHIPPED'` with `shipped_date`. Unshipped
allocations can also be cancelled cleanly, releasing reserved stock and refunding the customer's unpaid balance.

### Purchase Orders & Replenishment
To close the inbound supply-chain loop alongside outbound order allocations, `purchasing.py` manages vendor Purchase
Orders and threshold-driven restocking:
- **Reorder Points & Replenishment Report:** Each SKU tracks a configurable `reorder_point` in `inventory_status`. The
replenishment report flags `BACKORDERED`, `OUT OF STOCK`, and `LOW STOCK` items based on inventory position
(`(on_hand - allocated) + incoming`) and calculates target suggested reorder quantities.
- **Brand-Grouped Auto-POs & Manual Creation:** Staff can automatically generate consolidated vendor POs per brand for
all flagged low-stock SKUs in a single flow, or construct manual vendor Purchase Orders with custom ETAs and unit costs.
- **PO-Backed Dock Receiving & FIFO Sync:** Receipts against open or partial POs update `po_items.quantity_received`,
track cumulative shipment freight bills, update moving-average landed freight cost, transition PO statuses
(`OPEN` -> `PARTIAL` -> `RECEIVED`), and automatically recalculate `inventory_status.quantity_incoming` and the earliest
`expected_restock_date`. SKU-level receiving in `logistics.py` allocates incoming units FIFO across open PO lines, and
unreceived `OPEN` POs can be cancelled cleanly with pipeline synchronization.

### Inventory Audit Ledger & Cycle Count Books
To guarantee end-to-end physical accountability across warehouse operations, `auditing.py` provides an immutable stock
movement ledger alongside persisted Cycle Count Books:
- **Immutable Transaction Ledger (`inventory_transactions`):** Automatically records every physical stock mutation across
`INITIAL_STOCK` (new catalog creation), `PO_RECEIVE` (vendor dock receiving), `ORDER_SHIP` (Hard Fulfillment),
`CYCLE_COUNT` (manual single-SKU reconciliation), and `BOOK_COUNT` (Cycle Count Book adjustments), storing signed deltas,
before/after counts, reference IDs, and timestamps.
- **Cycle Count Books (`cycle_count_books` & `cycle_count_items`):** Supports generating persistent count sheets via
**Random Sample**, **Zone / Aisle Sweep** (building/aisle filters), or **ABC Velocity** (Pareto revenue ranking ignoring
cancelled orders), automatically ordered geographically by primary warehouse bin (`warehouse_locations`).
- **Blind Count Mode & Shrinkage Reporting:** Newly generated books default to **Blind Count** mode (masking expected
system quantities on open sheets and during floor execution, with an optional visible toggle). Execution supports pausing
mid-book (`q`) and resuming safely, computes count accuracy % and landed dollar shrinkage/surplus, and warns when
physical stock drops below active soft allocations.

### Business Analysis & KPI Dashboard
To surface insights across sales, landed cost, warehouse health, receivables, purchasing, and physical audits,
`analytics.py` separates a **pure JSON-serializable Service Layer** (zero `print()`/`input()`, ready to mount directly
behind a future REST/web API) from thin CLI reporting wrappers:
- **Executive KPI Scorecard:** Cross-domain snapshot covering order totals, revenue, landed COGS, gross profit, margin %,
order fill rate, average ship lead time, inventory valuation, AR/credit utilization, PO freight ratios, and cycle-count
accuracy.
- **Gross Profit Margins & Monthly Trends:** Breakdowns by Category, Brand, SKU, or Customer (excluding `CANCELLED`
orders) plus chronological `YYYY-MM` revenue and profit rollups with optional date filters.
- **Inventory Valuation, AR Aging & CSV Export:** Landed asset valuation (`base_cost + avg_freight_cost`), top movers,
dead stock, backorder exposure, AR credit-risk aging buckets (`CURRENT`, `0-30d`, `31-60d`, `61-90d`, `90+d`,
`NO PAYMENT`), vendor PO freight summaries, and UTF-8 CSV export to `reports/`.

### Role-Based Access Control (RBAC) & Operator Attribution
To protect sensitive financial, purchasing, and inventory controls across multi-role warehouse teams, `auth.py` enforces
role-scoped access and operator attribution across the entire application:
- **Salted Password Security (`users` table):** Credentials are stored using stdlib `hashlib.pbkdf2_hmac('sha256', ...)`
with random 16-byte per-user salts and constant-time `hmac.compare_digest` verification. No password hashes are ever
returned by service-layer functions.
- **Eleven Built-in Roles (Department Managers + Staff):**
  - `ADMIN`: Unrestricted wildcard access to every module, KPI, pricing control, and User & Role Management.
  - `SALES` / `SALES_MANAGER`: Quotes, orders, customers, CRM profiles; managers unlock **pricing updates**, **Sales KPIs**, **tokenized payment vault writes**, and **password resets for `SALES` staff**.
  - `CUSTOMER_SERVICE` / `CUSTOMER_SERVICE_MANAGER`: Dedicated 360° CRM profiles, delivery/billing addresses, tokenized payment vault management, orders, and quotes; managers unlock **Sales KPIs**, **Expense PO approvals**, and **password resets for `CUSTOMER_SERVICE` staff**.
  - `SELECTOR` / `FULFILLMENT_MANAGER`: Fulfillment & pick tickets; managers unlock **CRM read access**, **Warehouse Capacity KPIs**, and **password resets for `SELECTOR` staff**.
  - `INVENTORY_CONTROL` / `INVENTORY_MANAGER`: Catalog, logistics, bins, purchasing, auditing; managers unlock **pricing updates**, **Auditing & Warehouse KPIs**, and **password resets for `INVENTORY_CONTROL` staff**.
  - `FINANCE` / `FINANCE_MANAGER`: AR payments, credit limits, order history; managers unlock **pricing updates**, **Executive Dashboard / AR / Sales KPIs**, and **password resets for `FINANCE` staff**.
- **Self-Service & Team Password Controls:** Every user can change their own password in **My Account** (verifying current password); managers can reset passwords only for staff in their own department.
- **Bootstrap Admin & Safeguards:** First startup seeds a default `ADMIN` account (`admin` / `admin123` — change password
via **Main Menu → 11: Manage Users & Roles** or the Web UI **Users & Roles** tab). Last-active-Admin safeguards prevent
accidentally demoting or deactivating the final administrator account.
- **Operator Attribution:** Authenticated usernames are automatically stamped onto `orders.created_by`,
`payments.recorded_by`, `purchase_orders.created_by`, `inventory_transactions.performed_by`, and
`cycle_count_books.created_by`. Users can switch accounts anytime via **Main Menu → 90: Switch User / Log Out**.

### Web Application UI & REST API
The entire WMS engine is exposed through a **FastAPI** backend (`web/`) and a self-contained single-page web dashboard
(`web/static/`, zero npm build step or external CDN dependencies):
- **Pure JSON-Serializable Service Layer:** Core modules (`catalog.py`, `customers.py`, `warehouse.py`, `logistics.py`,
`quotes.py`, `orders.py`, `purchasing.py`, `auditing.py`, `analytics.py`, `auth.py`) provide UI-agnostic service
functions reused identically by both the CLI and REST API.
- **Stateless Bearer-Token Auth & RBAC (`web/auth_tokens.py`):** HMAC-SHA256 signed tokens validated against the live
`users` table on every request so deactivated accounts and role changes take effect immediately. Server-side blind
count masking prevents uncounted `OPEN` blind audit books from leaking `live_on_hand` / `expected_qty` over HTTP.
- **11 Interactive Web Views:** Executive KPI Dashboard (period tabs: `All / Daily / Weekly / Monthly / Quarterly / FY / YoY`,
inline SVG charts & CSV downloads), Multi-Line Quote & Cart Builder (type-to-search SKU/customer comboboxes, dynamic
UOM selector flagging disallowed units, job-site delivery address picker, all 4 modes including Mode 3 Custom Accessories
& dynamic Mode 2 site estimators), Order History (invoice/customer search & Sales Manager KPIs), Fulfillment & Pick Tickets
(with delivery address & contact snapshots), Catalog & Kit/BOM Rules (with manager-gated pricing, multi-supplier matrices,
and plain-English BOM guide), Purchasing (Multi-Supplier sourcing, Manual & Auto Inventory POs, Non-Inventory / Expense PO
approval & AP workflow, ROP updates & Dock Receiving), Warehouse Bins (live search, Putaway & Post-Receiving PO Capacity
Projection with `>100%` overflow alerts), Auditing (Manager-gated period KPIs, Blind Cycle Count Books & stock ledger),
Customers & AR (search/risk filters, Payment History with masked method summaries & Finance Manager KPIs), **Customer
Service** (360° CRM profiles, delivery/billing addresses, PCI/NACHA-safe tokenized payment vault & activity history), and
Users & Roles / Team & Account (self-service password changes & manager team resets).
- **Database Change Audit Trail (`audit_logs`) & Mandatory Stock Adjustment Reasons:** Every mutation across
  **inventory**, **pricing**, **products**, **customers/CRM/credit limits**, and **users/roles/passwords** logs an
  immutable `old → new` JSON diff stamped with operator username and role (passwords/secrets automatically redacted).
  Manual on-hand stock adjustments require a reason (≥ 3 chars), and the **Change Audit Log** tab is restricted to
  Department Managers and `ADMIN` (`CHANGE_LOG_VIEW`).
- **On-Hover Column & KPI Tooltips:** Accessible, theme-aware `?` tooltips explain domain abbreviations and formulas
  (e.g., `Pos / ROP`, `Landed Cost`, `Suggest`, `Urgency`, `Rec / Ord`, `AP`, `Utilization`, `Processor Token`) across
  every web table and KPI card.
- **Display Themes & Color Vision Accessibility:** Per-user **Light**, **Dark**, and **High-Contrast** (WCAG AAA)
themes composable with **Deuteranopia**, **Protanopia**, **Tritanopia**, and **Achromatopsia** palettes, reinforced
with non-hue border patterns and hatched SVG chart bars, persisted in SQLite (`PATCH /api/auth/preferences`).
- **Interactive API Docs & Desktop Launcher:** Auto-generated Swagger UI at `/docs` once launched with `python run_web.py`
or by double-clicking `launch_web.bat` (or the Desktop shortcut).

## Technical Architecture

### The Stack
Python 3.10+ using the standard library (`sqlite3`, `csv`, `abc`, `datetime`, `hmac`, `hashlib`) with a lean
5-package `requirements.txt` (`fastapi`, `uvicorn`, `httpx`, `pytest`, `pytest-cov`) — zero `pandas` or `numpy`
dependencies in runtime or seeding scripts.

### Data Model
The project relies on a 3NF relational layout with 23 core operational tables (+ 2 persistent rulebook tables):
- **Lookup Tables (`brands`, `categories`, `sub_categories`):** Independent structures defining hierarchies so
categories can exist without products.
- **`products`:** The core catalog containing static descriptions (`id`, `brand_id`, `sub_category_id`, `name`,
`sub_type`, `unit`, `unit_price`, `base_cost`, `avg_freight_cost`, `units_per_pallet`).
- **`inventory_status`:** The logistical layer tracking fluid data independently (`product_id`, `quantity_on_hand`,
`quantity_allocated`, `quantity_incoming`, `expected_restock_date`, `reorder_point`).
- **`customers`, `customer_addresses`, `customer_payment_methods` & `payments`:** Client CRM profiles (contact,
phone/fax/email, billing terms, notes), multiple billing & delivery addresses with default flags, strictly tokenized
payment method placeholders (opaque processor tokens + 4-digit last4 masks only), active credit/balance ledgers, and
immutable payment transaction records storing masked method summaries.
- **`orders` & `order_items`:** Transactional headers (`invoice_number`, `account_number`, `order_date`, `order_status`,
`shipped_date`) and specific line items tracking historical point-of-sale prices and locked-in landed costs.
- **`warehouse_locations` & `product_locations`:** The physical facility grid (buildings, floors, rooms, aisles, racks,
levels, pallet capacities, and unique barcodes) and the "Putaway" junction table mapping products to Primary Pick and
Overstock bins with calculated unit capacities.
- **`purchase_orders` & `po_items`:** Vendor purchase order headers (`po_number`, `brand_id`, `order_date`,
`expected_delivery_date`, `status`, `total_freight_cost`, `received_date`) and line-level receipt tracking serving as
the relational source of truth for inbound stock and ETAs.
- **`product_vendors`:** Multi-supplier sourcing junction table mapping catalog SKUs to one or more approved brands
with vendor-specific SKU codes, negotiated costs, lead times, and preferred-supplier flags driving replenishment routing.
- **`expense_purchase_orders` & `expense_po_items`:** Non-inventory / supplies POs (`PENDING_APPROVAL` → `APPROVED` →
`RECEIVED`/`OPEN_AP` → `PAID`) decoupled from merchandise inventory so consumables never alter sellable stock or bin capacity.
- **`inventory_transactions`, `cycle_count_books`, `cycle_count_items` & `audit_logs`:** The immutable stock movement
ledger, persisted multi-SKU Cycle Count Books (strategy, blind mode, shrinkage snapshots), and management-only database
change audit trail capturing field-level `old → new` diffs, operators, roles, and mandatory stock adjustment reasons.
- **`users`:** Salted PBKDF2-HMAC-SHA256 user credentials, active flags, and RBAC roles (`ADMIN`, `SALES`, `SELECTOR`,
`INVENTORY_CONTROL`, `FINANCE`) linked to operator attribution columns (`created_by`, `recorded_by`, `performed_by`).

The `data/requirements.csv` and `data/category_rules.csv` serve as initial seed rulebooks for the persistent SQLite
`requirements` and `rules` tables (seeded only when empty so custom Kit/BOM rules survive restarts).

### Environment Safety
All runtime modules open SQLite connections through `database.get_connection()`, which anchors the database path to the
project root and enables `PRAGMA foreign_keys = ON` on every connection. Before launching the menu loop, `check_setup()`
verifies Python runtime compatibility (`>= 3.10`), reports virtual environment status, confirms required operational
CSV rulebooks (`data/requirements.csv` and `data/category_rules.csv`) exist, checks that all 25 core 3NF and rulebook
tables plus their required columns are present via `PRAGMA table_info`, and runs `PRAGMA integrity_check` and
`PRAGMA foreign_key_check`. If any structural or referential problem is detected, `check_setup()` returns `False` so the
application exits safely after warning the user.

### Automated Testing
The application employs a comprehensive unit and API integration testing suite built with `pytest` (**185 passing tests
achieving 96% statement coverage** across all **15 core modules + `web/`**, with `.coveragerc` excluding the standard
`if __name__ == "__main__":` CLI guard). To protect the integrity of live data, tests route calls from
`database.get_connection()` through an isolated, in-memory SQLite database initialized via a shared `conftest.py`
fixture (alongside `tmp_path` isolation for database bootstrap and environment integrity tests). This ensures complex
business logic—including push order date constraints, landed cost calculations, catalog CRUD safeguards, and warehouse
bin capacity synchronization—remains stable as new features are added.

## Challenges and Solutions

### Database Normalization Migration
Initially, the project relied heavily on the `pandas` library to load, read, and write entirely from flat `.csv` files.
This led to immediate structural issues: if a product price changed, previous order histories would break, and tracking
inventory dynamically proved dangerous due to transitive dependencies.

I successfully designed a fully 3NF normalized schema and wrote a custom ETL (Extract, Transform, Load) script
(`migrate.py`) to safely parse the legacy flat data, establish unique primary/foreign key relationships, and construct
a robust SQLite database. The application was then refactored to execute native SQL queries rather than in-memory
dataframe manipulations, drastically improving transaction safety and performance.

### Scalability
Adding a new product line has been planned for. Thanks to the normalized database design, a new brand or category can be
initialized independently in the system, and new products instantly hook into existing validation rules without breaking
historical inventory structures.

### The 'Hyphen' Bug
Early in developing the application, when I named the columns, I habitually hyphenated sub-categories instead of using
an underscore. This led to an issue where the SQL query tried to subtract the value of a column named `sub` from the
value of a column named `category`. I quickly pivoted to standard `snake_case` styling (`sub_category`) to ensure
universal code friendliness.

### The 'color' Category Expansion
While constructing the Siding category, I included a `color` column, as vinyl siding costs often scale with darker
pigments. However, as I expanded into Sheetrock and Insulation, "color" became entirely irrelevant compared to "R-Value"
or "Thickness". I realized my schema was too rigid. I refactored the database architecture, pivoting the `color` column
into a broader `sub_type` attribute. This allowed all product categories to logically utilize the modifier column
without forcing attributes that didn't make sense.

### The Separation of Concerns Update
After adding receiving tools and inventory control tools, I started having trouble keeping track of where each function
lived in the growing `main.py` file. To address this, I separated each function into dedicated domain modules which only
contain functions and classes related to their concerns, and further modularized inventory operations by domain:
- `database.py`: Centralizes SQLite connections (`get_connection()`) with foreign-key enforcement alongside database initialization and deep integrity checks.
- `customers.py`: Handles customer lookups, account directory, credit checks/limit updates, payment recording, and payment history.
- `catalog.py`: Handles product and 3NF hierarchy (`brands`, `categories`, `sub_categories`) CRUD, pricing updates, and catalog displays.
- `logistics.py`: Handles stock/allocation/restock queries, PO receiving, and physical cycle counts.
- `inventory_control.py`: Interactive Inventory Management menu router dispatching catalog, logistics, auditing, and Kit/BOM rule management workflows.
- `auditing.py`: Records immutable `inventory_transactions` audit entries and manages persisted Random/Zone/ABC Cycle Count Books and shrinkage summaries.
- `orders.py`: Houses the multi-line quote/order cart builder (`handle_cart_actions`), aggregated ATP feasibility checks, order submission, and historical invoice/ledger tools.
- `quotes.py`: Provides quote package generation, multi-line cart helpers, and persistent SQLite Kit/BOM and matching rule CRUD.
- `estimators.py`: Pluggable `BaseEstimator` Strategy + Registry housing UI-agnostic site-measurement estimation math for Siding, Roofing, Sheetrock, and Insulation.
- `warehouse.py`: Manages physical bin location CRUD, bin directory/search, putaway assignments, capacity synchronization, and bin removal.
- `fulfillment.py`: Handles open allocation queues, geographically sorted pick tickets, Hard Fulfillment shipping, and order cancellations.
- `purchasing.py`: Manages vendor purchase orders, reorder-point replenishment reports, brand-grouped auto-PO creation, and PO-backed dock receiving.
- `analytics.py`: Pure JSON-serializable business intelligence service layer (margins, trends, valuation, AR aging, vendor freight, audit KPIs) paired with a CLI KPI dashboard and CSV export.
- `auth.py`: Salted PBKDF2-HMAC-SHA256 authentication, 9-role RBAC permission matrix (`ADMIN` + Department Managers & Staff), self-service and manager-scoped team password controls, and session context for operator attribution.
- `web/` (`web/app.py`, `web/auth_tokens.py`, `web/schemas.py`, `web/static/`) & `run_web.py`: FastAPI REST API, stateless HMAC-SHA256 bearer-token RBAC, server-side blind count masking, CSV streaming exports, and a self-contained single-page web application with zero external build step.

This modular approach significantly improves both readability and maintainability.

### Keeping Derived Warehouse Capacities Synchronized
When `product_locations` was introduced, each bin's `max_unit_capacity` was computed as a derived value
(`units_per_pallet * pallet_capacity`) from two independent tables edited in two separate modules (`inventory.py` and
`warehouse.py`). Whenever a user updated a product's pallet multiplier or resized a rack's pallet capacity, previously
mapped bins retained stale unit limits. I resolved this by adding cross-table recalculation directly inside both
`inventory.update_product()` and `warehouse.update_location()`, enforcing a single Primary Pick bin per SKU, and adding
`remove_product_from_bin()` so occupied racks can be cleanly unassigned before decommissioning.

### Schema Drift & The Category-Blind Migration Bug
During a full codebase and database audit, two subtle data-integrity bugs surfaced: first, adding `units_per_pallet` to
the live SQLite database without updating `migrations/schema.sql` and `tests/conftest.py` caused fresh database builds
and catalog tests to fall out of sync; second, `migrations/migrate.py` looked up `sub_category_id` by name alone without
scoping by `category_id`, which accidentally mapped every `Hero` product across Siding, Roofing, and Insulation onto
`Sheetrock > Hero`. I fixed the migration query scoping, added an idempotent `ensure_schema_updates()` upgrade check at
application startup (`database.py`), and locked these behaviors down with automated regression tests.

### The Soft Allocation vs. Hard Fulfillment Architecture
In earlier versions of the simulator, submitting an order immediately deducted `quantity_on_hand` and even decremented
`quantity_incoming` for backordered items. That created a real-world timing discrepancy—making warehouse space look empty
while pallets were still sitting on the floor—and made cancelling or auditing backordered shipments error-prone. Splitting
the lifecycle into **Soft Allocation** (`quantity_allocated` + Available-To-Promise checks of `(on_hand - allocated) + incoming`
in `orders.py` and `quotes.py`) and **Hard Fulfillment** (verifying physical stock, printing bin-sorted pick tickets,
and deducting `quantity_on_hand` only at truck loading in `fulfillment.py`) keeps physical floor counts accurate and makes
order cancellations completely reversible.

### Decoupling Legacy CLI Modules into a Shared Web & Terminal Service Layer
As the application moved toward a browser interface, modules such as `catalog.py`, `customers.py`, `warehouse.py`,
`logistics.py`, `quotes.py`, and `orders.py` still mixed `input()` prompts and `print()` output directly inside SQL
transactions. Duplicating queries inside FastAPI routes would have created immediate drift between the CLI and web app.
Instead, I extracted pure, JSON-serializable service functions with explicit actor parameters (`created_by`, `performed_by`,
`recorded_by`) across every core module while leaving existing CLI menus as thin wrappers—preserving 100% backward
compatibility across all 185 automated tests.

### Server-Side RBAC, Token Revocation & Blind Count Masking Over HTTP
Moving an internal WMS to a REST API introduces risks that do not exist in a single-user terminal session. Deactivated
employees should not retain access until a token expires, managers should never reset passwords outside their own
department, and warehouse counters must not inspect browser DevTools to peek at expected quantities during blind cycle
counts. I addressed these with HMAC-SHA256 bearer tokens (`web/auth_tokens.py`) re-validated against the live `users`
table on every request, department-scoped permission guards (`PRICING_MANAGE`, `SALES_KPI`, `FINANCE_KPI`,
`AUDITING_KPI`, `WAREHOUSE_KPI`, `TEAM_PASSWORD_RESET`), and server-side scrubbing of `live_on_hand` and `expected_qty`
to `null` on uncounted `OPEN` blind audit books.

### Horizon-Aware Warehouse Capacity Projection Without Double-Counting
Projecting warehouse utilization after incoming Purchase Orders required reconciling relational `po_items` rows
(which carry explicit `expected_delivery_date` values) alongside legacy scalar `inventory_status.quantity_incoming`
records without double-counting stock arriving on the same SKU. By identifying PO-tracked SKUs first and scoping open
PO remainders to **Next Day**, **Next Week**, **Next Month**, or **All Incoming** cutoffs, managers get accurate
post-receiving bin and pallet utilization—explicitly allowing projections past 100% to surface overflow risks before
trucks arrive at the dock.

### Decoupling Non-Inventory Expense POs & Multi-Supplier Sourcing
Building-products warehouses buy both sellable stock and operational consumables (stretch wrap, wooden pallets, thermal
labels, PPE, office toner). Mixing consumables into `purchase_orders` would pollute sellable inventory valuation,
distort bin capacity projections, and allow unapproved supply spend. Separating `expense_purchase_orders` /
`expense_po_items` (with role-gated approval and AP payment states) keeps merchandise accounting pure, while the
`product_vendors` junction table lets a single SKU carry multiple approved suppliers with negotiated costs and lead
times that feed directly into Manual and Auto-PO replenishment routing.

### PCI/NACHA Tokenized Payment Vaults & Immutable Delivery Snapshots
Supporting customer-service billing and multi-site job delivery introduces two classic data-integrity and security
risks: storing raw credit card/ACH numbers inside an internal WMS database creates severe breach liability, and editing
a customer's delivery address retroactively must never alter old invoices or warehouse pick tickets. I addressed both
by rejecting raw PAN/account numbers (8+ consecutive digits or non-4-digit masks) at both the service and API layers in
favor of opaque `tok_cc_...` / `tok_ach_...` processor tokens (`customer_payment_methods`), and by snapshotting
`ship_to_address` directly onto `orders` (and `payment_method_summary` onto `payments`) at transaction time.

## Planned Future Features

### Dynamic Category Estimator Builder
A UI-driven formula builder layered on top of `estimators.py`'s Strategy + Registry pattern so managers can add, edit,
and remove category-specific site calculators dynamically whenever product categories are added or retired—without code changes.

### Advanced WMS Data Analysis & Forecasting
Expanding beyond SQL-based descriptive KPIs into statistical & predictive analytics (introducing numerical libraries
such as `numpy`, `scipy`, or `statsmodels` purposefully when implemented):
- **ABC-XYZ Inventory Classification:** Combining Pareto revenue impact (ABC) with demand volatility ($\text{CV} = \sigma/\mu$, XYZ) to guide stocking and slotting policies.
- **Statistical Safety Stock & Dynamic Reorder Points:** Computing ROPs from real demand variance and observed PO supplier lead-time variance to replace static thresholds.
- **EOQ, GMROI & Dead-Stock Aging:** Recommending optimal purchase batch sizes and surfacing cash/bin space trapped in slow-moving inventory.
- **Seasonal Demand Forecasting & Long-Range Capacity Prediction:** Time-series forecasting (e.g., Holt-Winters exponential smoothing) combined with inbound PO schedules to project bin utilization beyond the current 1-day / 7-day / 30-day windows.
- **Shrinkage & Margin Anomaly Detection:** Flagging abnormal cycle-count variances, freight-cost spikes, and margin leaks via rolling Z-score/IQR checks.
- **Market-Basket & Slotting Optimization:** Mining `order_items` co-occurrences to suggest Kits/BOMs and adjacent bin slotting that cuts picker travel time.

### Enterprise Data Security, Encryption, IT Backups & Password Lifecycle
Zero-cost, portfolio-ready production security architecture keeping local SQLite as the quick-start default while
supporting enterprise hardening: an optional local **Docker Compose** stack pairing the FastAPI app with **PostgreSQL**
and **TLS** (eliminating direct office-PC access to a raw database file), application-layer **AES-256-GCM envelope
encryption** for sensitive PII fields via environment-managed keys, IT-managed automated encrypted backup & restore
pipelines, and realistic employee password expiry / reset cycles backed by IT/Manager-editable employee email and phone
profiles.

### Commercial & Portfolio Polish
Soft-delete (`is_active`) archiving for products and customers, automated GitHub Actions CI, and configurable company
profiles, tax rules, and discount tiers.

## How to Run

**Prerequisite:** Python 3.10+

### Installation

1. **Clone the Repository**
   ```bash
   git clone https://github.com/FreakingLoki/inventory_simulator.git
   cd inventory_simulator
   ```

2. **Create and Activate a Virtual Environment**
   ```bash
   python -m venv .venv
   ```
   - **Windows (PowerShell):**
     ```powershell
     .\.venv\Scripts\Activate.ps1
     ```
   - **Windows (Command Prompt):**
     ```bat
     .\.venv\Scripts\activate.bat
     ```
   - **macOS / Linux:**
     ```bash
     source .venv/bin/activate
     ```

3. **Install Dependencies**
   ```bash
   pip install -r requirements.txt
   ```

### Launching the Web Application (Recommended)

- **From any terminal (inside the project folder):**
  ```powershell
  # Using the active virtual environment
  python run_web.py

  # Or directly on Windows without activating .venv first
  .\.venv\Scripts\python.exe run_web.py
  ```
- **Windows One-Click Launcher:** Double-click `launch_web.bat` in the project folder (automatically starts the server
  and opens your browser).
- **URLs:**
  - Web Console: `http://127.0.0.1:8000`
  - Interactive Swagger API Docs: `http://127.0.0.1:8000/docs`
- **Default Bootstrap Admin Login:** `admin` / `admin123` (change your password under **Users & Roles** after signing in).

### Optional Commands

- **Populate Multi-Period Demo Activity** (adds 8 demo manager/staff logins with password `demo1234`, customers, orders,
  POs, and audit books spanning prior year through today):
  ```bash
  python seeding/seed_demo_activity.py
  ```
- **Run the Terminal CLI:**
  ```bash
  python main.py
  ```
- **Generate or Rebuild Fictional Base Data:**
  ```bash
  python seeding/create_fictional_data.py
  ```
- **Run the Automated Test Suite:**
  ```bash
  pytest tests/
  ```