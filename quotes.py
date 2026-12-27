"""
Precision Quoting & Accessory Calculation Engine.

Handles material estimation for building-product quotes across four calculation
modes (Standard, Site-Specific, Custom, and Skip). Automatically maps matching
or universal accessories based on category/brand/sub-type rules and surfaces
smart inventory shortage alerts with expected restock ETAs.
"""

import math
import sqlite3
import database
import estimators

# Re-export factor dictionaries from estimators.py for backward compatibility
SIDING_FACTORS = estimators.SIDING_FACTORS
ROOFING_FACTORS = estimators.ROOFING_FACTORS
SHEETROCK_FACTORS = estimators.SHEETROCK_FACTORS
INSULATION_FACTORS = estimators.INSULATION_FACTORS


def display_quote(hero, quantity, accessories, warnings=None):
    """
    Render a formatted quote summary to the terminal, including add-ons and alerts.

    Displays the main "hero" product subtotal, itemizes any calculated accessories
    with rounded-up quantities (`math.ceil`), prints the grand total, and highlights
    any stock-shortage warnings.

    Args:
        hero (dict): Hero product metadata including 'brand', 'name', 'sub_type',
                     'unit', and 'price'.
        quantity (float): Total quantity of the hero product being quoted.
        accessories (list[dict] | str): List of accessory dicts with
            'quantity_multiplier', or the sentinel string "None" / empty list.
        warnings (list[str] | None): Optional list of inventory shortage alert messages.
    """
    main_total = float(hero['price']) * quantity
    print("\n" + "-" * 60)
    print(f"{'Quote':^60}")
    print("-" * 60)
    print(f"Main Item: {hero['brand']} {hero['name']} ({hero['sub_type']})")
    print(f"Quantity: {quantity} {hero['unit']}")
    print(f"Subtotal: ${main_total:,.2f}")

    # Render either a hero-only total or an itemized add-on breakdown
    if accessories == "None" or not accessories:
        print("-" * 60)
        print(f"{'Grand Total:':^45} ${main_total:>12,.2f}")
    else:
        print("\n" + "-" * 20 + " Suggested Add-Ons " + "-" * 20)
        grand_total = main_total
        for acc in accessories:
            # Always round accessory counts up to whole sellable units
            acc_qty = math.ceil(quantity * acc['quantity_multiplier'])
            acc_cost = float(acc['price']) * acc_qty
            grand_total += acc_cost
            print(f"- {acc['brand']} {acc['name']:.<35} qty: {acc_qty:>3} | ${acc_cost:>10,.2f}")
        print("-" * 60)
        print(f"{'Total Before Accessories:':<45} ${main_total:>12,.2f}")
        print(f"{'Grand Total (Including Accessories):':<45} ${grand_total:>12,.2f}")

    # Surface any stock-shortage alerts discovered during quote generation
    if warnings:
        print("\n" + "!" * 20 + " STOCK ALERTS " + "!" * 20)
        for msg in warnings:
            print(f"{msg}")
        print("!" * 54)
    print("-" * 60 + "\n")


def get_calculation_mode():
    """
    Prompt the user to choose one of the four Precision Quoting modes.

    Returns:
        int: Selected mode identifier (1=Standard, 2=Site-Specific,
             3=Custom, 4=Skip Add-ons).
    """
    print("\n--- Accessory Calculation Options ---")
    print("01: Standard Estimate (Uses industry-average ratios)")
    print("02: Site-Specific Estimate (Enter window/door/corner counts)")
    print("03: Custom Quantities (Enter exact accessory counts)")
    print("04: Skip Add-ons (Quote hero product only)")
    return int(input("\nSelect Calculation Method: "))


def get_site_specs(category):
    """
    Collect category-specific job-site measurements via the registered estimator.

    Args:
        category (str): Top-level product category name.

    Returns:
        dict: Key-value mapping of numeric site measurements, or `{}` if no
              site-specific estimator is registered for `category`.
    """
    estimator = estimators.get_estimator(category)
    return estimator.prompt_specs() if estimator else {}


def calculate_site_specific(category, hero_qty):
    """
    Compute hero quantity and per-hero accessory multipliers via the Estimator Registry.

    Delegates measurement prompting and calculation to the registered
    `BaseEstimator` strategy in `estimators.py`. Categories without a registered
    site-specific estimator return `(0, {})` with a helpful fallback message.

    Args:
        category (str): Product category name.
        hero_qty (float | None): Pre-determined hero quantity, or None to derive
                                 from the entered job-site measurements.

    Returns:
        tuple[float, dict[str, float]]: `(final_hero_qty, calculated_results)`
            mapping each accessory sub-category name to its quantity multiplier.
    """
    estimator = estimators.get_estimator(category)
    if not estimator:
        print(
            f"[!] No site-specific estimator is registered for category '{category}'. "
            "Use Standard BOM, Custom, or Standalone mode."
        )
        return 0, {}

    specs = estimator.prompt_specs()
    return estimator.estimate(specs, hero_qty)


