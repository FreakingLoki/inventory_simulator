"""
Precision Quoting & Accessory Calculation Engine.

Handles material estimation for building-product quotes across four calculation
modes (Standard, Site-Specific, Custom, and Skip). Automatically maps matching
or universal accessories based on category/brand/sub-type rules and surfaces
smart inventory shortage alerts with expected restock ETAs.
"""

import math
import sqlite3

# Path to the primary normalized SQLite database file
DB_FILE = 'wms_normalized.db'

# --- Industry-Standard Material Coverage & Estimation Constants ---
# Used by calculate_site_specific() to translate physical job-site dimensions
# into exact hero product quantities and accessory multipliers.

SIDING_FACTORS = {
    "stick_length": 12.5,         # Standard linear feet per piece of trim/channel
    "window_j_ft": 13.0,          # Average linear feet of J-Channel per window opening
    "window_finish_ft": 3.0,      # Average linear feet of Finish Trim per window
    "door_j_ft": 16.5,            # Average linear feet of J-Channel per door opening
    "gable_pitch_mult": 1.25,     # Pitch multiplier converting gable base width to slope length
    "sqft_per_square": 100.0,     # 1 "Square" of siding covers 100 sq ft
    "corner_post_length": 10.0,   # Standard length (ft) of a corner post
    "avg_wall_height": 9.0        # Assumed average wall height (ft) for corner post counts
}

ROOFING_FACTORS = {
    "bundle_per_square": 3.0,     # Standard 3 bundles of shingles per 100 sq ft square
    "ridge_cap_coverage": 30.0,   # Linear feet covered per bundle of ridge cap
    "starter_coverage": 100.0,    # Linear feet covered per roll/bundle of shingle starter
    "ice_water_sqft": 200.0,      # Square feet covered per roll of Ice & Water Shield
    "ice_water_width_ft": 3.0,    # Width (ft) of a single course of Ice & Water Shield
    "underlayment_sqft": 1000.0,  # Square feet covered per roll of synthetic underlayment
    "sqft_per_square": 100.0      # 1 "Square" of roofing covers 100 sq ft
}

SHEETROCK_FACTORS = {
    "sqft_per_panel": 32.0,       # Standard 4x8 drywall sheet covers 32 sq ft
    "tape_coverage": 50.0,        # Sq ft of wall coverage per roll of mesh tape
    "screws_sqft_per_pound": 150, # Sq ft covered per box/pound of drywall screws
    "mud_sqft_per_pail": 600      # Sq ft covered per bucket/pail of joint compound
}

