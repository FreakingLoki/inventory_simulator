"""
Product Catalog & Hierarchy CRUD Module.

Manages the static 3NF product catalog (`products`), independent hierarchy
lookup tables (`brands`, `categories`, `sub_categories`), catalog listing and
profile displays, pricing/cost maintenance, and referentially safeguarded
deletions (preventing removal of SKUs with historical invoices).
"""

import sqlite3
import auditing
import database
import quotes
import warehouse


def display_inventory_list(only_heroes=True):
    """
    Print a formatted catalog table of products to the terminal.

    Reconstructs normalized catalog attributes (category, brand, name, sub-type)
    via SQL JOINs across `products`, `brands`, `categories`, and `sub_categories`.

    Args:
        only_heroes (bool): When True (default), filters output to primary 'Hero'
                            products only; when False, displays the entire catalog.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Reconstruct flat catalog view from 3NF lookup tables
        query = """
            SELECT p.product_id as id, c.category_name as category, 
                   b.brand_name as brand, p.product_name as name, p.sub_type 
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
        """
        if only_heroes:
            query += " WHERE sc.sub_category_name = 'Hero'"

        cursor.execute(query)
        rows = cursor.fetchall()

        print(f"\n{'ID':<7} | {'Category':<10} | {'Brand':<15} | {'Name':<30} | {'Sub-Type'}")
        print("-" * 80)
        for row in rows:
            print(
                f"{row['id']:<7} | {row['category']:<10} | {row['brand']:<15} | {row['name']:<30} | {row['sub_type']}")
    except sqlite3.Error as e:
        print(f"Error: {e}")
    finally:
        if connection:
            connection.close()


def add_product():
    """
    Interactively create a new product and initialize its inventory status record.

    Walks through the 3NF hierarchy (Brand -> Category -> Sub-Category),
    dynamically diverting to `add_brand()`, `add_category()`, or
    `add_sub_category()` if any parent lookup entity does not yet exist.
    Collects product details (including `units_per_pallet` for warehouse
    capacity calculations), assigns the next sequential `product_id`,
    atomically inserts into both `products` and `inventory_status`, and
    optionally hands off to `warehouse.assign_product_to_bin()`.
    """
    print("\n--- Add New Product ---")
    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # 1. Brand Resolution (case-insensitive lookup; create dynamically if missing)
        brand_name = input("Enter Brand Name to search: ").strip()
        cursor.execute("SELECT brand_id FROM brands WHERE LOWER(brand_name) = LOWER(?)", (brand_name,))
        brand_res = cursor.fetchone()

        if brand_res:
            brand_id = brand_res[0]
            print(f"  -> Found Brand ID: {brand_id}")
        else:
            print(f"  -> Brand '{brand_name}' not found. Diverting to creation module...")
            brand_id = add_brand()
            if not brand_id:
                return

        # 2. Category Resolution (case-insensitive lookup; create dynamically if missing)
        cat_name = input("\nEnter Category Name to search (e.g. Siding, Roofing): ").strip()
        cursor.execute("SELECT category_id FROM categories WHERE LOWER(category_name) = LOWER(?)", (cat_name,))
        cat_res = cursor.fetchone()

        if cat_res:
            cat_id = cat_res[0]
            print(f"  -> Found Category ID: {cat_id}")
        else:
            print(f"  -> Category '{cat_name}' not found. Diverting to creation module...")
            cat_id = add_category()
            if not cat_id:
                return

        # 3. Sub-Category Resolution (scoped to the resolved parent category)
        sub_name = input("\nEnter Sub-Category Name to search (e.g. Hero, J-Channel): ").strip()
        cursor.execute("""
                SELECT sub_category_id FROM sub_categories 
                WHERE LOWER(sub_category_name) = LOWER(?) AND category_id = ?
            """, (sub_name, cat_id))
        sub_res = cursor.fetchone()

        if sub_res:
            sub_id = sub_res[0]
            print(f"  -> Found Sub-Category ID: {sub_id}")
        else:
            print(f"  -> Sub-Category '{sub_name}' not found under this category. Diverting to creation module...")
            sub_id = add_sub_category(cat_id)
            if not sub_id:
                return

        # 4. Product Profile & Initial Logistics Entry
        print("\n--- Enter Product Details ---")
        product_name = input("Product Name (e.g. Double-4 Siding): ").strip()
        sub_type = input("Sub-Type (e.g. Snow White, R-13, Type X): ").strip()
        unit = input("Unit of Measure (e.g. Square, PC, Bag): ").strip()

        try:
            unit_price = float(input("Unit Price: $"))
            base_cost = float(input("Base Cost (Wholesale, or Enter for 0.0): $") or 0.0)
            qty_on_hand = int(input("Initial Quantity on Hand: "))
            qty_incoming = int(input("Incoming Quantity: "))
        except ValueError:
            print("[!] Invalid numeric entry. Aborting product creation.")
            return

        # Optional pallet multiplier used by warehouse.py to calculate bin unit capacity
        try:
            units_per_pallet = int(input("Enter units per pallet (or 0 if not applicable): ") or 0)
        except ValueError:
            units_per_pallet = 0

        restock_date = input("Expected Restock Date (YYYY-MM-DD) or press Enter to skip: ").strip()
        if not restock_date:
            restock_date = None

        # 5. Generate Safe Product ID and Insert into Both Catalog & Logistics Tables
        cursor.execute("SELECT MAX(product_id) FROM products")
        max_id = cursor.fetchone()[0]
        new_product_id = (max_id + 1) if max_id else 100001

        cursor.execute("""
                INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, units_per_pallet)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (new_product_id, brand_id, sub_id, product_name, sub_type, unit, unit_price, base_cost, units_per_pallet))

        # Detached logistical tracking insert keeps live stock separate from static catalog data
        cursor.execute("""
                INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date)
                VALUES (?, ?, ?, ?)
            """, (new_product_id, qty_on_hand, qty_incoming, restock_date))

        if qty_on_hand > 0:
            auditing.log_inventory_transaction(
                cursor,
                new_product_id,
                'INITIAL_STOCK',
                qty_on_hand,
                0,
                qty_on_hand,
                reference_id="CATALOG-ADD",
                notes="Initial stock on product creation",
            )

        connection.commit()
        print(f"\n[SUCCESS] '{product_name} ({sub_type})' successfully added as Catalog ID #{new_product_id}.")

    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Transaction rolled back to prevent corruption.\n{e}")
        return
    finally:
        if connection:
            connection.close()

    # 6. Optional Putaway Handoff: allow immediate bin assignment after closing the write connection
    assign_now = input("Would you like to assign this product to a warehouse bin now? (y/n): ").strip().lower()
    if assign_now == 'y':
        warehouse.assign_product_to_bin(new_product_id)