def rebuild_stock_warnings(hero, quantity, accessories):
    """
    Compute Available-To-Promise (ATP) shortage warnings for a quote.

    Compares requested hero and accessory quantities against unallocated stock
    (`inventory - allocated`), appending expected incoming restock ETAs when
    replenishment shipments are scheduled.

    Args:
        hero (dict): Hero item dictionary with inventory, allocated, incoming,
                     and restock_date keys.
        quantity (float): Quoted quantity of the hero item.
        accessories (list[dict] | str): List of accessory dictionaries or "None".

    Returns:
        list[str]: Formatted stock alert messages (empty if all items are covered).
    """
    warnings = []
    hero_avail = max(0, hero['inventory'] - hero.get('allocated', 0))
    if quantity > hero_avail:
        in_qty, in_date = hero.get('incoming', 0), hero.get('restock_date')
        msg = (
            f"MAIN ITEM: {hero['name']} - Need {quantity}, only {hero_avail} available "
            f"({hero['inventory']} on hand, {hero.get('allocated', 0)} allocated)."
        )
        if in_qty and int(in_qty) > 0:
            msg += f" ({in_qty} arriving {in_date})"
        warnings.append(msg)

    if accessories != "None" and accessories:
        for acc in accessories:
            needed = math.ceil(quantity * acc['quantity_multiplier'])
            acc_avail = max(0, acc['inventory'] - acc.get('allocated', 0))
            if needed > acc_avail:
                msg = (
                    f"ACCESSORY: {acc['name']} - Need {needed}, only {acc_avail} available "
                    f"({acc['inventory']} on hand, {acc.get('allocated', 0)} allocated)."
                )
                if acc.get('incoming') and int(acc['incoming']) > 0:
                    msg += f" ({acc['incoming']} arriving {acc.get('restock_date')})"
                warnings.append(msg)

    return warnings


def get_color_matching_rule(cursor, category):
    """
    Look up the accessory color-matching rule for a product category.

    Reads from the `rules` table loaded from `data/category_rules.csv`. If the
    `rules` table is absent (e.g., in minimal test fixtures) or the category is
    unlisted, safely defaults to `'Required'`.

    Args:
        cursor (sqlite3.Cursor): Active database cursor.
        category (str): Product category name (e.g., 'Siding', 'Roofing').

    Returns:
        str: Rule directive ('Optional', 'Required', or 'Ignore').
    """
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='rules'")
    if not cursor.fetchone():
        return 'Required'

    cursor.execute("SELECT color_matching_type FROM rules WHERE category = ?", (category,))
    row = cursor.fetchone()
    return row['color_matching_type'] if row else 'Required'


def select_accessory_sub_type(cursor, item):
    """
    Determine the target `sub_type` (color/spec) for matching accessories.

    For categories marked `'Optional'` in `rules` (such as Siding, where trim
    frequently contrasts with panels), offers the user a choice between matching
    the hero's color or picking an alternate color available in that brand and
    category. For `'Required'` or `'Ignore'` categories, returns the hero's
    `sub_type` directly (compatible with `'Universal'` accessories).

    Args:
        cursor (sqlite3.Cursor): Active database cursor.
        item (dict): Hero product dictionary with 'category', 'brand', and 'sub_type'.

    Returns:
        str: Target `sub_type` to match accessories against.
    """
    rule = get_color_matching_rule(cursor, item['category'])
    if rule != 'Optional':
        return item['sub_type']

    match_hero = input(f"Match accessory color to hero ({item['sub_type']})? (y/n, Enter=y): ").strip().lower()
    if match_hero in ('', 'y'):
        return item['sub_type']

    # Query distinct non-Universal accessory colors available for this brand & category
    cursor.execute("""
        SELECT DISTINCT p.sub_type
        FROM products p
        JOIN brands b ON p.brand_id = b.brand_id
        JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
        JOIN categories c ON sc.category_id = c.category_id
        WHERE c.category_name = ? AND b.brand_name = ?
          AND sc.sub_category_name != 'Hero' AND p.sub_type != 'Universal'
        ORDER BY p.sub_type ASC
    """, (item['category'], item['brand']))
    options = [row['sub_type'] for row in cursor.fetchall()]

    if not options:
        return item['sub_type']

    print("\n--- Select Contrasting Accessory Color ---")
    for idx, color in enumerate(options, start=1):
        print(f"  {idx:02d}: {color}")

    try:
        choice = int(input("Select color number: "))
        if 1 <= choice <= len(options):
            return options[choice - 1]
    except ValueError:
        pass

    print(f"[!] Invalid selection. Defaulting to hero color ({item['sub_type']}).")
    return item['sub_type']