INSULATION_FACTORS = {
    "sqft_per_bag": 50.0,         # Sq ft covered per bag of batt/loose insulation
    "sqft_per_board": 32.0,       # Sq ft covered per rigid foamboard sheet
    "sqft_per_roll": 100.0,       # Sq ft covered per roll of poly barrier or fabric backing
    "sqft_per_wire_box": 200      # Sq ft supported per box of insulation support wires
}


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
    Collect category-specific job-site measurements from the user.

    Prompts only for the physical dimensions relevant to the selected product
    category (e.g., openings/corners for Siding, ridges/eaves/valleys for
    Roofing, or total square footage for Sheetrock and Insulation).

    Args:
        category (str): Top-level product category name.

    Returns:
        dict: Key-value mapping of numeric site measurements (defaulting to 0
              when left blank).
    """
    specs = {}
    if category == "Siding":
        print("\n--- Siding Site Details ---")
        specs['windows'] = int(input("Number of Windows: ") or 0)
        specs['doors'] = int(input("Number of Doors: ") or 0)
        specs['foundation_ft'] = float(input("Total Foundation Linear Feet: ") or 0)
        specs['gable_width'] = float(input("Total Width of Gable Bases (ft): ") or 0)
        specs['outside_corners'] = int(input("Number of Outside Corners: ") or 0)
        specs['inside_corners'] = int(input("Number of Inside Corners: ") or 0)
        specs['total_wall_sqft'] = float(input("Total Wall Square Footage: ") or 0)
    elif category == "Roofing":
        print("\n--- Roofing Site Details ---")
        specs['ridges_ft'] = float(input("Total Linear Feet of Ridges: ") or 0)
        specs['eaves_ft'] = float(input("Total Linear Feet of Eaves: ") or 0)
        specs['rakes_ft'] = float(input("Total Linear Feet of Rakes: ") or 0)
        specs['valleys_ft'] = float(input("Total Linear Feet of Valleys: ") or 0)
        specs['total_sqft'] = float(input("Total Roof Square Footage (Deck Area): ") or 0)
    elif category in ["Sheetrock", "Insulation"]:
        print(f"\n--- {category} Site Details ---")
        specs['total_sqft'] = float(input("Total Square Feet: ") or 0)
    return specs


def calculate_site_specific(category, hero_qty):
    """
    Compute hero quantity and per-hero accessory multipliers from site specs.

    Gathers job-site measurements via `get_site_specs()`, derives the required
    hero product count if not already provided, and converts exact accessory
    unit requirements into normalized multipliers (`accessory_units / hero_qty`)
    so downstream quote display and order submission use a uniform data shape.

    Args:
        category (str): Product category ('Siding', 'Roofing', 'Sheetrock', or 'Insulation').
        hero_qty (float | None): Pre-determined hero quantity, or None to derive
                                 from the entered square footage.

    Returns:
        tuple[float, dict[str, float]]: (final_hero_qty, calculated_results)
            where `calculated_results` maps each accessory sub-category name to
            its normalized quantity multiplier.
    """
    specs = get_site_specs(category)
    calculated_results = {}
    final_hero_qty = hero_qty

    if category == "Siding":
        # Derive squares of siding from total wall area if hero_qty wasn't supplied
        if final_hero_qty is None:
            final_hero_qty = math.ceil(specs['total_wall_sqft'] / SIDING_FACTORS['sqft_per_square'])
        if final_hero_qty <= 0:
            print("[!] Total wall square footage must be greater than zero.")
            return 0, {}

        # J-Channel covers windows, doors, and sloped gable edges
        total_j_ft = (specs['windows'] * SIDING_FACTORS['window_j_ft']) + (
                    specs['doors'] * SIDING_FACTORS['door_j_ft']) + (
                                 specs['gable_width'] * SIDING_FACTORS['gable_pitch_mult'])
        calculated_results['J-Channel'] = math.ceil(total_j_ft / SIDING_FACTORS['stick_length']) / final_hero_qty

        # Finish Trim covers window sills/tops and top-of-wall perimeter
        calculated_results['Finish Trim'] = math.ceil(
            ((specs['windows'] * SIDING_FACTORS['window_finish_ft']) + specs['foundation_ft']) / SIDING_FACTORS[
                'stick_length']) / final_hero_qty

        # Corner posts scale by wall height relative to standard post length
        posts = math.ceil(SIDING_FACTORS['avg_wall_height'] / SIDING_FACTORS['corner_post_length'])
        calculated_results['Outside Corner Post'] = (specs['outside_corners'] * posts) / final_hero_qty
        calculated_results['Inside Corner Post'] = (specs['inside_corners'] * posts) / final_hero_qty

        # Starter Strip runs along the foundation perimeter
        calculated_results['Starter Strip'] = math.ceil(
            specs['foundation_ft'] / SIDING_FACTORS['stick_length']) / final_hero_qty

    elif category == "Roofing":
        # Convert roof deck square footage into shingle bundles (3 bundles per square)
        if final_hero_qty is None:
            final_hero_qty = math.ceil(
                (specs['total_sqft'] / ROOFING_FACTORS['sqft_per_square']) * ROOFING_FACTORS['bundle_per_square'])
        if final_hero_qty <= 0:
            print("[!] Total roof square footage must be greater than zero.")
            return 0, {}

        calculated_results['Ridge Cap'] = math.ceil(
            specs['ridges_ft'] / ROOFING_FACTORS['ridge_cap_coverage']) / final_hero_qty
        calculated_results['Shingle Starter'] = math.ceil(
            (specs['eaves_ft'] + specs['rakes_ft']) / ROOFING_FACTORS['starter_coverage']) / final_hero_qty

        # Ice & Water Shield: 2 courses (6 ft) along eaves plus 1 course (3 ft) in valleys
        total_ice_water_sqft = (specs['eaves_ft'] * 6.0) + (specs['valleys_ft'] * 3.0)
        calculated_results['Ice and Water Shield'] = math.ceil(
            total_ice_water_sqft / ROOFING_FACTORS['ice_water_sqft']) / final_hero_qty

        # Synthetic Underlayment covers the remaining roof deck not covered by Ice & Water
        remaining_area = max(0, specs['total_sqft'] - total_ice_water_sqft)
        calculated_results['Synthetic Underlayment'] = math.ceil(
            remaining_area / ROOFING_FACTORS['underlayment_sqft']) / final_hero_qty

    elif category == "Sheetrock":
        if final_hero_qty is None:
            final_hero_qty = math.ceil(specs['total_sqft'] / SHEETROCK_FACTORS['sqft_per_panel'])
        if final_hero_qty <= 0:
            print("[!] Total square footage must be greater than zero.")
            return 0, {}
        calculated_results['Screws'] = math.ceil(
            specs['total_sqft'] / SHEETROCK_FACTORS['screws_sqft_per_pound']) / final_hero_qty
        calculated_results['Mud'] = math.ceil(
            specs['total_sqft'] / SHEETROCK_FACTORS['mud_sqft_per_pail']) / final_hero_qty
        calculated_results['Tape'] = math.ceil(
            specs['total_sqft'] / SHEETROCK_FACTORS['tape_coverage']) / final_hero_qty

    elif category == "Insulation":
        if final_hero_qty is None:
            final_hero_qty = math.ceil(specs['total_sqft'] / INSULATION_FACTORS['sqft_per_bag'])
        if final_hero_qty <= 0:
            print("[!] Total square footage must be greater than zero.")
            return 0, {}
        calculated_results['6-mil Poly Vapor Barrier'] = math.ceil(
            specs['total_sqft'] / INSULATION_FACTORS['sqft_per_roll']) / final_hero_qty
        calculated_results['Insulation Fabric Backing'] = math.ceil(
            specs['total_sqft'] / INSULATION_FACTORS['sqft_per_roll']) / final_hero_qty
        calculated_results['Insulation Support Wires'] = math.ceil(
            specs['total_sqft'] / INSULATION_FACTORS['sqft_per_wire_box']) / final_hero_qty

    return final_hero_qty, calculated_results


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
        connection = sqlite3.connect(DB_FILE)
        connection.row_factory = sqlite3.Row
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