def add_brand():
    """
    Create a new brand record in the `brands` lookup table.

    Performs a case-insensitive check to prevent duplicate brands; if the brand
    already exists, returns its existing `brand_id` so callers (such as
    `add_product()`) can continue seamlessly.

    Returns:
        int | None: Newly inserted or existing `brand_id`, or None on blank input/error.
    """
    print("\n--- Add New Brand ---")
    new_brand = input("Enter the new brand name: ").strip()

    if not new_brand:
        print("[!] Brand name cannot be empty.")
        return None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Check if the brand already exists (case-insensitive)
        cursor.execute("SELECT brand_id, brand_name FROM brands WHERE LOWER(brand_name) = LOWER(?)", (new_brand,))
        existing = cursor.fetchone()

        if existing:
            print(f"[!] The brand '{existing[1]}' already exists (ID: {existing[0]}).")
            return existing[0]

        # Insert the new brand
        cursor.execute("INSERT INTO brands (brand_name) VALUES (?)", (new_brand,))
        connection.commit()

        # Grab the auto-incremented ID to pass back to the product creation flow
        new_brand_id = cursor.lastrowid
        print(f"[SUCCESS] Brand '{new_brand}' added successfully with ID #{new_brand_id}.")
        return new_brand_id

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def add_category():
    """
    Create a new top-level product category in the `categories` lookup table.

    Prevents case-insensitive duplicates by returning the existing `category_id`
    if a matching category is already present.

    Returns:
        int | None: Newly inserted or existing `category_id`, or None on blank input/error.
    """
    print("\n--- Add New Category ---")
    new_cat = input("Enter the category name (e.g., Siding, Roofing): ").strip()

    if not new_cat:
        print("[!] Category name cannot be empty.")
        return None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Prevent duplicate category names regardless of casing
        cursor.execute("SELECT category_id, category_name FROM categories WHERE LOWER(category_name) = LOWER(?)",
                       (new_cat,))
        existing = cursor.fetchone()

        if existing:
            print(f"[!] Category '{existing[1]}' already exists (ID: {existing[0]}).")
            return existing[0]

        cursor.execute("INSERT INTO categories (category_name) VALUES (?)", (new_cat,))
        connection.commit()

        new_cat_id = cursor.lastrowid
        print(f"[SUCCESS] Category '{new_cat}' added with ID #{new_cat_id}.")
        return new_cat_id

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def add_sub_category(category_id):
    """
    Create a new sub-category under a specified parent category.

    Enforces uniqueness within the parent category (`category_id`), returning
    the existing `sub_category_id` if already defined.

    Args:
        category_id (int): Foreign key ID of the parent category.

    Returns:
        int | None: Newly inserted or existing `sub_category_id`, or None on blank input/error.
    """
    print("\n--- Add New Sub-Category ---")
    new_sub = input("Enter the sub-category name (e.g., Hero, J-Channel): ").strip()

    if not new_sub:
        print("[!] Sub-category name cannot be empty.")
        return None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Check if this exact sub-category already exists underneath this specific parent category
        cursor.execute("""
            SELECT sub_category_id, sub_category_name 
            FROM sub_categories 
            WHERE LOWER(sub_category_name) = LOWER(?) AND category_id = ?
        """, (new_sub, category_id))
        existing = cursor.fetchone()

        if existing:
            print(f"[!] Sub-Category '{existing[1]}' already exists for this category (ID: {existing[0]}).")
            return existing[0]

        cursor.execute("INSERT INTO sub_categories (category_id, sub_category_name) VALUES (?, ?)",
                       (category_id, new_sub))
        connection.commit()

        new_sub_id = cursor.lastrowid
        print(f"[SUCCESS] Sub-Category '{new_sub}' added with ID #{new_sub_id}.")
        return new_sub_id

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def view_product():
    """
    Display a comprehensive profile card for a single product by Catalog ID.

    Executes a multi-table JOIN across `products`, `brands`, `sub_categories`,
    `categories`, `inventory_status`, and `order_items` (left-joined for lifetime
    units sold) to display catalog hierarchy, pricing, live stock/incoming ETA,
    sales history, and live warehouse bin mappings.
    """
    print("\n--- Product Lookup ---")
    try:
        prod_id = int(input("Enter Product Catalog ID: "))
    except ValueError:
        print("[!] Invalid entry. Product ID must be a number.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Complex JOIN to reconstruct the 3NF data and aggregate lifetime units sold
        cursor.execute("""
                SELECT 
                    p.product_id, b.brand_name, c.category_name, sc.sub_category_name, 
                    p.product_name, p.sub_type, p.unit, p.unit_price, p.units_per_pallet,
                    i.quantity_on_hand, i.quantity_allocated, i.quantity_incoming, i.expected_restock_date,
                    i.reorder_point,
                    COALESCE(SUM(oi.quantity), 0) as total_sold
                FROM products p
                JOIN brands b ON p.brand_id = b.brand_id
                JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
                JOIN categories c ON sc.category_id = c.category_id
                JOIN inventory_status i ON p.product_id = i.product_id
                LEFT JOIN order_items oi ON p.product_id = oi.product_id
                WHERE p.product_id = ?
                GROUP BY p.product_id
            """, (prod_id,))

        product = cursor.fetchone()

        if not product:
            print(f"[!] Product ID #{prod_id} not found in the catalog.")
            return

        # Query active warehouse bin assignments (Primary Pick vs. Overstock)
        cursor.execute("""
                SELECT wl.barcode, pl.max_unit_capacity, pl.is_primary_pick
                FROM product_locations pl
                JOIN warehouse_locations wl ON pl.location_id = wl.location_id
                WHERE pl.product_id = ?
                ORDER BY pl.is_primary_pick DESC, wl.barcode ASC
            """, (prod_id,))
        locations = cursor.fetchall()

        pick_bins = [
            f"{loc['barcode']} (Max: {loc['max_unit_capacity']})"
            for loc in locations if loc['is_primary_pick']
        ]
        overstock_bins = [
            f"{loc['barcode']} (Max: {loc['max_unit_capacity']})"
            for loc in locations if not loc['is_primary_pick']
        ]

        # Format and print the product profile card
        available_qty = max(0, product['quantity_on_hand'] - product['quantity_allocated'])
        print(f"\n==========================================================")
        print(f" ITEM PROFILE: #{product['product_id']} | {product['brand_name']}")
        print(f"==========================================================")
        print(f" Description : {product['product_name']} ({product['sub_type']})")
        print(f" Hierarchy   : {product['category_name']} > {product['sub_category_name']}")
        print(f" Unit/Price  : {product['unit']} / ${product['unit_price']:,.2f}")
        print(f" Pallet Qty  : {product['units_per_pallet']} {product['unit']}s / pallet")
        print(f"----------------------------------------------------------")
        print(f" INVENTORY STATUS")
        print(f"----------------------------------------------------------")
        print(f" On-Hand     : {product['quantity_on_hand']} {product['unit']}s")
        print(f" Allocated   : {product['quantity_allocated']} {product['unit']}s")
        print(f" Available   : {available_qty} {product['unit']}s")

        incoming_str = f"{product['quantity_incoming']} (ETA: {product['expected_restock_date']})" if product[
                                                                                                          'quantity_incoming'] > 0 else "0"
        print(f" Incoming    : {incoming_str}")
        print(f" Reorder Pt  : {product['reorder_point']} {product['unit']}s")
        print(f" Total Sold  : {product['total_sold']} {product['unit']}s (Lifetime)")
        print(f"----------------------------------------------------------")
        print(f" WAREHOUSE MAPPING")
        print(f"----------------------------------------------------------")
        print(f" Pick Bin    : {', '.join(pick_bins) if pick_bins else '[Unassigned]'}")
        print(f" Overstock   : {', '.join(overstock_bins) if overstock_bins else '[None]'}")
        print(f"==========================================================\n")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def update_product():
    """
    Update non-pricing metadata for an existing catalog product.

    Allows editing `product_name`, `sub_type`, `unit`, and `units_per_pallet`
    while keeping existing values whenever the user presses Enter without input.
    Also recalculates `product_locations.max_unit_capacity` when
    `units_per_pallet` changes. Pricing is managed separately via
    `update_product_pricing()`.
    """
    print("\n--- Update Product Details ---")
    try:
        prod_id = int(input("Enter Product Catalog ID to update: "))
    except ValueError:
        print("[!] Invalid entry. Product ID must be a number.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Load current field values to display as defaults
        cursor.execute("SELECT product_name, sub_type, unit, units_per_pallet FROM products WHERE product_id = ?",
                       (prod_id,))
        product = cursor.fetchone()

        if not product:
            print(f"[!] Product ID #{prod_id} not found.")
            return

        print("\nEnter new values, or press Enter to keep the current value.")

        new_name = input(f"Product Name [{product['product_name']}]: ").strip() or product['product_name']
        new_sub = input(f"Sub-Type [{product['sub_type']}]: ").strip() or product['sub_type']
        new_unit = input(f"Unit of Measure [{product['unit']}]: ").strip() or product['unit']

        # Parse optional integer update for pallet capacity multiplier
        new_pallet_input = input(f"Units Per Pallet [{product['units_per_pallet']}]: ").strip()
        if new_pallet_input:
            try:
                new_pallet = int(new_pallet_input)
            except ValueError:
                print("[!] Invalid entry for pallets. Keeping previous value.")
                new_pallet = product['units_per_pallet']
        else:
            new_pallet = product['units_per_pallet']

        cursor.execute("""
                UPDATE products 
                SET product_name = ?, sub_type = ?, unit = ?, units_per_pallet = ?
                WHERE product_id = ?
            """, (new_name, new_sub, new_unit, new_pallet, prod_id))

        # Keep mapped warehouse bin unit capacities in sync if units_per_pallet changed
        if new_pallet != product['units_per_pallet']:
            cursor.execute("""
                UPDATE product_locations
                SET max_unit_capacity = ? * (
                    SELECT pallet_capacity
                    FROM warehouse_locations
                    WHERE warehouse_locations.location_id = product_locations.location_id
                )
                WHERE product_id = ?
            """, (new_pallet, prod_id))

        connection.commit()
        print(f"\n[SUCCESS] Catalog ID #{prod_id} has been updated.")

    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Transaction rolled back.\n{e}")
    finally:
        if connection:
            connection.close()


def update_product_pricing():
    """
    Update selling price and wholesale base cost for an existing catalog product.

    Displays current `unit_price`, `base_cost`, and read-only moving-average
    `avg_freight_cost`, allowing the user to press Enter to preserve existing
    values. Rejects negative or non-numeric entries. Historical invoices remain
    unaffected because `order_items` locks in point-of-sale prices and costs.
    """
    print("\n--- Update Product Pricing & Cost ---")
    try:
        prod_id = int(input("Enter Product Catalog ID: "))
    except ValueError:
        print("[!] Invalid entry. Product ID must be a number.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute(
            "SELECT product_name, sub_type, unit_price, base_cost, avg_freight_cost FROM products WHERE product_id = ?",
            (prod_id,),
        )
        product = cursor.fetchone()
        if not product:
            print(f"[!] Product ID #{prod_id} not found.")
            return

        print(f"Product: {product['product_name']} ({product['sub_type']})")
        print(f"Current Avg Freight Cost: ${product['avg_freight_cost']:,.2f} (updated automatically on PO receipt)")
        print("Enter new values, or press Enter to keep the current value.")

        price_input = input(f"Unit Selling Price [${product['unit_price']:,.2f}]: $").strip()
        cost_input = input(f"Wholesale Base Cost [${product['base_cost']:,.2f}]: $").strip()

        try:
            new_price = float(price_input) if price_input else product['unit_price']
            new_cost = float(cost_input) if cost_input else product['base_cost']
        except ValueError:
            print("[!] Invalid numeric entry. Pricing update cancelled.")
            return

        if new_price < 0 or new_cost < 0:
            print("[!] Price and cost cannot be negative.")
            return

        cursor.execute(
            "UPDATE products SET unit_price = ?, base_cost = ? WHERE product_id = ?",
            (new_price, new_cost, prod_id),
        )
        connection.commit()
        print(
            f"[SUCCESS] Catalog ID #{prod_id} updated: Price ${new_price:,.2f}, Base Cost ${new_cost:,.2f}. "
            "(Historical invoices remain unchanged.)"
        )
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Transaction rolled back.\n{e}")
    finally:
        if connection:
            connection.close()


def delete_product():
    """
    Permanently delete a product and its inventory record if unreferenced.

    Enforces referential integrity safeguards: if the product appears on any
    historical invoice in `order_items`, any purchase order in `po_items`, or
    any audit trail / cycle count record in `inventory_transactions` /
    `cycle_count_items`, deletion is blocked so financial, purchasing, and audit
    records remain intact. Otherwise, removes matching rows from both
    `inventory_status` and `products` (cascading to `product_locations` via
    `PRAGMA foreign_keys = ON`) inside a single transaction.
    """
    print("\n--- Delete Product ---")
    try:
        prod_id = int(input("Enter the Catalog ID of the product to delete: "))
    except ValueError:
        print("[!] Invalid entry. Product ID must be a number.")
        return

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Verify the product exists before attempting safeguards or deletion
        cursor.execute("SELECT product_name, sub_type FROM products WHERE product_id = ?", (prod_id,))
        product = cursor.fetchone()

        if not product:
            print(f"[!] Product ID #{prod_id} not found.")
            return

        # SAFEGUARD: Block deletion if any historical order lines reference this product
        cursor.execute("SELECT COUNT(*) FROM order_items WHERE product_id = ?", (prod_id,))
        sales_count = cursor.fetchone()[0]

        if sales_count > 0:
            print(f"[!] ERROR: Cannot delete '{product[0]} ({product[1]})'.")
            print(f"    This item exists on {sales_count} historical invoice(s).")
            print(
                "    To remove it from the active catalog, an 'is_active' status must be added to the database schema.")
            return

        # SAFEGUARD: Block deletion if any purchase order lines reference this product
        cursor.execute("SELECT COUNT(*) FROM po_items WHERE product_id = ?", (prod_id,))
        po_count = cursor.fetchone()[0]
        if po_count > 0:
            print(f"[!] ERROR: Cannot delete '{product[0]} ({product[1]})'.")
            print(f"    This item exists on {po_count} purchase order line(s).")
            return

        # SAFEGUARD: Block deletion if any audit ledger or cycle count records reference this product
        cursor.execute("SELECT COUNT(*) FROM inventory_transactions WHERE product_id = ?", (prod_id,))
        txn_count = cursor.fetchone()[0]
        if txn_count > 0:
            print(f"[!] ERROR: Cannot delete '{product[0]} ({product[1]})'.")
            print(f"    This item has {txn_count} inventory audit ledger transaction(s).")
            return

        cursor.execute("SELECT COUNT(*) FROM cycle_count_items WHERE product_id = ?", (prod_id,))
        book_count = cursor.fetchone()[0]
        if book_count > 0:
            print(f"[!] ERROR: Cannot delete '{product[0]} ({product[1]})'.")
            print(f"    This item exists on {book_count} cycle count book sheet(s).")
            return

        # Delete from inventory_status first, then products, to prevent orphaned records
        cursor.execute("DELETE FROM inventory_status WHERE product_id = ?", (prod_id,))
        cursor.execute("DELETE FROM products WHERE product_id = ?", (prod_id,))

        connection.commit()
        print(f"[SUCCESS] Catalog ID #{prod_id} has been permanently removed.")

    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Transaction rolled back.\n{e}")
    finally:
        if connection:
            connection.close()


def remove_brand():
    """
    Remove a brand from the `brands` lookup table if no products depend on it.

    Performs a case-insensitive lookup and verifies that zero rows in `products`
    reference the brand before executing the DELETE.
    """
    print("\n--- Remove Brand ---")
    brand_name = input("Enter the exact brand name to remove: ").strip()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT brand_id FROM brands WHERE LOWER(brand_name) = LOWER(?)", (brand_name,))
        brand = cursor.fetchone()

        if not brand:
            print("[!] Brand not found.")
            return

        brand_id = brand[0]

        # SAFEGUARD: Prevent deleting brands that still own active catalog products
        cursor.execute("SELECT COUNT(*) FROM products WHERE brand_id = ?", (brand_id,))
        if cursor.fetchone()[0] > 0:
            print("[!] ERROR: Cannot delete. There are active products linked to this brand.")
            return

        cursor.execute("DELETE FROM brands WHERE brand_id = ?", (brand_id,))
        connection.commit()
        print(f"[SUCCESS] Brand '{brand_name}' has been removed.")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def remove_category():
    """
    Remove a category from the `categories` lookup table if it has no sub-categories.

    Performs a case-insensitive lookup and checks `sub_categories` to ensure no
    child hierarchy nodes would be orphaned before deleting.
    """
    print("\n--- Remove Category ---")
    cat_name = input("Enter the exact category name to remove: ").strip()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT category_id FROM categories WHERE LOWER(category_name) = LOWER(?)", (cat_name,))
        cat = cursor.fetchone()

        if not cat:
            print("[!] Category not found.")
            return

        cat_id = cat[0]

        # SAFEGUARD: Prevent deleting categories that still contain sub-categories
        cursor.execute("SELECT COUNT(*) FROM sub_categories WHERE category_id = ?", (cat_id,))
        if cursor.fetchone()[0] > 0:
            print("[!] ERROR: Cannot delete. There are sub-categories linked to this parent category.")
            return

        cursor.execute("DELETE FROM categories WHERE category_id = ?", (cat_id,))
        connection.commit()
        print(f"[SUCCESS] Category '{cat_name}' has been removed.")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def remove_sub_category():
    """
    Remove a sub-category from `sub_categories` if no products depend on it.

    Prompts for both the parent category and sub-category name so shared names
    (such as 'Hero') are unambiguously scoped to the intended category, and
    checks `products` to ensure no active catalog items reference it before deleting.
    """
    print("\n--- Remove Sub-Category ---")
    cat_name = input("Enter the parent category name (e.g., Siding, Roofing): ").strip()
    sub_name = input("Enter the exact sub-category name to remove: ").strip()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        cursor.execute("""
            SELECT sc.sub_category_id
            FROM sub_categories sc
            JOIN categories c ON sc.category_id = c.category_id
            WHERE LOWER(c.category_name) = LOWER(?) AND LOWER(sc.sub_category_name) = LOWER(?)
        """, (cat_name, sub_name))
        sub = cursor.fetchone()

        if not sub:
            print(f"[!] Sub-Category '{sub_name}' under '{cat_name}' not found.")
            return

        sub_id = sub[0]

        # SAFEGUARD: Prevent deleting sub-categories that still own catalog products
        cursor.execute("SELECT COUNT(*) FROM products WHERE sub_category_id = ?", (sub_id,))
        if cursor.fetchone()[0] > 0:
            print("[!] ERROR: Cannot delete. There are active products linked to this sub-category.")
            return

        cursor.execute("DELETE FROM sub_categories WHERE sub_category_id = ?", (sub_id,))
        connection.commit()
        print(f"[SUCCESS] Sub-Category '{sub_name}' has been removed from '{cat_name}'.")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def list_products(only_heroes=False, search=None, category=None, brand=None):
    """Return enriched product catalog rows with live stock and pricing metrics."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        clauses = []
        params = []
        if only_heroes:
            clauses.append("sc.sub_category_name = 'Hero'")
        if category and str(category).strip():
            clauses.append("LOWER(c.category_name) = LOWER(?)")
            params.append(str(category).strip())
        if brand and str(brand).strip():
            clauses.append("LOWER(b.brand_name) = LOWER(?)")
            params.append(str(brand).strip())
        if search and str(search).strip():
            term = f"%{str(search).strip().lower()}%"
            clauses.append(
                "(CAST(p.product_id AS TEXT) LIKE ? OR LOWER(p.product_name) LIKE ? "
                "OR LOWER(p.sub_type) LIKE ? OR LOWER(b.brand_name) LIKE ? "
                "OR LOWER(c.category_name) LIKE ?)"
            )
            params.extend([term, term, term, term, term])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor.execute(f"""
            SELECT
                p.product_id,
                p.brand_id,
                b.brand_name,
                c.category_id,
                c.category_name,
                p.sub_category_id,
                sc.sub_category_name,
                p.product_name,
                p.sub_type,
                p.unit,
                p.allowed_units,
                p.unit_price,
                p.base_cost,
                p.avg_freight_cost,
                p.units_per_pallet,
                i.quantity_on_hand,
                i.quantity_allocated,
                i.quantity_incoming,
                i.expected_restock_date,
                i.reorder_point
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            {where_sql}
            ORDER BY p.product_id ASC
        """, tuple(params))

        results = []
        for row in cursor.fetchall():
            item = dict(row)
            on_hand = int(item['quantity_on_hand'] or 0)
            allocated = int(item['quantity_allocated'] or 0)
            item['available'] = max(0, on_hand - allocated)
            item['landed_cost'] = round(float(item['base_cost'] or 0.0) + float(item['avg_freight_cost'] or 0.0), 2)
            item['uom_options'] = quotes.get_product_uom_options(item)
            results.append(item)
        return results
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def get_product_detail(product_id):
    """Return a single product profile with lifetime sales and bin mappings, or None."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return None

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT
                p.product_id, p.brand_id, b.brand_name, c.category_id, c.category_name,
                p.sub_category_id, sc.sub_category_name, p.product_name, p.sub_type,
                p.unit, p.allowed_units, p.unit_price, p.base_cost, p.avg_freight_cost, p.units_per_pallet,
                i.quantity_on_hand, i.quantity_allocated, i.quantity_incoming,
                i.expected_restock_date, i.reorder_point,
                COALESCE(SUM(oi.quantity), 0) AS total_sold
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            LEFT JOIN order_items oi ON p.product_id = oi.product_id
            WHERE p.product_id = ?
            GROUP BY p.product_id
        """, (pid,))
        row = cursor.fetchone()
        if not row:
            return None

        detail = dict(row)
        on_hand = int(detail['quantity_on_hand'] or 0)
        allocated = int(detail['quantity_allocated'] or 0)
        detail['available'] = max(0, on_hand - allocated)
        detail['landed_cost'] = round(float(detail['base_cost'] or 0.0) + float(detail['avg_freight_cost'] or 0.0), 2)
        detail['uom_options'] = quotes.get_product_uom_options(detail)

        cursor.execute("""
            SELECT wl.barcode, pl.max_unit_capacity, pl.is_primary_pick
            FROM product_locations pl
            JOIN warehouse_locations wl ON pl.location_id = wl.location_id
            WHERE pl.product_id = ?
            ORDER BY pl.is_primary_pick DESC, wl.barcode ASC
        """, (pid,))
        locs = [dict(loc) for loc in cursor.fetchall()]
        detail['pick_bins'] = [loc for loc in locs if loc['is_primary_pick']]
        detail['overstock_bins'] = [loc for loc in locs if not loc['is_primary_pick']]
        return detail
    except sqlite3.Error:
        return None
    finally:
        if connection:
            connection.close()


def list_hierarchy():
    """Return all brands, categories, and sub-categories for dropdowns and management."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT brand_id, brand_name FROM brands ORDER BY brand_name ASC")
        brands = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT category_id, category_name FROM categories ORDER BY category_name ASC")
        categories = [dict(r) for r in cursor.fetchall()]
        cursor.execute("""
            SELECT sc.sub_category_id, sc.category_id, c.category_name, sc.sub_category_name
            FROM sub_categories sc
            JOIN categories c ON sc.category_id = c.category_id
            ORDER BY c.category_name ASC, sc.sub_category_name ASC
        """)
        sub_categories = [dict(r) for r in cursor.fetchall()]
        return {'brands': brands, 'categories': categories, 'sub_categories': sub_categories}
    except sqlite3.Error:
        return {'brands': [], 'categories': [], 'sub_categories': []}
    finally:
        if connection:
            connection.close()


def create_brand(brand_name):
    """Create a brand if unique (case-insensitive) and return a structured result dict."""
    clean = (brand_name or '').strip()
    if not clean:
        return {'ok': False, 'id': None, 'created': False, 'message': 'Brand name cannot be empty.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT brand_id, brand_name FROM brands WHERE LOWER(brand_name) = LOWER(?)", (clean,))
        existing = cursor.fetchone()
        if existing:
            return {'ok': True, 'id': int(existing[0]), 'created': False, 'message': f"Brand '{existing[1]}' already exists."}

        cursor.execute("INSERT INTO brands (brand_name) VALUES (?)", (clean,))
        connection.commit()
        return {'ok': True, 'id': int(cursor.lastrowid), 'created': True, 'message': f"Brand '{clean}' created."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'id': None, 'created': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def create_category(category_name):
    """Create a category if unique (case-insensitive) and return a structured result dict."""
    clean = (category_name or '').strip()
    if not clean:
        return {'ok': False, 'id': None, 'created': False, 'message': 'Category name cannot be empty.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT category_id, category_name FROM categories WHERE LOWER(category_name) = LOWER(?)", (clean,))
        existing = cursor.fetchone()
        if existing:
            return {'ok': True, 'id': int(existing[0]), 'created': False, 'message': f"Category '{existing[1]}' already exists."}

        cursor.execute("INSERT INTO categories (category_name) VALUES (?)", (clean,))
        connection.commit()
        return {'ok': True, 'id': int(cursor.lastrowid), 'created': True, 'message': f"Category '{clean}' created."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'id': None, 'created': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def create_sub_category(category_id, sub_category_name):
    """Create a sub-category scoped under `category_id` and return a structured result dict."""
    clean = (sub_category_name or '').strip()
    if not clean:
        return {'ok': False, 'id': None, 'created': False, 'message': 'Sub-category name cannot be empty.'}
    try:
        cat_id = int(category_id)
    except (TypeError, ValueError):
        return {'ok': False, 'id': None, 'created': False, 'message': 'Invalid category ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM categories WHERE category_id = ?", (cat_id,))
        if not cursor.fetchone():
            return {'ok': False, 'id': None, 'created': False, 'message': f"Category #{cat_id} not found."}

        cursor.execute(
            "SELECT sub_category_id, sub_category_name FROM sub_categories WHERE LOWER(sub_category_name) = LOWER(?) AND category_id = ?",
            (clean, cat_id),
        )
        existing = cursor.fetchone()
        if existing:
            return {
                'ok': True, 'id': int(existing[0]), 'created': False,
                'message': f"Sub-category '{existing[1]}' already exists under this category.",
            }

        cursor.execute(
            "INSERT INTO sub_categories (category_id, sub_category_name) VALUES (?, ?)",
            (cat_id, clean),
        )
        connection.commit()
        return {'ok': True, 'id': int(cursor.lastrowid), 'created': True, 'message': f"Sub-category '{clean}' created."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'id': None, 'created': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def create_product(
    brand_id,
    sub_category_id,
    product_name,
    sub_type,
    unit,
    unit_price,
    base_cost=0.0,
    qty_on_hand=0,
    qty_incoming=0,
    units_per_pallet=0,
    restock_date=None,
    allowed_units=None,
    performed_by=None,
):
    """Create a catalog SKU and its `inventory_status` row atomically."""
    name_clean = (product_name or '').strip()
    sub_clean = (sub_type or '').strip()
    unit_clean = (unit or '').strip()
    if not name_clean or not sub_clean or not unit_clean:
        return {'ok': False, 'product_id': None, 'message': 'Product name, sub-type, and unit are required.'}

    try:
        b_id = int(brand_id)
        sc_id = int(sub_category_id)
        price = float(unit_price)
        cost = float(base_cost or 0.0)
        on_hand = int(qty_on_hand or 0)
        incoming = int(qty_incoming or 0)
        pallet = int(units_per_pallet or 0)
    except (TypeError, ValueError):
        return {'ok': False, 'product_id': None, 'message': 'Invalid numeric field provided.'}

    if price < 0 or cost < 0 or on_hand < 0 or incoming < 0 or pallet < 0:
        return {'ok': False, 'product_id': None, 'message': 'Prices, costs, and quantities cannot be negative.'}

    eta_clean = restock_date.strip() if isinstance(restock_date, str) and restock_date.strip() else None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM brands WHERE brand_id = ?", (b_id,))
        if not cursor.fetchone():
            return {'ok': False, 'product_id': None, 'message': f"Brand #{b_id} not found."}
        cursor.execute("SELECT 1 FROM sub_categories WHERE sub_category_id = ?", (sc_id,))
        if not cursor.fetchone():
            return {'ok': False, 'product_id': None, 'message': f"Sub-category #{sc_id} not found."}

        cursor.execute("SELECT MAX(product_id) FROM products")
        max_id = cursor.fetchone()[0]
        new_pid = (int(max_id) + 1) if max_id else 100001

        allowed_clean = allowed_units.strip() if isinstance(allowed_units, str) and allowed_units.strip() else None
        cursor.execute("""
            INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, allowed_units, unit_price, base_cost, units_per_pallet)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (new_pid, b_id, sc_id, name_clean, sub_clean, unit_clean, allowed_clean, price, cost, pallet))

        cursor.execute("""
            INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date)
            VALUES (?, ?, ?, ?)
        """, (new_pid, on_hand, incoming, eta_clean))

        if on_hand > 0:
            auditing.log_inventory_transaction(
                cursor,
                new_pid,
                'INITIAL_STOCK',
                on_hand,
                0,
                on_hand,
                reference_id='CATALOG-ADD',
                notes='Initial stock on product creation',
                performed_by=performed_by,
            )

        auditing.log_audit_event(
            cursor,
            'PRODUCT',
            new_pid,
            'PRODUCT_CREATE',
            changes={
                'product_name': {'old': None, 'new': name_clean},
                'sub_type': {'old': None, 'new': sub_clean},
                'unit_price': {'old': None, 'new': price},
                'base_cost': {'old': None, 'new': cost},
                'qty_on_hand': {'old': 0, 'new': on_hand},
            },
            reason='New catalog product created',
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'product_id': new_pid, 'message': f"Product #{new_pid} created."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'product_id': None, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def update_product_details(product_id, product_name=None, sub_type=None, unit=None, units_per_pallet=None, allowed_units=None, performed_by=None):
    """Update non-pricing product metadata and keep bin unit capacities synchronized."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT product_name, sub_type, unit, units_per_pallet, allowed_units FROM products WHERE product_id = ?",
            (pid,),
        )
        prod = cursor.fetchone()
        if not prod:
            return {'ok': False, 'message': f"Product #{pid} not found."}

        new_name = (product_name.strip() if isinstance(product_name, str) and product_name.strip() else prod['product_name'])
        new_sub = (sub_type.strip() if isinstance(sub_type, str) and sub_type.strip() else prod['sub_type'])
        new_unit = (unit.strip() if isinstance(unit, str) and unit.strip() else prod['unit'])
        if units_per_pallet is None:
            new_pallet = int(prod['units_per_pallet'] or 0)
        else:
            try:
                new_pallet = int(units_per_pallet)
            except (TypeError, ValueError):
                return {'ok': False, 'message': 'Units per pallet must be a whole number.'}
            if new_pallet < 0:
                return {'ok': False, 'message': 'Units per pallet cannot be negative.'}

        new_allowed = prod['allowed_units'] if allowed_units is None else (allowed_units.strip() or None)
        cursor.execute(
            "UPDATE products SET product_name = ?, sub_type = ?, unit = ?, units_per_pallet = ?, allowed_units = ? WHERE product_id = ?",
            (new_name, new_sub, new_unit, new_pallet, new_allowed, pid),
        )
        if new_pallet != prod['units_per_pallet']:
            cursor.execute("""
                UPDATE product_locations
                SET max_unit_capacity = ? * (
                    SELECT pallet_capacity FROM warehouse_locations
                    WHERE warehouse_locations.location_id = product_locations.location_id
                )
                WHERE product_id = ?
            """, (new_pallet, pid))

        diff = {}
        for col, old_v, new_v in (
            ('product_name', prod['product_name'], new_name),
            ('sub_type', prod['sub_type'], new_sub),
            ('unit', prod['unit'], new_unit),
            ('units_per_pallet', int(prod['units_per_pallet'] or 0), new_pallet),
            ('allowed_units', prod['allowed_units'], new_allowed),
        ):
            if old_v != new_v:
                diff[col] = {'old': old_v, 'new': new_v}
        if diff:
            auditing.log_audit_event(cursor, 'PRODUCT', pid, 'PRODUCT_UPDATE', changes=diff, actor=performed_by)

        connection.commit()
        return {'ok': True, 'message': f"Product #{pid} updated."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def set_product_pricing(product_id, unit_price=None, base_cost=None, performed_by=None, reason=None):
    """Update selling price and/or wholesale base cost without altering historical invoices."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT unit_price, base_cost FROM products WHERE product_id = ?",
            (pid,),
        )
        prod = cursor.fetchone()
        if not prod:
            return {'ok': False, 'message': f"Product #{pid} not found."}

        try:
            old_price = float(prod['unit_price'] or 0.0)
            old_cost = float(prod['base_cost'] or 0.0)
            new_price = float(old_price if unit_price is None else unit_price)
            new_cost = float(old_cost if base_cost is None else base_cost)
        except (TypeError, ValueError):
            return {'ok': False, 'message': 'Price and cost must be numeric.'}

        if new_price < 0 or new_cost < 0:
            return {'ok': False, 'message': 'Price and cost cannot be negative.'}

        cursor.execute(
            "UPDATE products SET unit_price = ?, base_cost = ? WHERE product_id = ?",
            (new_price, new_cost, pid),
        )
        diff = {}
        if round(old_price, 2) != round(new_price, 2):
            diff['unit_price'] = {'old': round(old_price, 2), 'new': round(new_price, 2)}
        if round(old_cost, 2) != round(new_cost, 2):
            diff['base_cost'] = {'old': round(old_cost, 2), 'new': round(new_cost, 2)}
        if diff:
            auditing.log_audit_event(
                cursor, 'PRICING', pid, 'PRICE_UPDATE',
                changes=diff, reason=reason, actor=performed_by,
            )
        connection.commit()
        return {'ok': True, 'unit_price': new_price, 'base_cost': new_cost, 'message': f"Pricing updated for #{pid}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_product_by_id(product_id, performed_by=None):
    """Delete an unreferenced product while enforcing order, PO, and audit safeguards."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT product_name, sub_type FROM products WHERE product_id = ?", (pid,))
        prod = cursor.fetchone()
        if not prod:
            return {'ok': False, 'message': f"Product #{pid} not found."}

        checks = (
            ("SELECT COUNT(*) FROM order_items WHERE product_id = ?", "historical invoice(s)"),
            ("SELECT COUNT(*) FROM po_items WHERE product_id = ?", "purchase order line(s)"),
            ("SELECT COUNT(*) FROM inventory_transactions WHERE product_id = ?", "inventory audit transaction(s)"),
            ("SELECT COUNT(*) FROM cycle_count_items WHERE product_id = ?", "cycle count book sheet(s)"),
        )
        for sql, label in checks:
            cursor.execute(sql, (pid,))
            cnt = cursor.fetchone()[0]
            if cnt > 0:
                return {'ok': False, 'message': f"Cannot delete '{prod[0]} ({prod[1]})': referenced by {cnt} {label}."}

        cursor.execute("DELETE FROM inventory_status WHERE product_id = ?", (pid,))
        cursor.execute("DELETE FROM products WHERE product_id = ?", (pid,))
        auditing.log_audit_event(
            cursor, 'PRODUCT', pid, 'PRODUCT_DELETE',
            changes={'product_name': {'old': prod[0], 'new': None}, 'sub_type': {'old': prod[1], 'new': None}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'message': f"Product #{pid} deleted."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_brand_by_id(brand_id):
    """Delete an unreferenced brand by ID."""
    try:
        b_id = int(brand_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid brand ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT brand_name FROM brands WHERE brand_id = ?", (b_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Brand #{b_id} not found."}
        cursor.execute("SELECT COUNT(*) FROM products WHERE brand_id = ?", (b_id,))
        if cursor.fetchone()[0] > 0:
            return {'ok': False, 'message': f"Cannot delete brand '{row[0]}': active products reference it."}
        cursor.execute("DELETE FROM brands WHERE brand_id = ?", (b_id,))
        connection.commit()
        return {'ok': True, 'message': f"Brand '{row[0]}' removed."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_category_by_id(category_id):
    """Delete an unreferenced category by ID."""
    try:
        c_id = int(category_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid category ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT category_name FROM categories WHERE category_id = ?", (c_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Category #{c_id} not found."}
        cursor.execute("SELECT COUNT(*) FROM sub_categories WHERE category_id = ?", (c_id,))
        if cursor.fetchone()[0] > 0:
            return {'ok': False, 'message': f"Cannot delete category '{row[0]}': sub-categories reference it."}
        cursor.execute("DELETE FROM categories WHERE category_id = ?", (c_id,))
        connection.commit()
        return {'ok': True, 'message': f"Category '{row[0]}' removed."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_sub_category_by_id(sub_category_id):
    """Delete an unreferenced sub-category by ID."""
    try:
        sc_id = int(sub_category_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid sub-category ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT sub_category_name FROM sub_categories WHERE sub_category_id = ?", (sc_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Sub-category #{sc_id} not found."}
        cursor.execute("SELECT COUNT(*) FROM products WHERE sub_category_id = ?", (sc_id,))
        if cursor.fetchone()[0] > 0:
            return {'ok': False, 'message': f"Cannot delete sub-category '{row[0]}': active products reference it."}
        cursor.execute("DELETE FROM sub_categories WHERE sub_category_id = ?", (sc_id,))
        connection.commit()
        return {'ok': True, 'message': f"Sub-category '{row[0]}' removed."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()