def generate_quote(product_id):
    """
    Build a complete quote payload for a given hero product ID.

    Fetches the hero product's catalog profile, landed cost components
    (`base_cost`, `avg_freight_cost`), and live inventory status via a 3NF JOIN.
    Then guides the user through the selected calculation mode, resolves
    matching or 'Universal' accessories from the same brand and category, and
    compiles stock-shortage warnings whenever requested quantities exceed
    on-hand inventory.

    Args:
        product_id (int | str): Catalog ID of the primary ("hero") product.

    Returns:
        dict | None: Structured quote dictionary containing:
            - 'hero' (dict): Hero product metadata, pricing, costs, and stock info.
            - 'quantity' (float): Quoted hero quantity.
            - 'accessories' (list[dict] | str): Matched accessory dicts or "None".
            - 'warnings' (list[str]): Stock-shortage alerts with incoming ETAs.
            Returns None if the product is not found or an input/DB error occurs.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Reconstruct the full hero product profile, landed cost inputs, and live stock
        sql_hero = """
            SELECT p.product_id as id, b.brand_name as brand, c.category_name as category, 
                   sc.sub_category_name as sub_category, p.product_name as name, 
                   p.sub_type, p.unit, p.unit_price as price, 
                   p.base_cost, p.avg_freight_cost, -- NEW COST COLUMNS
                   i.quantity_on_hand as inventory, i.quantity_allocated as allocated,
                   i.quantity_incoming as incoming, i.expected_restock_date as restock_date
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE p.product_id = ?
        """
        cursor.execute(sql_hero, (product_id,))
        item = cursor.fetchone()

        if not item:
            print(f"Error: Product ID {product_id} not found.")
            return None

        item = dict(item)
        mode = get_calculation_mode()
        if mode not in (1, 2, 3, 4):
            print("[!] Invalid calculation mode. Please select 1, 2, 3, or 4.")
            return None
        final_hero_qty = 0
        final_accessories = []
        stock_warnings = []

        # Base query for matching accessories: same category & brand, and either
        # exact sub_type (color/spec match) or 'Universal' compatibility
        sql_acc_base = """
            SELECT p.product_id as id, b.brand_name as brand, p.product_name as name, 
                   p.unit_price as price, 
                   p.base_cost, p.avg_freight_cost, -- NEW COST COLUMNS
                   i.quantity_on_hand as inventory, i.quantity_allocated as allocated,
                   i.quantity_incoming as incoming, i.expected_restock_date as restock_date, 
                   sc.sub_category_name as sub_category, p.unit, p.sub_type
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE c.category_name = ? AND b.brand_name = ? AND (p.sub_type = ? OR p.sub_type = 'Universal')
        """

        # --- Branch by selected Precision Quoting calculation mode ---
        if mode == 4:
            # Mode 4 (Skip): Quote only the hero item with no add-ons
            final_hero_qty = float(input(f"Enter quantity of {item['unit']}s: "))
            final_accessories = "None"
        else:
            # Resolve color-matching preference once for all accessory-generating modes
            acc_sub_type = select_accessory_sub_type(cursor, item)

            if mode == 1:
                # Mode 1 (Standard): Apply default ratio multipliers from the `requirements` rulebook
                final_hero_qty = float(input(f"Enter quantity of {item['unit']}s: "))
                cursor.execute(
                    sql_acc_base + " AND sc.sub_category_name IN (SELECT required_accessory FROM requirements WHERE category = ?)",
                    (item['category'], item['brand'], acc_sub_type, item['category']))
                raw_accs = [dict(row) for row in cursor.fetchall()]
                for acc in raw_accs:
                    cursor.execute(
                        "SELECT quantity_multiplier FROM requirements WHERE category = ? AND required_accessory = ?",
                        (item['category'], acc['sub_category'])
                    )
                    mult_row = cursor.fetchone()
                    acc['quantity_multiplier'] = mult_row['quantity_multiplier'] if mult_row else 0
                    final_accessories.append(acc)
            elif mode == 2:
                # Mode 2 (Site-Specific): Derive hero qty & accessory multipliers from site specs
                final_hero_qty, site_multipliers = calculate_site_specific(item['category'], None)
                if final_hero_qty <= 0:
                    return None
                cursor.execute(sql_acc_base + " AND sc.sub_category_name != 'Hero'",
                               (item['category'], item['brand'], acc_sub_type))
                for row in cursor.fetchall():
                    acc_dict = dict(row)
                    acc_dict['quantity_multiplier'] = site_multipliers.get(acc_dict['sub_category'], 0)
                    if acc_dict['quantity_multiplier'] > 0:
                        final_accessories.append(acc_dict)
            elif mode == 3:
                # Mode 3 (Custom): Prompt manually for each compatible accessory's exact count
                final_hero_qty = float(input(f"Enter quantity of {item['unit']}s: "))
                cursor.execute(sql_acc_base + " AND sc.sub_category_name != 'Hero'",
                               (item['category'], item['brand'], acc_sub_type))
                print("\n--- Manual Accessory Entry ---")
                for row in cursor.fetchall():
                    acc_dict = dict(row)
                    user_count = float(input(f"How many {acc_dict['name']}? ") or 0)
                    # Normalize manual count into a multiplier relative to hero quantity
                    acc_dict['quantity_multiplier'] = user_count / final_hero_qty if final_hero_qty > 0 else 0
                    if user_count > 0:
                        final_accessories.append(acc_dict)

        # --- Smart Inventory Shortage Checks ---
        stock_warnings = rebuild_stock_warnings(item, final_hero_qty, final_accessories)

        return {
            "hero": item, "quantity": final_hero_qty,
            "accessories": final_accessories, "warnings": stock_warnings
        }
    except ValueError:
        print("Error: Invalid input. Please enter numeric values.")
    except sqlite3.Error as e:
        print(f"Database Error: {e}")
    finally:
        if connection:
            connection.close()


# --- Persistent Kit / BOM & Category Matching Rule Services ---

def get_category_kit_rules(category=None):
    """
    Retrieve configured accessory BOM ratios and sub-type matching rules from SQLite.

    Args:
        category (str | None): Optional case-insensitive category filter.

    Returns:
        tuple[list[dict], dict[str, str]]: `(kit_rules, matching_rules)` where
            `kit_rules` lists `{category, required_accessory, quantity_multiplier}`
            dicts and `matching_rules` maps `category -> color_matching_type`.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        if category and category.strip():
            cat = category.strip()
            cursor.execute("""
                SELECT category, required_accessory, quantity_multiplier
                FROM requirements
                WHERE LOWER(category) = LOWER(?)
                ORDER BY category ASC, required_accessory ASC
            """, (cat,))
            kit_rows = [dict(r) for r in cursor.fetchall()]

            cursor.execute("""
                SELECT category, color_matching_type
                FROM rules
                WHERE LOWER(category) = LOWER(?)
                ORDER BY category ASC
            """, (cat,))
            rule_rows = cursor.fetchall()
        else:
            cursor.execute("""
                SELECT category, required_accessory, quantity_multiplier
                FROM requirements
                ORDER BY category ASC, required_accessory ASC
            """)
            kit_rows = [dict(r) for r in cursor.fetchall()]

            cursor.execute("""
                SELECT category, color_matching_type
                FROM rules
                ORDER BY category ASC
            """)
            rule_rows = cursor.fetchall()

        matching_map = {r['category']: r['color_matching_type'] for r in rule_rows}
        return kit_rows, matching_map
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return [], {}
    finally:
        if connection:
            connection.close()


def upsert_kit_rule(category, required_accessory, quantity_multiplier):
    """
    Create or update an accessory BOM ratio rule in the `requirements` table.

    Uses explicit SELECT/UPDATE/INSERT rather than `ON CONFLICT` so it works
    identically on both fresh schema databases and legacy pandas-seeded tables
    that lack a unique index.

    Args:
        category (str): Product category name.
        required_accessory (str): Accessory sub-category name.
        quantity_multiplier (float): Positive units required per main unit.

    Returns:
        bool: True on success, False if validation fails or a DB error occurs.
    """
    cat = (category or '').strip()
    acc = (required_accessory or '').strip()
    if not cat or not acc:
        print("[!] Category and required accessory name cannot be empty.")
        return False

    try:
        mult = float(quantity_multiplier)
    except (TypeError, ValueError):
        print("[!] Quantity multiplier must be a positive number.")
        return False

    if mult <= 0:
        print("[!] Quantity multiplier must be greater than zero.")
        return False

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("""
            SELECT rowid FROM requirements
            WHERE LOWER(category) = LOWER(?) AND LOWER(required_accessory) = LOWER(?)
        """, (cat, acc))
        existing = cursor.fetchone()
        if existing:
            cursor.execute(
                "UPDATE requirements SET quantity_multiplier = ? WHERE rowid = ?",
                (mult, existing[0]),
            )
        else:
            cursor.execute(
                "INSERT INTO requirements (category, required_accessory, quantity_multiplier) VALUES (?, ?, ?)",
                (cat, acc, mult),
            )
        connection.commit()
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def delete_kit_rule(category, required_accessory):
    """
    Delete an accessory BOM ratio rule from the `requirements` table.

    Returns:
        bool: True if a rule was removed, False if not found or on error.
    """
    cat = (category or '').strip()
    acc = (required_accessory or '').strip()
    if not cat or not acc:
        return False

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("""
            DELETE FROM requirements
            WHERE LOWER(category) = LOWER(?) AND LOWER(required_accessory) = LOWER(?)
        """, (cat, acc))
        connection.commit()
        return cursor.rowcount > 0
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def set_category_matching_rule(category, color_matching_type):
    """
    Create or update the sub-type/color matching rule for a product category.

    Args:
        category (str): Product category name.
        color_matching_type (str): `'Optional'`, `'Required'`, or `'Ignore'`.

    Returns:
        bool: True on success, False if validation fails or on DB error.
    """
    cat = (category or '').strip()
    mode = (color_matching_type or '').strip().title()
    if not cat:
        print("[!] Category name cannot be empty.")
        return False
    if mode not in ('Optional', 'Required', 'Ignore'):
        print("[!] Matching rule must be 'Optional', 'Required', or 'Ignore'.")
        return False

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "UPDATE rules SET color_matching_type = ? WHERE LOWER(category) = LOWER(?)",
            (mode, cat),
        )
        if cursor.rowcount == 0:
            cursor.execute(
                "INSERT INTO rules (category, color_matching_type) VALUES (?, ?)",
                (cat, mode),
            )
        connection.commit()
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def display_kit_rules(category=None):
    """Display configured BOM accessory ratios, matching policies, and estimator status."""
    kit_rules, matching_rules = get_category_kit_rules(category=category)
    print("\n--- Kit / BOM Accessory Rules ---")
    if not kit_rules:
        print("No kit accessory ratio rules configured.")
    else:
        print(f"{'Category':<18} | {'Required Accessory':<28} | {'Multiplier':>10}")
        print("-" * 62)
        for rule in kit_rules:
            print(
                f"{rule['category'][:18]:<18} | {rule['required_accessory'][:28]:<28} | "
                f"{rule['quantity_multiplier']:>10.2f}"
            )

    print("\n--- Category Sub-Type Matching & Estimator Registry ---")
    categories = sorted(
        set(matching_rules.keys())
        | {r['category'] for r in kit_rules}
        | (set() if category else set(estimators.list_registered_estimators()))
    )
    if not categories:
        print("No category rules configured.")
        return

    print(f"{'Category':<18} | {'Matching Policy':<16} | {'Site Estimator'}")
    print("-" * 55)
    for cat in categories:
        policy = matching_rules.get(cat, 'Required')
        has_est = "Registered" if estimators.has_estimator(cat) else "None (BOM/Custom)"
        print(f"{cat[:18]:<18} | {policy:<16} | {has_est}")


def manage_kit_rules_menu():
    """Interactive submenu for viewing and editing persistent SQLite Kit/BOM rules."""
    while True:
        print("\n --- Manage Kit & Quoting Rules ---")
        print("01: View All Kit & Matching Rules")
        print("02: Add / Update Accessory Kit Rule")
        print("03: Delete Accessory Kit Rule")
        print("04: Set Category Sub-Type Matching Rule")
        print("99: Return to Inventory Management")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                display_kit_rules()
            case '02':
                cat = input("Enter Category Name: ").strip()
                acc = input("Enter Required Accessory Sub-Category: ").strip()
                mult_raw = input("Enter Quantity Multiplier per main unit: ").strip()
                if upsert_kit_rule(cat, acc, mult_raw):
                    print(f"[SUCCESS] Kit rule saved: {cat} -> {acc} (x{float(mult_raw):.2f}).")
            case '03':
                cat = input("Enter Category Name: ").strip()
                acc = input("Enter Accessory Sub-Category to remove: ").strip()
                if delete_kit_rule(cat, acc):
                    print(f"[SUCCESS] Removed kit rule: {cat} -> {acc}.")
                else:
                    print(f"[!] Kit rule '{cat} -> {acc}' not found.")
            case '04':
                cat = input("Enter Category Name: ").strip()
                policy = input("Enter Matching Policy (Optional / Required / Ignore): ").strip()
                if set_category_matching_rule(cat, policy):
                    print(f"[SUCCESS] Matching policy for '{cat}' set to '{policy.title()}'.")
            case '99':
                break
            case _:
                print("Invalid selection.")


# --- Unified Multi-Line Quote & Order Cart Helpers ---

def fetch_product_for_cart(product_id):
    """
    Fetch any catalog SKU (hero, accessory, or standalone item) for cart entry.

    Args:
        product_id (int | str): Product Catalog ID.

    Returns:
        dict | None: Product profile with pricing, landed cost inputs, and live
                     inventory status, or None if not found or on DB error.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT p.product_id as id, b.brand_name as brand, c.category_name as category,
                   sc.sub_category_name as sub_category, p.product_name as name,
                   p.sub_type, p.unit, p.unit_price as price,
                   p.base_cost, p.avg_freight_cost,
                   i.quantity_on_hand as inventory, i.quantity_allocated as allocated,
                   i.quantity_incoming as incoming, i.expected_restock_date as restock_date
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE p.product_id = ?
        """, (product_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    except sqlite3.Error as e:
        print(f"Database Error: {e}")
        return None
    finally:
        if connection:
            connection.close()


def quote_to_cart_lines(quote_data, package_label=None):
    """
    Convert a single-hero `quote_data` payload into normalized cart line dicts.

    Rounds accessory quantities up via `math.ceil` and tags every line with
    `package_label` so invoices and carts remain easy to audit.

    Args:
        quote_data (dict): Payload produced by `generate_quote()`.
        package_label (str | None): Optional package tag; defaults to `'<Hero> Package'`.

    Returns:
        list[dict]: Normalized cart line dictionaries.
    """
    hero = quote_data['hero']
    qty = float(quote_data['quantity'])
    hero_label = hero.get('name') or f"Item #{hero['id']}"
    tag = package_label or f"{hero_label} Package"

    lines = [dict(hero, quantity=qty, package_label=tag)]
    accessories = quote_data.get('accessories')
    if accessories and accessories != "None":
        for acc in accessories:
            acc_qty = math.ceil(qty * acc['quantity_multiplier'])
            if acc_qty > 0:
                lines.append(dict(acc, quantity=acc_qty, package_label=tag))
    return lines


def rebuild_cart_warnings(cart_items):
    """
    Compute Available-To-Promise (ATP) stock alerts across an entire multi-line cart.

    Aggregates total requested quantity per `product_id` so shared SKUs across
    multiple packages or standalone lines are validated against unallocated stock.

    Args:
        cart_items (list[dict]): Line dictionaries in `cart['items']`.

    Returns:
        list[str]: Formatted stock alert messages (empty when all lines are covered).
    """
    grouped = {}
    for item in cart_items:
        pid = int(item['id'])
        if pid not in grouped:
            grouped[pid] = {'item': item, 'needed': 0.0}
        grouped[pid]['needed'] += float(item['quantity'])

    warnings = []
    for entry in grouped.values():
        item = entry['item']
        needed = entry['needed']
        on_hand = item['inventory']
        allocated = item.get('allocated', 0)
        avail = max(0, on_hand - allocated)
        if needed > avail:
            msg = (
                f"ITEM #{item['id']} {item['name']} - Need {needed:g}, only {avail} available "
                f"({on_hand} on hand, {allocated} allocated)."
            )
            incoming = item.get('incoming') or 0
            if int(incoming) > 0:
                msg += f" ({incoming} arriving {item.get('restock_date')})"
            warnings.append(msg)
    return warnings


def create_empty_cart():
    """Return a fresh multi-line quote/order cart container."""
    return {'items': [], 'warnings': []}


def add_line_to_cart(cart, product_dict, quantity, package_label=None):
    """
    Add or merge a SKU line into a multi-line cart and refresh ATP warnings.

    If `product_dict['id']` already exists in `cart['items']`, quantities are
    summed and distinct package labels are joined with `', '`.

    Args:
        cart (dict): Active cart dict (`{'items': [...], 'warnings': [...]}`).
        product_dict (dict): Product dictionary (e.g., from `fetch_product_for_cart()`).
        quantity (float | int): Positive quantity to add.
        package_label (str | None): Optional package source label.

    Returns:
        bool: True if added/merged cleanly, False on invalid quantity or item.
    """
    if not product_dict or 'id' not in product_dict:
        print("[!] Invalid product record.")
        return False
    if isinstance(quantity, bool):
        print("[!] Quantity must be a positive number.")
        return False
    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        print("[!] Quantity must be a positive number.")
        return False
    if qty <= 0:
        print("[!] Quantity must be greater than zero.")
        return False

    target_id = int(product_dict['id'])
    label = (package_label or "Standalone").strip()

    for existing in cart['items']:
        if int(existing['id']) == target_id:
            existing['quantity'] = float(existing['quantity']) + qty
            existing_labels = [p.strip() for p in (existing.get('package_label') or "").split(",") if p.strip()]
            if label and label not in existing_labels:
                existing_labels.append(label)
                existing['package_label'] = ", ".join(existing_labels)
            cart['warnings'] = rebuild_cart_warnings(cart['items'])
            return True

    new_line = dict(product_dict)
    new_line['id'] = target_id
    new_line['quantity'] = qty
    new_line['package_label'] = label
    cart['items'].append(new_line)
    cart['warnings'] = rebuild_cart_warnings(cart['items'])
    return True


def add_package_to_cart(cart, quote_data, package_label=None):
    """
    Convert an estimated job package into cart lines and merge them into `cart`.

    Returns:
        int: Number of package lines added or merged.
    """
    lines = quote_to_cart_lines(quote_data, package_label=package_label)
    added = 0
    for line in lines:
        if add_line_to_cart(cart, line, line['quantity'], package_label=line.get('package_label')):
            added += 1
    return added


def calculate_cart_total(cart):
    """Compute the rounded monetary grand total across all lines in `cart`."""
    return round(
        sum(float(item['price']) * float(item['quantity']) for item in cart.get('items', [])),
        2,
    )


def display_cart(cart):
    """Render a formatted multi-line Quote/Order Cart table with stock alerts."""
    items = cart.get('items', [])
    print("\n" + "=" * 98)
    print(f"{'QUOTE / ORDER CART':^98}")
    print("=" * 98)
    if not items:
        print("  [Cart is empty — add a standalone SKU or estimated job package to begin.]")
        print("=" * 98 + "\n")
        return

    print(
        f"{'#':>2} | {'SKU':<7} | {'Item':<30} | {'Qty':>6} | {'Unit':<7} | "
        f"{'Unit $':>9} | {'Line Total':>11} | {'Package'}"
    )
    print("-" * 98)
    for idx, item in enumerate(items, start=1):
        desc = f"{item.get('name', '')} ({item.get('sub_type', '')})"[:30]
        line_total = float(item['price']) * float(item['quantity'])
        pkg = (item.get('package_label') or "Standalone")[:18]
        print(
            f"{idx:>2} | {item['id']:<7} | {desc:<30} | {item['quantity']:>6g} | "
            f"{str(item.get('unit', ''))[:7]:<7} | ${float(item['price']):>8,.2f} | "
            f"${line_total:>10,.2f} | {pkg}"
        )
    print("-" * 98)
    print(f"{'Grand Total:':>78} ${calculate_cart_total(cart):>11,.2f}")

    warnings = cart.get('warnings') or []
    if warnings:
        print("\n" + "!" * 20 + " STOCK ALERTS " + "!" * 20)
        for msg in warnings:
            print(msg)
        print("!" * 54)
    print("=" * 98 + "\n")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_contrasting_colors(product_id):
    """Return matching rule policy and available contrasting accessory sub-types for a hero SKU."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT p.sub_type, b.brand_name AS brand, c.category_name AS category
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            WHERE p.product_id = ?
        """, (product_id,))
        item = cursor.fetchone()
        if not item:
            return {'found': False, 'matching_rule': 'Required', 'hero_sub_type': None, 'colors': []}

        rule = get_color_matching_rule(cursor, item['category'])
        colors = []
        if rule == 'Optional':
            cursor.execute("""
                SELECT DISTINCT p.sub_type
                FROM products p
                JOIN brands b ON p.brand_id = b.brand_id
                JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
                JOIN categories c ON sc.category_id = c.category_id
                WHERE c.category_name = ? AND b.brand_name = ?
                  AND sc.sub_category_name != 'Hero' AND p.sub_type != 'Universal'
                ORDER BY p.sub_type ASC
            """, (item['category'], item['brand']))
            colors = [r['sub_type'] for r in cursor.fetchall()]
        return {
            'found': True,
            'matching_rule': rule,
            'hero_sub_type': item['sub_type'],
            'colors': colors,
            'has_estimator': estimators.has_estimator(item['category']),
            'category': item['category'],
        }
    except sqlite3.Error:
        return {'found': False, 'matching_rule': 'Required', 'hero_sub_type': None, 'colors': []}
    finally:
        if connection:
            connection.close()


def build_quote_package(
    product_id,
    mode=1,
    hero_qty=None,
    site_specs=None,
    accessory_sub_type=None,
    custom_counts=None,
):
    """
    Pure UI-agnostic quote package builder supporting all 4 calculation modes.

    Args:
        product_id (int | str): Hero SKU ID.
        mode (int): 1=Standard BOM, 2=Site-Specific estimator, 3=Custom counts, 4=Hero-only.
        hero_qty (float | None): Required for modes 1, 3, and 4.
        site_specs (dict | None): Job-site measurement dict required for mode 2.
        accessory_sub_type (str | None): Optional contrasting accessory sub-type.
        custom_counts (dict | None): Mapping of `{product_id: qty}` for mode 3.

    Returns:
        dict: `{'ok': bool, 'quote': dict|None, 'lines': list[dict], 'total': float, 'message': str}`.
    """
    try:
        mode_int = int(mode)
    except (TypeError, ValueError):
        return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Invalid calculation mode.'}
    if mode_int not in (1, 2, 3, 4):
        return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Mode must be 1, 2, 3, or 4.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT p.product_id as id, b.brand_name as brand, c.category_name as category,
                   sc.sub_category_name as sub_category, p.product_name as name,
                   p.sub_type, p.unit, p.unit_price as price,
                   p.base_cost, p.avg_freight_cost,
                   i.quantity_on_hand as inventory, i.quantity_allocated as allocated,
                   i.quantity_incoming as incoming, i.expected_restock_date as restock_date
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE p.product_id = ?
        """, (product_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': f"Product #{product_id} not found."}

        item = dict(row)
        rule = get_color_matching_rule(cursor, item['category'])
        acc_sub = accessory_sub_type.strip() if (rule == 'Optional' and isinstance(accessory_sub_type, str) and accessory_sub_type.strip()) else item['sub_type']

        sql_acc_base = """
            SELECT p.product_id as id, b.brand_name as brand, p.product_name as name,
                   p.unit_price as price, p.base_cost, p.avg_freight_cost,
                   i.quantity_on_hand as inventory, i.quantity_allocated as allocated,
                   i.quantity_incoming as incoming, i.expected_restock_date as restock_date,
                   sc.sub_category_name as sub_category, p.unit, p.sub_type
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE c.category_name = ? AND b.brand_name = ? AND (p.sub_type = ? OR p.sub_type = 'Universal')
        """

        final_accessories = []
        if mode_int == 4:
            if hero_qty is None or float(hero_qty) <= 0:
                return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Hero quantity must be greater than zero.'}
            final_hero_qty = float(hero_qty)
            final_accessories = "None"
        elif mode_int == 1:
            if hero_qty is None or float(hero_qty) <= 0:
                return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Hero quantity must be greater than zero.'}
            final_hero_qty = float(hero_qty)
            cursor.execute(
                sql_acc_base + " AND sc.sub_category_name IN (SELECT required_accessory FROM requirements WHERE category = ?)",
                (item['category'], item['brand'], acc_sub, item['category']),
            )
            for acc_row in cursor.fetchall():
                acc = dict(acc_row)
                cursor.execute(
                    "SELECT quantity_multiplier FROM requirements WHERE category = ? AND required_accessory = ?",
                    (item['category'], acc['sub_category']),
                )
                mult_row = cursor.fetchone()
                acc['quantity_multiplier'] = float(mult_row['quantity_multiplier']) if mult_row else 0.0
                if acc['quantity_multiplier'] > 0:
                    final_accessories.append(acc)
        elif mode_int == 2:
            est = estimators.get_estimator(item['category'])
            if not est:
                return {
                    'ok': False, 'quote': None, 'lines': [], 'total': 0.0,
                    'message': f"No site-specific estimator registered for '{item['category']}'.",
                }
            final_hero_qty, site_mults = est.estimate(site_specs or {})
            if final_hero_qty <= 0:
                return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Estimated quantity must be greater than zero.'}
            cursor.execute(
                sql_acc_base + " AND sc.sub_category_name != 'Hero'",
                (item['category'], item['brand'], acc_sub),
            )
            for acc_row in cursor.fetchall():
                acc = dict(acc_row)
                acc['quantity_multiplier'] = float(site_mults.get(acc['sub_category'], 0.0))
                if acc['quantity_multiplier'] > 0:
                    final_accessories.append(acc)
        else:  # mode_int == 3
            if hero_qty is None or float(hero_qty) <= 0:
                return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': 'Hero quantity must be greater than zero.'}
            final_hero_qty = float(hero_qty)
            counts_map = {str(k): float(v) for k, v in (custom_counts or {}).items()}
            cursor.execute(
                sql_acc_base + " AND sc.sub_category_name != 'Hero'",
                (item['category'], item['brand'], acc_sub),
            )
            for acc_row in cursor.fetchall():
                acc = dict(acc_row)
                qty_val = counts_map.get(str(acc['id']), 0.0)
                if qty_val > 0:
                    acc['quantity_multiplier'] = qty_val / final_hero_qty
                    final_accessories.append(acc)

        warnings = rebuild_stock_warnings(item, final_hero_qty, final_accessories)
        quote_payload = {
            'hero': item,
            'quantity': final_hero_qty,
            'accessories': final_accessories,
            'warnings': warnings,
        }
        lines = quote_to_cart_lines(quote_payload)
        total = round(sum(float(ln['price']) * float(ln['quantity']) for ln in lines), 2)
        return {'ok': True, 'quote': quote_payload, 'lines': lines, 'total': total, 'message': 'Quote package built.'}
    except (TypeError, ValueError) as e:
        return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': f"Invalid numeric value: {e}"}
    except sqlite3.Error as e:
        return {'ok': False, 'quote': None, 'lines': [], 'total': 0.0, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_product_uom_options(product_row):
    """
    Build structured selling Unit of Measure (UOM) options for a product.

    Always allows the product's base `unit` (`conversion_to_base=1.0`). Adds
    common building-supply conversion alternatives and explicitly flags
    disallowed units (e.g., selling `'Ceiling Tiles'` by individual `'Piece'`
    when sold strictly by `'Carton'`) so UIs can grey them out with reasons.
    """
    base_unit = str(product_row.get('unit') or 'Unit').strip()
    cat = str(product_row.get('category_name') or product_row.get('category') or '').strip().lower()
    units_per_pallet = int(product_row.get('units_per_pallet') or 0)
    raw_allowed = product_row.get('allowed_units')

    # Smart domain candidate units relative to the product's base selling unit
    base_lower = base_unit.lower()
    candidates = [{'unit': base_unit, 'conversion_to_base': 1.0, 'default_allowed': True, 'reason': ''}]

    if base_lower == 'carton' or 'ceiling' in cat:
        candidates.append({
            'unit': 'Piece', 'conversion_to_base': 1.0, 'default_allowed': False,
            'reason': 'Sold by full carton only — individual pieces not permitted.',
        })
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})
    elif base_lower == 'bundle':
        candidates.append({'unit': 'Square', 'conversion_to_base': 3.0, 'default_allowed': True, 'reason': '1 Square = 3 Bundles'})
        candidates.append({'unit': 'Piece', 'conversion_to_base': 1.0, 'default_allowed': False, 'reason': 'Sold by full bundle or square only.'})
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})
    elif base_lower == 'square':
        candidates.append({'unit': 'Box', 'conversion_to_base': 0.5, 'default_allowed': True, 'reason': '1 Box = 0.5 Square'})
        candidates.append({'unit': 'Piece', 'conversion_to_base': 1.0, 'default_allowed': False, 'reason': 'Sold by full square or box only.'})
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})
    elif base_lower in ('bag', 'roll', 'pail', 'bucket', 'box', 'case'):
        candidates.append({'unit': 'Piece', 'conversion_to_base': 1.0, 'default_allowed': False, 'reason': f'Sold by full {base_unit.lower()} only.'})
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})
    elif base_lower in ('pc', 'piece', 'panel', 'sheet', 'board', 'stick'):
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})
        candidates.append({'unit': 'Square', 'conversion_to_base': 1.0, 'default_allowed': False, 'reason': f'Sold per {base_unit}, not by square.'})
    else:
        if units_per_pallet > 0:
            candidates.append({'unit': 'Pallet', 'conversion_to_base': float(units_per_pallet), 'default_allowed': True, 'reason': f'1 Pallet = {units_per_pallet} {base_unit}(s)'})

    explicit_allowed = None
    if raw_allowed and str(raw_allowed).strip():
        explicit_allowed = {u.strip().lower() for u in str(raw_allowed).split(',') if u.strip()}
        explicit_allowed.add(base_lower)

    options = []
    seen = set()
    for c in candidates:
        key = c['unit'].lower()
        if key in seen:
            continue
        seen.add(key)
        is_allowed = (key in explicit_allowed) if explicit_allowed is not None else c['default_allowed']
        reason = c['reason']
        if not is_allowed and not reason:
            reason = f"Not permitted for this item — allowed: {base_unit}" + (
                f", {', '.join(u.strip() for u in str(raw_allowed).split(',') if u.strip() and u.strip().lower() != base_lower)}"
                if raw_allowed else ""
            )
        options.append({
            'unit': c['unit'],
            'allowed': is_allowed,
            'conversion_to_base': c['conversion_to_base'],
            'reason': reason,
        })
    return options


def get_compatible_accessories(product_id, accessory_sub_type=None):
    """
    Return compatible non-Hero accessories for Mode 3 (Custom Accessories) quoting.

    Matches the hero product's brand and category plus either the target
    `accessory_sub_type` (for contrasting trim) or `'Universal'`.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT p.sub_type, b.brand_name AS brand, c.category_name AS category
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            WHERE p.product_id = ?
        """, (product_id,))
        hero = cursor.fetchone()
        if not hero:
            return []

        rule = get_color_matching_rule(cursor, hero['category'])
        target_sub = (
            accessory_sub_type.strip()
            if (rule == 'Optional' and isinstance(accessory_sub_type, str) and accessory_sub_type.strip())
            else hero['sub_type']
        )
        cursor.execute("""
            SELECT p.product_id, p.product_name, p.sub_type, p.unit, p.unit_price,
                   sc.sub_category_name AS sub_category,
                   i.quantity_on_hand, i.quantity_allocated
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE c.category_name = ? AND b.brand_name = ?
              AND sc.sub_category_name != 'Hero'
              AND (p.sub_type = ? OR p.sub_type = 'Universal')
            ORDER BY sc.sub_category_name ASC, p.product_name ASC
        """, (hero['category'], hero['brand'], target_sub))
        return [
            dict(r, available=max(0, int(r['quantity_on_hand'] or 0) - int(r['quantity_allocated'] or 0)))
            for r in cursor.fetchall()
        ]
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


