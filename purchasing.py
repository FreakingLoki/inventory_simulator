"""
Purchasing & Inventory Replenishment Module.

Provides relational Purchase Order (PO) lifecycle management and threshold-based
stock replenishment:
    - Reorder-point evaluation across on-hand, allocated, and incoming inventory
      (`get_low_stock_products`, `display_replenishment_report`, `update_reorder_point`).
    - Automated brand-grouped replenishment PO generation (`auto_generate_replenishment_pos`)
      and interactive manual PO creation (`generate_po_interactive`, `create_purchase_order`).
    - Multi-line PO receiving with moving-average freight cost tracking and automatic
      `inventory_status.quantity_incoming` / `expected_restock_date` pipeline sync
      (`receive_purchase_order`, `sync_incoming_pipeline`).
    - PO directory queries, line-item detail sheets, cancellation safeguards, and
      the interactive Purchasing CLI submenu (`purchasing_menu`).
"""

import sqlite3
from datetime import datetime, timedelta
import auditing
import auth
import database

EXPENSE_CATEGORIES = (
    'Warehouse Consumables',
    'Packaging & Pallets',
    'Office Supplies',
    'Safety & PPE',
    'Equipment & Maintenance',
    'Other Expense',
)
EXPENSE_DEPARTMENTS = (
    'Warehouse', 'Fulfillment', 'Office & Admin', 'Sales', 'Finance', 'Facilities',
)
VALID_EXPENSE_STATUSES = ('PENDING_APPROVAL', 'APPROVED', 'RECEIVED', 'REJECTED', 'CANCELLED')
VALID_AP_STATUSES = ('UNBILLED', 'OPEN_AP', 'PAID')


def _validate_iso_date(date_text):
    """Validate that `date_text` is formatted as YYYY-MM-DD and return it, or None."""
    try:
        datetime.strptime(date_text, "%Y-%m-%d")
        return date_text
    except (TypeError, ValueError):
        return None


def sync_incoming_pipeline(cursor, product_id):
    """
    Reconcile `inventory_status` incoming qty and earliest ETA from active PO lines.

    Queries remaining undelivered quantities (`quantity_ordered - quantity_received`)
    across all `'OPEN'` and `'PARTIAL'` purchase orders for `product_id`, then
    writes the summed `quantity_incoming` and earliest `expected_restock_date`
    (or `NULL` when nothing remains on order) onto `inventory_status`.

    Args:
        cursor (sqlite3.Cursor): Active database cursor inside an open transaction.
        product_id (int | str): Catalog ID of the product to synchronize.
    """
    cursor.execute("""
        SELECT
            COALESCE(SUM(pi.quantity_ordered - pi.quantity_received), 0) AS total_incoming,
            MIN(po.expected_delivery_date) AS earliest_eta
        FROM po_items pi
        JOIN purchase_orders po ON pi.po_number = po.po_number
        WHERE pi.product_id = ?
          AND po.status IN ('OPEN', 'PARTIAL')
          AND pi.quantity_ordered > pi.quantity_received
    """, (product_id,))
    total_incoming, earliest_eta = cursor.fetchone()

    cursor.execute("""
        UPDATE inventory_status
        SET quantity_incoming = ?,
            expected_restock_date = ?
        WHERE product_id = ?
    """, (total_incoming, earliest_eta if total_incoming > 0 else None, product_id))


def get_low_stock_products(include_incoming=True):
    """
    Identify SKUs whose net inventory position is below their configured reorder point.

    Calculates `net_available = quantity_on_hand - quantity_allocated` and
    `inventory_position = net_available + quantity_incoming`. Depending on
    `include_incoming`, flags items where `metric < reorder_point` (or where
    unallocated stock is already negative/backordered with `metric <= 0`).

    Args:
        include_incoming (bool): When True (default), evaluates total incoming
                                 pipeline before recommending reorders; when False,
                                 evaluates unallocated floor stock only.

    Returns:
        list[dict]: Flagged SKUs sorted by urgency (`BACKORDERED`, `OUT OF STOCK`,
                    `LOW STOCK`), deficit relative to reorder point, and product ID.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT
                p.product_id,
                p.brand_id,
                b.brand_name,
                c.category_name,
                sc.sub_category_name,
                p.product_name,
                p.sub_type,
                p.unit,
                p.base_cost,
                i.quantity_on_hand,
                i.quantity_allocated,
                i.quantity_incoming,
                i.reorder_point,
                pv.brand_id AS pref_brand_id,
                pvb.brand_name AS pref_brand_name,
                pv.vendor_cost AS pref_vendor_cost,
                pv.lead_time_days AS pref_lead_time_days,
                (
                    SELECT COUNT(*)
                    FROM product_vendors pv2
                    WHERE pv2.product_id = p.product_id
                      AND pv2.brand_id != p.brand_id
                ) AS alt_vendor_count
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            LEFT JOIN product_vendors pv ON p.product_id = pv.product_id AND pv.is_preferred = 1
            LEFT JOIN brands pvb ON pv.brand_id = pvb.brand_id
            ORDER BY p.product_id ASC
        """)
        rows = cursor.fetchall()

        flagged = []
        for row in rows:
            on_hand = row['quantity_on_hand'] or 0
            allocated = row['quantity_allocated'] or 0
            incoming = row['quantity_incoming'] or 0
            reorder_pt = row['reorder_point'] if row['reorder_point'] is not None else 20

            net_available = on_hand - allocated
            inventory_position = net_available + incoming
            metric = inventory_position if include_incoming else net_available

            if metric < reorder_pt or (net_available < 0 and metric <= 0):
                # Target restock level is 2x reorder point for healthy buffer depth
                suggested_qty = max(1, (reorder_pt * 2) - metric)
                if net_available < 0:
                    urgency = 'BACKORDERED'
                elif on_hand == 0:
                    urgency = 'OUT OF STOCK'
                else:
                    urgency = 'LOW STOCK'

                pref_bid = row['pref_brand_id']
                effective_brand_id = int(pref_bid) if pref_bid is not None else row['brand_id']
                effective_brand_name = row['pref_brand_name'] if pref_bid is not None else row['brand_name']
                effective_cost = float(row['pref_vendor_cost'] if pref_bid is not None else (row['base_cost'] or 0.0))
                pref_lead = int(row['pref_lead_time_days']) if row['pref_lead_time_days'] is not None else 14

                flagged.append({
                    'product_id': row['product_id'],
                    'brand_id': effective_brand_id,
                    'brand_name': effective_brand_name,
                    'catalog_brand_id': row['brand_id'],
                    'catalog_brand_name': row['brand_name'],
                    'category_name': row['category_name'],
                    'sub_category_name': row['sub_category_name'],
                    'product_name': row['product_name'],
                    'sub_type': row['sub_type'],
                    'unit': row['unit'],
                    'base_cost': effective_cost,
                    'preferred_lead_time_days': pref_lead,
                    'alternate_vendor_count': int(row['alt_vendor_count'] or 0),
                    'using_alternate_vendor': bool(pref_bid is not None and int(pref_bid) != int(row['brand_id'])),
                    'quantity_on_hand': on_hand,
                    'quantity_allocated': allocated,
                    'net_available': net_available,
                    'quantity_incoming': incoming,
                    'inventory_position': inventory_position,
                    'metric': metric,
                    'reorder_point': reorder_pt,
                    'suggested_order_qty': suggested_qty,
                    'urgency': urgency,
                })

        urgency_rank = {'BACKORDERED': 0, 'OUT OF STOCK': 1, 'LOW STOCK': 2}
        flagged.sort(
            key=lambda item: (
                urgency_rank[item['urgency']],
                item['metric'] - item['reorder_point'],
                item['product_id'],
            )
        )
        return flagged
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def display_replenishment_report():
    """Display the low-stock replenishment report with suggested reorder quantities."""
    items = get_low_stock_products(include_incoming=True)
    print("\n--- Low-Stock Replenishment Report ---")
    if not items:
        print("All SKUs are above their reorder points (considering incoming PO pipeline).")
        return

    print(
        f"{'ID':<7} | {'Brand':<15} | {'Product':<28} | {'OnHand':>6} | {'Alloc':>5} | "
        f"{'Incom':>5} | {'Pos':>5} | {'ROP':>4} | {'Suggest':>7} | {'Status'}"
    )
    print("-" * 115)
    for item in items:
        label = f"{item['product_name']} ({item['sub_type']})"[:28]
        print(
            f"{item['product_id']:<7} | {item['brand_name'][:15]:<15} | {label:<28} | "
            f"{item['quantity_on_hand']:>6} | {item['quantity_allocated']:>5} | "
            f"{item['quantity_incoming']:>5} | {item['inventory_position']:>5} | "
            f"{item['reorder_point']:>4} | {item['suggested_order_qty']:>7} | {item['urgency']}"
        )


def create_purchase_order(brand_id, items, expected_delivery_date, order_date=None, created_by=None):
    """
    Validate inputs and persist a new Purchase Order with line items atomically.

    All line items must belong to the specified vendor `brand_id`. Duplicate
    product entries in `items` are merged cleanly, missing unit costs default
    to `products.base_cost`, and `inventory_status` incoming pipelines are synced
    for every ordered SKU inside the same transaction.

    Args:
        brand_id (int): Vendor brand ID from `brands`.
        items (list[dict]): Line specs containing `product_id`, `quantity_ordered`,
                            and optional `unit_cost`.
        expected_delivery_date (str): Expected delivery date in `'YYYY-MM-DD'`.
        order_date (str | None): Optional order date (`'YYYY-MM-DD'`); defaults to today.

    Returns:
        int | None: Newly assigned `po_number` on success, or None if validation fails.
    """
    if not items:
        print("[!] Cannot create a purchase order without line items.")
        return None

    if not _validate_iso_date(expected_delivery_date):
        print("[!] Invalid expected delivery date. Use YYYY-MM-DD format.")
        return None

    resolved_order_date = order_date if order_date is not None else datetime.now().strftime("%Y-%m-%d")
    if not _validate_iso_date(resolved_order_date):
        print("[!] Invalid order date. Use YYYY-MM-DD format.")
        return None

    # Validate line items and merge duplicate product rows
    merged_lines = {}
    for entry in items:
        try:
            pid = int(entry['product_id'])
            qty = entry['quantity_ordered']
            if isinstance(qty, bool) or int(qty) != float(qty):
                raise ValueError
            qty = int(qty)
        except (KeyError, TypeError, ValueError):
            print("[!] Invalid purchase order item specification.")
            return None

        if qty <= 0:
            print(f"[!] Order quantity for Product #{pid} must be greater than zero.")
            return None

        raw_cost = entry.get('unit_cost')
        if raw_cost is not None:
            try:
                raw_cost = float(raw_cost)
            except (TypeError, ValueError):
                print(f"[!] Invalid unit cost for Product #{pid}.")
                return None
            if raw_cost < 0:
                print(f"[!] Unit cost for Product #{pid} cannot be negative.")
                return None

        if pid in merged_lines:
            merged_lines[pid]['quantity_ordered'] += qty
            if raw_cost is not None:
                merged_lines[pid]['unit_cost'] = raw_cost
        else:
            merged_lines[pid] = {'quantity_ordered': qty, 'unit_cost': raw_cost}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Verify vendor brand exists
        cursor.execute("SELECT brand_id FROM brands WHERE brand_id = ?", (brand_id,))
        if not cursor.fetchone():
            print(f"[!] Brand ID #{brand_id} not found.")
            return None

        # Verify each product exists and belongs to the selected brand; default unit_cost
        resolved_lines = []
        for pid, line in merged_lines.items():
            cursor.execute(
                "SELECT brand_id, base_cost FROM products WHERE product_id = ?",
                (pid,),
            )
            prod_row = cursor.fetchone()
            if not prod_row:
                print(f"[!] Product ID #{pid} not found in catalog.")
                return None

            prod_brand_id, catalog_base_cost = prod_row
            cursor.execute(
                "SELECT vendor_cost FROM product_vendors WHERE product_id = ? AND brand_id = ?",
                (pid, int(brand_id)),
            )
            pv_row = cursor.fetchone()
            if prod_brand_id != int(brand_id) and pv_row is None:
                print(
                    f"[!] Product ID #{pid} does not belong to Brand ID #{brand_id} "
                    f"(and is not an approved alternate vendor)."
                )
                return None

            default_cost = float(pv_row[0]) if pv_row is not None else float(catalog_base_cost or 0.0)
            unit_cost = line['unit_cost'] if line['unit_cost'] is not None else default_cost
            resolved_lines.append((pid, line['quantity_ordered'], round(unit_cost, 2)))

        # Assign sequential PO numbers starting from 5001
        cursor.execute("SELECT COALESCE(MAX(po_number), 5000) + 1 FROM purchase_orders")
        po_number = cursor.fetchone()[0]

        actor = created_by if created_by else auth.get_current_username()
        cursor.execute("""
            INSERT INTO purchase_orders (po_number, brand_id, order_date, expected_delivery_date, status, total_freight_cost, created_by)
            VALUES (?, ?, ?, ?, 'OPEN', 0.0, ?)
        """, (po_number, int(brand_id), resolved_order_date, expected_delivery_date, actor))

        for pid, qty, unit_cost in resolved_lines:
            cursor.execute("""
                INSERT INTO po_items (po_number, product_id, quantity_ordered, quantity_received, unit_cost)
                VALUES (?, ?, ?, 0, ?)
            """, (po_number, pid, qty, unit_cost))
            sync_incoming_pipeline(cursor, pid)

        connection.commit()
        return po_number
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Purchase Order cancelled.\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def generate_po_interactive():
    """Interactively create a vendor Purchase Order for one brand."""
    print("\n--- Create Manual Purchase Order ---")
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT brand_id, brand_name FROM brands ORDER BY brand_id ASC")
        brands = cursor.fetchall()
        if not brands:
            print("[!] No brands found in the catalog.")
            return None

        print("Available Brands:")
        for b in brands:
            print(f"  {b['brand_id']:>3}: {b['brand_name']}")

        brand_input = input("\nEnter Brand ID or Brand Name: ").strip()
        selected_brand = None
        if brand_input.isdigit():
            target_id = int(brand_input)
            selected_brand = next((b for b in brands if b['brand_id'] == target_id), None)
        if not selected_brand:
            selected_brand = next(
                (b for b in brands if b['brand_name'].lower() == brand_input.lower()),
                None,
            )

        if not selected_brand:
            print(f"[!] Brand '{brand_input}' not found.")
            return None

        brand_id = selected_brand['brand_id']
        brand_name = selected_brand['brand_name']

        default_eta = (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
        eta_input = input(f"Enter expected delivery date (YYYY-MM-DD) [Default {default_eta}]: ").strip()
        expected_eta = eta_input if eta_input else default_eta
        if not _validate_iso_date(expected_eta):
            print("[!] Invalid date format. Expected YYYY-MM-DD.")
            return None

        # Collect PO line items belonging to the chosen brand
        draft_items = []
        while True:
            sku_raw = input("\nEnter Product ID to add (or 'done' to finish): ").strip()
            if sku_raw.lower() == 'done':
                break
            try:
                prod_id = int(sku_raw)
            except ValueError:
                print("[!] Invalid Product ID.")
                continue

            cursor.execute("""
                SELECT product_id, brand_id, product_name, sub_type, unit, base_cost
                FROM products
                WHERE product_id = ?
            """, (prod_id,))
            prod = cursor.fetchone()
            if not prod:
                print(f"[!] Product #{prod_id} not found.")
                continue
            cursor.execute(
                "SELECT vendor_cost FROM product_vendors WHERE product_id = ? AND brand_id = ?",
                (prod_id, brand_id),
            )
            pv_row = cursor.fetchone()
            if prod['brand_id'] != brand_id and pv_row is None:
                print(f"[!] Product #{prod_id} belongs to a different brand than '{brand_name}'.")
                continue

            default_cost = float(pv_row['vendor_cost'] if pv_row is not None else (prod['base_cost'] or 0.0))
            print(
                f"  Selected: {prod['product_name']} ({prod['sub_type']}) | "
                f"Unit: {prod['unit']} | Default Base Cost: ${default_cost:,.2f}"
            )

            try:
                qty = int(input("Enter quantity to order: ").strip())
                if qty <= 0:
                    print("[!] Quantity must be greater than zero.")
                    continue
            except ValueError:
                print("[!] Quantity must be a whole number.")
                continue

            cost_raw = input(f"Enter unit wholesale cost [Enter for ${default_cost:,.2f}]: ").strip()
            if cost_raw:
                try:
                    unit_cost = float(cost_raw)
                    if unit_cost < 0:
                        print("[!] Unit cost cannot be negative.")
                        continue
                except ValueError:
                    print("[!] Invalid unit cost.")
                    continue
            else:
                unit_cost = default_cost

            draft_items.append({
                'product_id': prod_id,
                'name': f"{prod['product_name']} ({prod['sub_type']})",
                'quantity_ordered': qty,
                'unit_cost': unit_cost,
            })

        if not draft_items:
            print("[-] No line items added. PO creation cancelled.")
            return None

        # Print draft summary and request confirmation
        subtotal = sum(line['quantity_ordered'] * line['unit_cost'] for line in draft_items)
        print(f"\nDraft Purchase Order Summary | Brand: {brand_name} | ETA: {expected_eta}")
        print("-" * 72)
        for line in draft_items:
            line_ext = line['quantity_ordered'] * line['unit_cost']
            print(
                f"  #{line['product_id']:<7} {line['name'][:32]:<32} "
                f"x {line['quantity_ordered']:<5} @ ${line['unit_cost']:,.2f} = ${line_ext:,.2f}"
            )
        print(f"Estimated Merchandise Total: ${subtotal:,.2f}")

        confirm = input("Submit Purchase Order? (y/n): ").strip().lower()
        if confirm != 'y':
            print("[-] Purchase Order discarded.")
            return None

        # Close read connection before opening write transaction inside create_purchase_order
        connection.close()
        connection = None

        po_number = create_purchase_order(brand_id, draft_items, expected_eta)
        if po_number:
            print(f"[SUCCESS] Purchase Order #{po_number} created for {brand_name} (ETA: {expected_eta}).")
        return po_number
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def auto_generate_replenishment_pos():
    """
    Generate vendor-grouped Purchase Orders for all SKUs below their reorder point.

    Inspects `get_low_stock_products(include_incoming=True)`, groups flagged
    items by brand so each supplier receives one consolidated PO, previews the
    projected quantities and wholesale spend, prompts for lead time and user
    confirmation, and persists all generated POs.

    Returns:
        list[int]: Newly created `po_number`s, or empty list if cancelled or no SKUs qualify.
    """
    low_stock = get_low_stock_products(include_incoming=True)
    print("\n--- Auto-Generate Replenishment Purchase Orders ---")
    if not low_stock:
        print("All SKUs are healthy! No replenishment Purchase Orders needed.")
        return []

    # Group flagged SKUs by vendor brand
    grouped = {}
    for item in low_stock:
        key = (item['brand_id'], item['brand_name'])
        grouped.setdefault(key, []).append(item)

    print("Proposed Vendor Purchase Orders:")
    print(f"{'Brand':<20} | {'SKUs':>5} | {'Total Units':>11} | {'Est. Wholesale Cost'}")
    print("-" * 65)
    for (brand_id, brand_name), items in grouped.items():
        total_units = sum(i['suggested_order_qty'] for i in items)
        est_cost = sum(i['suggested_order_qty'] * i['base_cost'] for i in items)
        print(f"{brand_name[:20]:<20} | {len(items):>5} | {total_units:>11} | ${est_cost:,.2f}")

    lead_raw = input("\nEnter vendor lead time in days [Default 14]: ").strip()
    if lead_raw:
        try:
            lead_days = int(lead_raw)
            if lead_days < 0:
                print("[!] Lead time cannot be negative.")
                return []
        except ValueError:
            print("[!] Invalid lead time. Must be a whole number of days.")
            return []
    else:
        lead_days = 14

    eta_date = (datetime.now() + timedelta(days=lead_days)).strftime("%Y-%m-%d")
    confirm = input(
        f"Generate {len(grouped)} Purchase Order(s) with ETA {eta_date}? (y/n): "
    ).strip().lower()
    if confirm != 'y':
        print("[-] Auto-replenishment cancelled.")
        return []

    created_pos = []
    for (brand_id, brand_name), items in grouped.items():
        po_items_payload = [
            {
                'product_id': i['product_id'],
                'quantity_ordered': i['suggested_order_qty'],
                'unit_cost': i['base_cost'],
            }
            for i in items
        ]
        po_num = create_purchase_order(brand_id, po_items_payload, eta_date)
        if po_num:
            created_pos.append(po_num)
            print(f"[SUCCESS] Created PO #{po_num} for {brand_name} ({len(items)} SKU(s), ETA: {eta_date}).")

    return created_pos


def get_purchase_orders(status_filter='ACTIVE'):
    """
    Query Purchase Order summary headers filtered by workflow status.

    Args:
        status_filter (str): `'ACTIVE'` (`OPEN` + `PARTIAL`), `'ALL'`, or an explicit
                             status (`'OPEN'`, `'PARTIAL'`, `'RECEIVED'`, `'CANCELLED'`).

    Returns:
        list[dict]: PO summary dictionaries ordered by expected delivery date and PO #.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        base_sql = """
            SELECT
                po.po_number,
                po.brand_id,
                b.brand_name,
                po.order_date,
                po.expected_delivery_date,
                po.status,
                po.total_freight_cost,
                po.received_date,
                COUNT(pi.po_item_id) AS line_count,
                COALESCE(SUM(pi.quantity_ordered), 0) AS total_ordered,
                COALESCE(SUM(pi.quantity_received), 0) AS total_received,
                COALESCE(SUM(pi.quantity_ordered * pi.unit_cost), 0.0) AS merchandise_total
            FROM purchase_orders po
            JOIN brands b ON po.brand_id = b.brand_id
            LEFT JOIN po_items pi ON po.po_number = pi.po_number
        """
        params = ()
        upper_filter = (status_filter or 'ACTIVE').upper()
        if upper_filter == 'ACTIVE':
            base_sql += " WHERE po.status IN ('OPEN', 'PARTIAL')"
        elif upper_filter != 'ALL':
            base_sql += " WHERE po.status = ?"
            params = (upper_filter,)

        base_sql += """
            GROUP BY po.po_number
            ORDER BY po.expected_delivery_date ASC, po.po_number ASC
        """
        cursor.execute(base_sql, params)
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def display_purchase_orders(status_filter='ACTIVE'):
    """Print a formatted table of Purchase Orders for the requested status filter."""
    pos = get_purchase_orders(status_filter=status_filter)
    label = "Active (OPEN / PARTIAL)" if status_filter.upper() == 'ACTIVE' else status_filter.upper()
    print(f"\n--- Purchase Orders ({label}) ---")
    if not pos:
        print(f"No {label.lower()} purchase orders found.")
        return

    print(
        f"{'PO #':<6} | {'Brand':<18} | {'Status':<9} | {'Order Date':<10} | "
        f"{'ETA':<10} | {'Lines':>5} | {'Rec/Ord':<11} | {'Merch Total'}"
    )
    print("-" * 96)
    for po in pos:
        rec_ord = f"{po['total_received']}/{po['total_ordered']}"
        print(
            f"{po['po_number']:<6} | {po['brand_name'][:18]:<18} | {po['status']:<9} | "
            f"{po['order_date']:<10} | {po['expected_delivery_date']:<10} | "
            f"{po['line_count']:>5} | {rec_ord:<11} | ${po['merchandise_total']:,.2f}"
        )


def get_po_details(po_number):
    """
    Fetch the header dictionary and line items list for a single Purchase Order.

    Args:
        po_number (int | str): Target Purchase Order number.

    Returns:
        tuple[dict | None, list[dict]]: `(header, lines)` or `(None, [])` if missing.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT po.*, b.brand_name
            FROM purchase_orders po
            JOIN brands b ON po.brand_id = b.brand_id
            WHERE po.po_number = ?
        """, (po_number,))
        header = cursor.fetchone()
        if not header:
            return None, []

        cursor.execute("""
            SELECT
                pi.po_item_id,
                pi.product_id,
                p.product_name,
                p.sub_type,
                p.unit,
                pi.quantity_ordered,
                pi.quantity_received,
                pi.unit_cost
            FROM po_items pi
            JOIN products p ON pi.product_id = p.product_id
            WHERE pi.po_number = ?
            ORDER BY pi.po_item_id ASC
        """, (po_number,))
        lines = [dict(row) for row in cursor.fetchall()]
        return dict(header), lines
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None, []
    finally:
        if connection:
            connection.close()


def display_po_details(po_number):
    """Display the formatted header, line breakdown, and landed cost totals for a PO."""
    header, lines = get_po_details(po_number)
    if not header:
        print(f"[!] Purchase Order #{po_number} not found.")
        return

    print("\n================================================================================")
    print(f" PURCHASE ORDER #{header['po_number']} | {header['brand_name']} | Status: {header['status']}")
    print("================================================================================")
    print(
        f" Order Date: {header['order_date']} | Expected ETA: {header['expected_delivery_date']} | "
        f"Received Date: {header['received_date'] or 'Pending'}"
    )
    print("-" * 80)
    print(f"{'SKU':<7} | {'Product':<30} | {'Ord':>5} | {'Rec':>5} | {'Rem':>5} | {'Cost':>8} | {'Line Total'}")
    print("-" * 80)

    merch_total = 0.0
    for line in lines:
        rem = max(0, line['quantity_ordered'] - line['quantity_received'])
        line_total = line['quantity_ordered'] * line['unit_cost']
        merch_total += line_total
        desc = f"{line['product_name']} ({line['sub_type']})"[:30]
        print(
            f"{line['product_id']:<7} | {desc:<30} | {line['quantity_ordered']:>5} | "
            f"{line['quantity_received']:>5} | {rem:>5} | ${line['unit_cost']:>7,.2f} | ${line_total:,.2f}"
        )

    freight_total = float(header['total_freight_cost'] or 0.0)
    print("-" * 80)
    print(f" Merchandise Subtotal : ${merch_total:,.2f}")
    print(f" Total Freight Billed : ${freight_total:,.2f}")
    print(f" Total Landed PO Cost : ${merch_total + freight_total:,.2f}")
    print("================================================================================\n")


def receive_purchase_order(po_number=None):
    """
    Receive dock deliveries against an open or partial Purchase Order.

    Prompts for received quantities per open line (0/blank skips a line),
    captures the shipment's outside carrier freight bill, updates each received
    SKU's moving-average `avg_freight_cost` (`(current_avg + freight_per_unit) / 2`),
    increments physical `quantity_on_hand` and `po_items.quantity_received`,
    transitions the PO status (`PARTIAL` vs. `RECEIVED`), and synchronizes
    `inventory_status.quantity_incoming` and `expected_restock_date`.

    Args:
        po_number (int | str | None): Optional PO number; prompts interactively when None.

    Returns:
        bool: True if at least one unit was received, False otherwise.
    """
    if po_number is None:
        display_purchase_orders(status_filter='ACTIVE')
        po_number = input("\nEnter PO # to receive: ").strip()

    connection = None
    try:
        po_id = int(po_number)
    except (TypeError, ValueError):
        print("[!] Invalid PO number. Must be a whole number.")
        return False

    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT po.po_number, po.status, b.brand_name
            FROM purchase_orders po
            JOIN brands b ON po.brand_id = b.brand_id
            WHERE po.po_number = ?
        """, (po_id,))
        po = cursor.fetchone()
        if not po:
            print(f"[!] Purchase Order #{po_id} not found.")
            return False

        if po['status'] not in ('OPEN', 'PARTIAL'):
            print(f"[!] Purchase Order #{po_id} cannot be received (Status: {po['status']}).")
            return False

        cursor.execute("""
            SELECT
                pi.po_item_id,
                pi.product_id,
                p.product_name,
                p.sub_type,
                pi.quantity_ordered,
                pi.quantity_received
            FROM po_items pi
            JOIN products p ON pi.product_id = p.product_id
            WHERE pi.po_number = ?
              AND pi.quantity_ordered > pi.quantity_received
            ORDER BY pi.po_item_id ASC
        """, (po_id,))
        open_lines = cursor.fetchall()

        if not open_lines:
            print(f"[-] Purchase Order #{po_id} has no remaining open quantities.")
            return False

        print(f"\n--- Receiving PO #{po_id} ({po['brand_name']}) ---")
        receipts = []
        for line in open_lines:
            remaining = line['quantity_ordered'] - line['quantity_received']
            raw_qty = input(
                f"#{line['product_id']} {line['product_name']} ({line['sub_type']}) "
                f"[Remaining: {remaining}] - Enter qty received [0 to skip]: "
            ).strip()
            if not raw_qty:
                qty = 0
            else:
                try:
                    qty = int(raw_qty)
                except ValueError:
                    print("[!] Invalid quantity. Must be a whole number. Receiving cancelled.")
                    return False

            if qty < 0:
                print("[!] Received quantity cannot be negative. Receiving cancelled.")
                return False

            if qty > 0:
                receipts.append((line['po_item_id'], line['product_id'], qty))

        total_received_units = sum(qty for _, _, qty in receipts)
        if total_received_units <= 0:
            print("[-] No units entered. Receiving cancelled.")
            return False

        freight_raw = input("Enter total outside carrier freight cost for this delivery: $").strip()
        try:
            freight_bill = float(freight_raw) if freight_raw else 0.0
        except ValueError:
            print("[!] Invalid freight amount. Receiving cancelled.")
            return False

        if freight_bill < 0:
            print("[!] Freight cost cannot be negative. Receiving cancelled.")
            return False

        freight_per_unit = (freight_bill / total_received_units) if freight_bill > 0 else 0.0

        # Apply line receipts, on-hand increments, and moving-average freight updates atomically
        for po_item_id, product_id, qty in receipts:
            cursor.execute("""
                SELECT quantity_on_hand FROM inventory_status WHERE product_id = ?
            """, (product_id,))
            qty_before = int(cursor.fetchone()[0] or 0)

            cursor.execute("""
                UPDATE po_items
                SET quantity_received = quantity_received + ?
                WHERE po_item_id = ?
            """, (qty, po_item_id))

            cursor.execute("""
                UPDATE inventory_status
                SET quantity_on_hand = quantity_on_hand + ?
                WHERE product_id = ?
            """, (qty, product_id))

            auditing.log_inventory_transaction(
                cursor,
                product_id,
                'PO_RECEIVE',
                qty,
                qty_before,
                qty_before + qty,
                reference_id=f"PO-{po_id}",
                notes=f"PO dock receipt ({po['brand_name']})",
            )

            if freight_bill > 0:
                cursor.execute("""
                    UPDATE products
                    SET avg_freight_cost = ((avg_freight_cost + ?) / 2)
                    WHERE product_id = ?
                """, (freight_per_unit, product_id))

        # Check whether any line on this PO still has remaining undelivered quantity
        cursor.execute("""
            SELECT COUNT(*)
            FROM po_items
            WHERE po_number = ? AND quantity_received < quantity_ordered
        """, (po_id,))
        remaining_open_lines = cursor.fetchone()[0]

        new_status = 'RECEIVED' if remaining_open_lines == 0 else 'PARTIAL'
        received_date = datetime.now().strftime("%Y-%m-%d") if new_status == 'RECEIVED' else None

        cursor.execute("""
            UPDATE purchase_orders
            SET total_freight_cost = total_freight_cost + ?,
                status = ?,
                received_date = COALESCE(?, received_date)
            WHERE po_number = ?
        """, (freight_bill, new_status, received_date, po_id))

        for _, product_id, _ in receipts:
            sync_incoming_pipeline(cursor, product_id)

        connection.commit()
        print(
            f"[SUCCESS] Received {total_received_units} unit(s) across {len(receipts)} line(s) "
            f"for PO #{po_id}. Status: {new_status}."
        )
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Receiving rolled back.\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def cancel_purchase_order(po_number):
    """
    Cancel an unreceived (`OPEN`) Purchase Order and update affected incoming pipelines.

    Partially received, already completed, or already cancelled Purchase Orders
    cannot be cancelled to preserve audit and receiving history.

    Args:
        po_number (int | str): Target Purchase Order number.

    Returns:
        bool: True if cancelled cleanly, False otherwise.
    """
    try:
        po_id = int(po_number)
    except (TypeError, ValueError):
        print("[!] Invalid PO number. Must be a whole number.")
        return False

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT po_number, status FROM purchase_orders WHERE po_number = ?", (po_id,))
        po = cursor.fetchone()
        if not po:
            print(f"[!] Purchase Order #{po_id} not found.")
            return False

        if po['status'] != 'OPEN':
            print(f"[!] Cannot cancel PO #{po_id} because its status is '{po['status']}'.")
            return False

        cursor.execute("""
            SELECT product_id, quantity_received
            FROM po_items
            WHERE po_number = ?
        """, (po_id,))
        lines = cursor.fetchall()
        if any(line['quantity_received'] > 0 for line in lines):
            print(f"[!] Cannot cancel PO #{po_id}: partial deliveries have already been received.")
            return False

        cursor.execute("UPDATE purchase_orders SET status = 'CANCELLED' WHERE po_number = ?", (po_id,))
        for line in lines:
            sync_incoming_pipeline(cursor, line['product_id'])

        connection.commit()
        print(f"[SUCCESS] Purchase Order #{po_id} has been CANCELLED.")
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def update_reorder_point():
    """Interactively update the minimum reorder threshold (`reorder_point`) for a SKU."""
    print("\n--- Update Product Reorder Point ---")
    try:
        product_id = int(input("Enter Product ID: ").strip())
    except ValueError:
        print("[!] Invalid Product ID. Must be a number.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT p.product_name, p.sub_type, i.quantity_on_hand, i.quantity_allocated, i.reorder_point
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE p.product_id = ?
        """, (product_id,))
        row = cursor.fetchone()
        if not row:
            print(f"[!] Product ID #{product_id} not found.")
            return

        print(
            f"Product #{product_id}: {row['product_name']} ({row['sub_type']}) | "
            f"On-Hand: {row['quantity_on_hand']} | Allocated: {row['quantity_allocated']} | "
            f"Current Reorder Point: {row['reorder_point']}"
        )

        try:
            new_rop = int(input("Enter new Reorder Point (>= 0): ").strip())
        except ValueError:
            print("[!] Invalid Reorder Point. Must be a whole number.")
            return

        if new_rop < 0:
            print("[!] Reorder Point cannot be negative.")
            return

        cursor.execute(
            "UPDATE inventory_status SET reorder_point = ? WHERE product_id = ?",
            (new_rop, product_id),
        )
        connection.commit()
        print(f"[SUCCESS] Reorder Point for Product #{product_id} updated to {new_rop}.")
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def purchasing_menu():
    """
    Display and handle the interactive Purchasing & Replenishment submenu.

    Loops until the user selects `'99'` to return to the Main Menu.
    """
    while True:
        print("\n --- Purchasing & Replenishment ---")
        print("01: Low-Stock Replenishment Report")
        print("02: Auto-Generate Replenishment POs")
        print("03: Create Manual Purchase Order")
        print("04: View Active Purchase Orders")
        print("05: View All Purchase Orders")
        print("06: View Purchase Order Details")
        print("07: Receive Purchase Order (Dock Delivery)")
        print("08: Cancel Open Purchase Order")
        print("09: Update Product Reorder Point")
        print("10: View / Add Approved SKU Suppliers")
        print("11: View / Submit Expense (Non-Inventory) POs")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                display_replenishment_report()
            case '02':
                auto_generate_replenishment_pos()
            case '03':
                generate_po_interactive()
            case '04':
                display_purchase_orders('ACTIVE')
            case '05':
                display_purchase_orders('ALL')
            case '06':
                po_num = input("Enter PO #: ").strip()
                display_po_details(po_num)
            case '07':
                receive_purchase_order()
            case '08':
                po_num = input("Enter PO # to cancel: ").strip()
                confirm = input(f"Confirm cancellation of PO #{po_num}? (y/n): ").strip().lower()
                if confirm == 'y':
                    cancel_purchase_order(po_num)
                else:
                    print("Cancellation aborted.")
            case '09':
                update_reorder_point()
            case '10':
                manage_product_vendors_cli()
            case '11':
                expense_po_cli()
            case '99':
                break
            case _:
                print("Invalid selection.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def set_reorder_point(product_id, new_rop, performed_by=None):
    """Update `inventory_status.reorder_point` for one SKU."""
    try:
        pid = int(product_id)
        if isinstance(new_rop, bool):
            raise ValueError
        rop = int(new_rop)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Product ID and reorder point must be whole numbers.'}
    if rop < 0:
        return {'ok': False, 'message': 'Reorder point cannot be negative.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT reorder_point FROM inventory_status WHERE product_id = ?", (pid,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Product #{pid} not found."}
        old_rop = int(row[0] if row[0] is not None else 20)
        cursor.execute("UPDATE inventory_status SET reorder_point = ? WHERE product_id = ?", (rop, pid))
        if old_rop != rop:
            auditing.log_audit_event(
                cursor, 'INVENTORY', pid, 'ROP_UPDATE',
                changes={'reorder_point': {'old': old_rop, 'new': rop}},
                actor=performed_by,
            )
        connection.commit()
        return {'ok': True, 'product_id': pid, 'reorder_point': rop, 'message': f"Reorder point updated to {rop}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def auto_create_replenishment_pos(lead_days=14, created_by=None):
    """Generate brand-grouped POs for all low-stock SKUs without CLI prompts."""
    try:
        if isinstance(lead_days, bool):
            raise ValueError
        days = int(lead_days)
    except (TypeError, ValueError):
        return {'ok': False, 'po_numbers': [], 'eta_date': None, 'message': 'Lead time must be a whole number.'}
    if days < 0:
        return {'ok': False, 'po_numbers': [], 'eta_date': None, 'message': 'Lead time cannot be negative.'}

    low_stock = get_low_stock_products(include_incoming=True)
    if not low_stock:
        return {'ok': True, 'po_numbers': [], 'eta_date': None, 'message': 'All SKUs are above reorder points.'}

    grouped = {}
    for item in low_stock:
        grouped.setdefault(item['brand_id'], []).append(item)

    eta_date = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
    created_pos = []
    for brand_id, items in grouped.items():
        payload = [
            {'product_id': i['product_id'], 'quantity_ordered': i['suggested_order_qty'], 'unit_cost': i['base_cost']}
            for i in items
        ]
        po_num = create_purchase_order(brand_id, payload, eta_date, created_by=created_by)
        if po_num:
            created_pos.append(int(po_num))

    return {
        'ok': True,
        'po_numbers': created_pos,
        'eta_date': eta_date,
        'message': f"Created {len(created_pos)} replenishment PO(s) with ETA {eta_date}.",
    }


def receive_po_lines(po_number, line_receipts, freight_bill=0.0, performed_by=None):
    """
    Receive specified dock quantities against an OPEN or PARTIAL PO atomically.

    Args:
        po_number (int | str): Target PO number.
        line_receipts (list[dict]): `[{'product_id': int, 'quantity': int}, ...]`.
        freight_bill (float): Outside carrier freight charge for this delivery.
        performed_by (str | None): Explicit operator username for ledger attribution.
    """
    try:
        po_id = int(po_number)
        freight = float(freight_bill or 0.0)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid PO number or freight amount.'}
    if freight < 0:
        return {'ok': False, 'message': 'Freight cost cannot be negative.'}
    if not line_receipts:
        return {'ok': False, 'message': 'At least one received line is required.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT po.po_number, po.status, b.brand_name
            FROM purchase_orders po
            JOIN brands b ON po.brand_id = b.brand_id
            WHERE po.po_number = ?
        """, (po_id,))
        po = cursor.fetchone()
        if not po:
            return {'ok': False, 'message': f"Purchase Order #{po_id} not found."}
        if po['status'] not in ('OPEN', 'PARTIAL'):
            return {'ok': False, 'message': f"PO #{po_id} cannot be received (Status: {po['status']})."}

        cursor.execute(
            "SELECT po_item_id, product_id, quantity_ordered, quantity_received FROM po_items WHERE po_number = ?",
            (po_id,),
        )
        po_lines = {int(r['product_id']): r for r in cursor.fetchall()}

        applied = []
        for entry in line_receipts:
            try:
                pid = int(entry['product_id'])
                qty = entry['quantity']
                if isinstance(qty, bool):
                    raise ValueError
                qty = int(qty)
            except (KeyError, TypeError, ValueError):
                return {'ok': False, 'message': 'Invalid line receipt specification.'}
            if qty < 0:
                return {'ok': False, 'message': f"Received quantity for Product #{pid} cannot be negative."}
            if qty == 0:
                continue
            if pid not in po_lines:
                return {'ok': False, 'message': f"Product #{pid} is not on PO #{po_id}."}
            applied.append((int(po_lines[pid]['po_item_id']), pid, qty))

        total_units = sum(q for _, _, q in applied)
        if total_units <= 0:
            return {'ok': False, 'message': 'No positive quantities provided to receive.'}

        freight_per_unit = (freight / total_units) if freight > 0 else 0.0
        for po_item_id, pid, qty in applied:
            cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = ?", (pid,))
            qty_before = int(cursor.fetchone()[0] or 0)
            cursor.execute("UPDATE po_items SET quantity_received = quantity_received + ? WHERE po_item_id = ?", (qty, po_item_id))
            cursor.execute("UPDATE inventory_status SET quantity_on_hand = quantity_on_hand + ? WHERE product_id = ?", (qty, pid))
            auditing.log_inventory_transaction(
                cursor, pid, 'PO_RECEIVE', qty, qty_before, qty_before + qty,
                reference_id=f"PO-{po_id}", notes=f"PO dock receipt ({po['brand_name']})",
                performed_by=performed_by,
            )
            if freight > 0:
                cursor.execute(
                    "UPDATE products SET avg_freight_cost = ((avg_freight_cost + ?) / 2) WHERE product_id = ?",
                    (freight_per_unit, pid),
                )

        cursor.execute(
            "SELECT COUNT(*) FROM po_items WHERE po_number = ? AND quantity_received < quantity_ordered",
            (po_id,),
        )
        still_open = cursor.fetchone()[0]
        new_status = 'RECEIVED' if still_open == 0 else 'PARTIAL'
        rec_date = datetime.now().strftime("%Y-%m-%d") if new_status == 'RECEIVED' else None

        cursor.execute("""
            UPDATE purchase_orders
            SET total_freight_cost = total_freight_cost + ?,
                status = ?,
                received_date = COALESCE(?, received_date)
            WHERE po_number = ?
        """, (freight, new_status, rec_date, po_id))

        for _, pid, _ in applied:
            sync_incoming_pipeline(cursor, pid)

        connection.commit()
        return {
            'ok': True,
            'po_number': po_id,
            'status': new_status,
            'total_received_units': total_units,
            'lines_received': len(applied),
            'message': f"Received {total_units} unit(s) for PO #{po_id} (Status: {new_status}).",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


# =============================================================================
# MULTI-SUPPLIER SOURCING MATRIX (`product_vendors`)
# =============================================================================

def get_product_vendors(product_id):
    """
    Return all approved suppliers for a SKU, always including its catalog primary brand.

    If no explicit `product_vendors` row exists for `products.brand_id`, a baseline
    entry is synthesized from `products.base_cost` (marked preferred when no other
    vendor override is marked preferred).
    """
    try:
        if isinstance(product_id, bool):
            raise ValueError
        pid = int(product_id)
    except (TypeError, ValueError):
        return []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT p.product_id, p.brand_id, b.brand_name, p.base_cost
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            WHERE p.product_id = ?
        """, (pid,))
        prod = cursor.fetchone()
        if not prod:
            return []

        cursor.execute("""
            SELECT
                pv.product_id,
                pv.brand_id,
                b.brand_name,
                pv.vendor_sku,
                pv.vendor_cost,
                pv.lead_time_days,
                pv.is_preferred,
                pv.notes
            FROM product_vendors pv
            JOIN brands b ON pv.brand_id = b.brand_id
            WHERE pv.product_id = ?
        """, (pid,))
        explicit_rows = cursor.fetchall()
        has_explicit_preferred = any(int(r['is_preferred'] or 0) == 1 for r in explicit_rows)

        vendors = []
        primary_seen = False
        primary_bid = int(prod['brand_id'])
        for r in explicit_rows:
            bid = int(r['brand_id'])
            is_primary = bid == primary_bid
            if is_primary:
                primary_seen = True
            vendors.append({
                'product_id': pid,
                'brand_id': bid,
                'brand_name': r['brand_name'],
                'vendor_sku': r['vendor_sku'],
                'vendor_cost': round(float(r['vendor_cost'] or 0.0), 2),
                'lead_time_days': int(r['lead_time_days'] if r['lead_time_days'] is not None else 14),
                'is_preferred': 1 if int(r['is_preferred'] or 0) == 1 else 0,
                'notes': r['notes'],
                'is_catalog_primary': is_primary,
                'has_explicit_override': True,
            })

        if not primary_seen:
            vendors.append({
                'product_id': pid,
                'brand_id': primary_bid,
                'brand_name': prod['brand_name'],
                'vendor_sku': None,
                'vendor_cost': round(float(prod['base_cost'] or 0.0), 2),
                'lead_time_days': 14,
                'is_preferred': 0 if has_explicit_preferred else 1,
                'notes': 'Primary catalog manufacturer',
                'is_catalog_primary': True,
                'has_explicit_override': False,
            })

        vendors.sort(key=lambda v: (-v['is_preferred'], -int(v['is_catalog_primary']), v['vendor_cost'], v['brand_name']))
        return vendors
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def get_vendor_products(brand_id):
    """
    Return all SKUs orderable from `brand_id` (primary manufacturer + approved alternates).
    """
    try:
        if isinstance(brand_id, bool):
            raise ValueError
        bid = int(brand_id)
    except (TypeError, ValueError):
        return []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT
                p.product_id,
                p.product_name,
                p.sub_type,
                p.unit,
                p.brand_id AS catalog_brand_id,
                cb.brand_name AS catalog_brand_name,
                p.base_cost,
                pv.vendor_cost,
                pv.lead_time_days,
                pv.vendor_sku,
                pv.is_preferred
            FROM products p
            JOIN brands cb ON p.brand_id = cb.brand_id
            LEFT JOIN product_vendors pv ON p.product_id = pv.product_id AND pv.brand_id = ?
            WHERE p.brand_id = ? OR pv.brand_id IS NOT NULL
            ORDER BY (CASE WHEN p.brand_id = ? THEN 0 ELSE 1 END), p.product_id ASC
        """, (bid, bid, bid))

        results = []
        for r in cursor.fetchall():
            has_pv = r['vendor_cost'] is not None
            is_primary = int(r['catalog_brand_id']) == bid
            results.append({
                'product_id': int(r['product_id']),
                'product_name': r['product_name'],
                'sub_type': r['sub_type'],
                'unit': r['unit'],
                'catalog_brand_id': int(r['catalog_brand_id']),
                'catalog_brand_name': r['catalog_brand_name'],
                'effective_cost': round(float(r['vendor_cost'] if has_pv else (r['base_cost'] or 0.0)), 2),
                'lead_time_days': int(r['lead_time_days'] if r['lead_time_days'] is not None else 14),
                'vendor_sku': r['vendor_sku'],
                'is_preferred': 1 if int(r['is_preferred'] or 0) == 1 else 0,
                'relationship': 'Primary Manufacturer' if is_primary else 'Approved Alternate',
            })
        return results
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def upsert_product_vendor(
    product_id,
    brand_id,
    vendor_cost,
    lead_time_days=14,
    vendor_sku=None,
    is_preferred=False,
    notes=None,
    performed_by=None,
):
    """Add or update an approved supplier entry for a product in `product_vendors`."""
    try:
        if isinstance(product_id, bool) or isinstance(brand_id, bool):
            raise ValueError
        pid = int(product_id)
        bid = int(brand_id)
        if isinstance(vendor_cost, bool):
            raise ValueError
        cost = round(float(vendor_cost), 2)
        if isinstance(lead_time_days, bool):
            raise ValueError
        lead = int(lead_time_days)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product, vendor, cost, or lead time values.'}

    if cost < 0:
        return {'ok': False, 'message': 'Vendor cost cannot be negative.'}
    if lead < 0:
        return {'ok': False, 'message': 'Lead time days cannot be negative.'}

    pref_flag = 1 if is_preferred else 0
    sku_clean = str(vendor_sku).strip() if vendor_sku is not None and str(vendor_sku).strip() else None
    notes_clean = str(notes).strip() if notes is not None and str(notes).strip() else None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM products WHERE product_id = ?", (pid,))
        if not cursor.fetchone():
            return {'ok': False, 'message': f"Product #{pid} not found."}
        cursor.execute("SELECT brand_name FROM brands WHERE brand_id = ?", (bid,))
        brand_row = cursor.fetchone()
        if not brand_row:
            return {'ok': False, 'message': f"Vendor Brand #{bid} not found."}

        if pref_flag == 1:
            cursor.execute("UPDATE product_vendors SET is_preferred = 0 WHERE product_id = ?", (pid,))

        cursor.execute(
            "SELECT vendor_cost, lead_time_days, is_preferred FROM product_vendors WHERE product_id = ? AND brand_id = ?",
            (pid, bid),
        )
        prev_pv = cursor.fetchone()
        cursor.execute("""
            INSERT INTO product_vendors (
                product_id, brand_id, vendor_sku, vendor_cost, lead_time_days, is_preferred, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id, brand_id) DO UPDATE SET
                vendor_sku = excluded.vendor_sku,
                vendor_cost = excluded.vendor_cost,
                lead_time_days = excluded.lead_time_days,
                is_preferred = excluded.is_preferred,
                notes = excluded.notes
        """, (pid, bid, sku_clean, cost, lead, pref_flag, notes_clean))
        auditing.log_audit_event(
            cursor, 'PRICING', pid, 'VENDOR_COST_UPDATE',
            changes={
                'vendor': {'old': brand_row[0], 'new': brand_row[0]},
                'vendor_cost': {'old': float(prev_pv[0]) if prev_pv else None, 'new': cost},
                'lead_time_days': {'old': int(prev_pv[1]) if prev_pv else None, 'new': lead},
                'is_preferred': {'old': int(prev_pv[2]) if prev_pv else None, 'new': pref_flag},
            },
            actor=performed_by,
        )
        connection.commit()
        return {
            'ok': True,
            'product_id': pid,
            'brand_id': bid,
            'message': f"Saved supplier '{brand_row[0]}' for Product #{pid} (${cost:,.2f}, {lead}d lead).",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def remove_product_vendor(product_id, brand_id, performed_by=None):
    """Remove an explicit approved supplier mapping from `product_vendors`."""
    try:
        if isinstance(product_id, bool) or isinstance(brand_id, bool):
            raise ValueError
        pid = int(product_id)
        bid = int(brand_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Product ID and Brand ID must be whole numbers.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "DELETE FROM product_vendors WHERE product_id = ? AND brand_id = ?",
            (pid, bid),
        )
        if cursor.rowcount == 0:
            return {'ok': False, 'message': f"No explicit supplier link found for Product #{pid} and Brand #{bid}."}
        auditing.log_audit_event(
            cursor, 'PRICING', pid, 'VENDOR_LINK_REMOVE',
            changes={'brand_id': {'old': bid, 'new': None}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'message': f"Removed supplier Brand #{bid} link from Product #{pid}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


# =============================================================================
# NON-INVENTORY / EXPENSE PURCHASE ORDERS (`expense_purchase_orders`)
# =============================================================================

def create_expense_po(
    vendor_name,
    items,
    expected_delivery_date,
    department='Warehouse',
    notes=None,
    order_date=None,
    created_by=None,
    auto_approve=False,
):
    """
    Create a Non-Inventory / Expense PO (office supplies, pallets, wrap, PPE, etc.).

    Numbered sequentially from `9001` and isolated from `purchase_orders` and
    `inventory_status` so consumables never distort stock counts or bin capacity.
    """
    vendor_clean = str(vendor_name or '').strip()
    if not vendor_clean:
        return {'ok': False, 'message': 'Vendor name is required.'}
    dept_clean = str(department or 'Warehouse').strip() or 'Warehouse'
    if not items:
        return {'ok': False, 'message': 'At least one expense line item is required.'}
    if not _validate_iso_date(expected_delivery_date):
        return {'ok': False, 'message': 'Invalid expected delivery date. Use YYYY-MM-DD format.'}
    resolved_order_date = order_date if order_date is not None else datetime.now().strftime("%Y-%m-%d")
    if not _validate_iso_date(resolved_order_date):
        return {'ok': False, 'message': 'Invalid order date. Use YYYY-MM-DD format.'}

    clean_lines = []
    for entry in items:
        desc = str(entry.get('description') or '').strip()
        if not desc:
            return {'ok': False, 'message': 'Every expense line requires a description.'}
        cat = str(entry.get('expense_category') or 'Warehouse Consumables').strip()
        if cat not in EXPENSE_CATEGORIES:
            return {
                'ok': False,
                'message': f"Invalid expense category '{cat}'. Choose from: {', '.join(EXPENSE_CATEGORIES)}.",
            }
        unit = str(entry.get('unit') or 'EA').strip() or 'EA'
        try:
            raw_qty = entry['quantity']
            raw_cost = entry['unit_cost']
            if isinstance(raw_qty, bool) or isinstance(raw_cost, bool):
                raise ValueError
            qty = float(raw_qty)
            cost = round(float(raw_cost), 2)
        except (KeyError, TypeError, ValueError):
            return {'ok': False, 'message': f"Invalid quantity or unit cost for '{desc}'."}
        if qty <= 0:
            return {'ok': False, 'message': f"Quantity for '{desc}' must be greater than zero."}
        if cost < 0:
            return {'ok': False, 'message': f"Unit cost for '{desc}' cannot be negative."}
        clean_lines.append((cat, desc, unit, qty, cost))

    notes_clean = str(notes).strip() if notes is not None and str(notes).strip() else None
    actor = created_by if created_by else auth.get_current_username()
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    initial_status = 'APPROVED' if auto_approve else 'PENDING_APPROVAL'
    approved_by = actor if auto_approve else None
    approved_at = now_ts if auto_approve else None

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT COALESCE(MAX(epo_number), 9000) + 1 FROM expense_purchase_orders")
        epo_number = int(cursor.fetchone()[0])

        cursor.execute("""
            INSERT INTO expense_purchase_orders (
                epo_number, vendor_name, department, order_date, expected_delivery_date,
                status, ap_status, shipping_tax_cost, notes, created_by, approved_by, approved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'UNBILLED', 0.0, ?, ?, ?, ?)
        """, (
            epo_number, vendor_clean, dept_clean, resolved_order_date,
            expected_delivery_date, initial_status, notes_clean, actor,
            approved_by, approved_at,
        ))
        for cat, desc, unit, qty, cost in clean_lines:
            cursor.execute("""
                INSERT INTO expense_po_items (
                    epo_number, expense_category, description, unit, quantity, unit_cost
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (epo_number, cat, desc, unit, qty, cost))

        connection.commit()
        return {
            'ok': True,
            'epo_number': epo_number,
            'status': initial_status,
            'message': f"Expense PO #{epo_number} created ({initial_status}).",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_expense_pos(status_filter='ALL', ap_filter='ALL'):
    """List Non-Inventory / Expense PO headers with aggregated subtotal & total cost."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        clauses = []
        params = []

        st = str(status_filter or 'ALL').strip().upper()
        if st == 'ACTIVE':
            clauses.append("e.status IN ('PENDING_APPROVAL', 'APPROVED')")
        elif st != 'ALL':
            clauses.append("e.status = ?")
            params.append(st)

        ap = str(ap_filter or 'ALL').strip().upper()
        if ap != 'ALL':
            clauses.append("e.ap_status = ?")
            params.append(ap)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor.execute(f"""
            SELECT
                e.*,
                COUNT(ei.expense_item_id) AS line_count,
                ROUND(COALESCE(SUM(ei.quantity * ei.unit_cost), 0.0), 2) AS subtotal
            FROM expense_purchase_orders e
            LEFT JOIN expense_po_items ei ON e.epo_number = ei.epo_number
            {where_sql}
            GROUP BY e.epo_number
            ORDER BY e.epo_number DESC
        """, params)
        rows = []
        for r in cursor.fetchall():
            item = dict(r)
            subtotal = round(float(item['subtotal'] or 0.0), 2)
            ship_tax = round(float(item['shipping_tax_cost'] or 0.0), 2)
            item['subtotal'] = subtotal
            item['shipping_tax_cost'] = ship_tax
            item['total_cost'] = round(subtotal + ship_tax, 2)
            rows.append(item)
        return rows
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def get_expense_po_details(epo_number):
    """Return `(header_dict, lines_list)` for a single Expense PO, or `(None, [])`."""
    try:
        if isinstance(epo_number, bool):
            raise ValueError
        epo_id = int(epo_number)
    except (TypeError, ValueError):
        return None, []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM expense_purchase_orders WHERE epo_number = ?", (epo_id,))
        hdr = cursor.fetchone()
        if not hdr:
            return None, []

        cursor.execute(
            "SELECT * FROM expense_po_items WHERE epo_number = ? ORDER BY expense_item_id ASC",
            (epo_id,),
        )
        lines = []
        subtotal = 0.0
        for row in cursor.fetchall():
            ln = dict(row)
            ln['line_total'] = round(float(ln['quantity']) * float(ln['unit_cost']), 2)
            subtotal += ln['line_total']
            lines.append(ln)

        header = dict(hdr)
        ship_tax = round(float(header['shipping_tax_cost'] or 0.0), 2)
        header['subtotal'] = round(subtotal, 2)
        header['shipping_tax_cost'] = ship_tax
        header['total_cost'] = round(header['subtotal'] + ship_tax, 2)
        return header, lines
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None, []
    finally:
        if connection:
            connection.close()


def review_expense_po(epo_number, decision, reviewed_by=None):
    """Approve or reject a `PENDING_APPROVAL` Expense PO."""
    try:
        if isinstance(epo_number, bool):
            raise ValueError
        epo_id = int(epo_number)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid Expense PO number.'}

    norm = str(decision or '').strip().upper()
    if norm in ('APPROVE', 'APPROVED'):
        target_status = 'APPROVED'
    elif norm in ('REJECT', 'REJECTED'):
        target_status = 'REJECTED'
    else:
        return {'ok': False, 'message': "Decision must be 'APPROVE' or 'REJECT'."}

    actor = reviewed_by if reviewed_by else auth.get_current_username()
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT status FROM expense_purchase_orders WHERE epo_number = ?", (epo_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Expense PO #{epo_id} not found."}
        if row[0] != 'PENDING_APPROVAL':
            return {'ok': False, 'message': f"Expense PO #{epo_id} is '{row[0]}' and cannot be reviewed."}

        cursor.execute("""
            UPDATE expense_purchase_orders
            SET status = ?, approved_by = ?, approved_at = ?
            WHERE epo_number = ?
        """, (target_status, actor, now_ts, epo_id))
        connection.commit()
        return {
            'ok': True,
            'epo_number': epo_id,
            'status': target_status,
            'message': f"Expense PO #{epo_id} marked {target_status}.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def receive_expense_po(epo_number, shipping_tax_cost=0.0, received_by=None):
    """Mark an `APPROVED` Expense PO as received and post it to Accounts Payable (`OPEN_AP`)."""
    try:
        if isinstance(epo_number, bool) or isinstance(shipping_tax_cost, bool):
            raise ValueError
        epo_id = int(epo_number)
        ship_tax = round(float(shipping_tax_cost or 0.0), 2)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid Expense PO number or shipping/tax amount.'}
    if ship_tax < 0:
        return {'ok': False, 'message': 'Shipping/tax cost cannot be negative.'}

    rec_date = datetime.now().strftime("%Y-%m-%d")
    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT status FROM expense_purchase_orders WHERE epo_number = ?", (epo_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Expense PO #{epo_id} not found."}
        if row[0] != 'APPROVED':
            return {'ok': False, 'message': f"Expense PO #{epo_id} must be APPROVED before receiving (current: {row[0]})."}

        cursor.execute("""
            UPDATE expense_purchase_orders
            SET status = 'RECEIVED', ap_status = 'OPEN_AP',
                shipping_tax_cost = ?, received_date = ?
            WHERE epo_number = ?
        """, (ship_tax, rec_date, epo_id))
        connection.commit()
        return {
            'ok': True,
            'epo_number': epo_id,
            'status': 'RECEIVED',
            'ap_status': 'OPEN_AP',
            'message': f"Expense PO #{epo_id} received and moved to OPEN_AP.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def pay_expense_po(epo_number, paid_by=None):
    """Mark a received `OPEN_AP` Expense PO as `PAID`."""
    try:
        if isinstance(epo_number, bool):
            raise ValueError
        epo_id = int(epo_number)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid Expense PO number.'}

    paid_date = datetime.now().strftime("%Y-%m-%d")
    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT status, ap_status FROM expense_purchase_orders WHERE epo_number = ?",
            (epo_id,),
        )
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Expense PO #{epo_id} not found."}
        if row[0] != 'RECEIVED' or row[1] != 'OPEN_AP':
            return {
                'ok': False,
                'message': f"Expense PO #{epo_id} cannot be paid (Status: {row[0]}, AP: {row[1]}).",
            }

        cursor.execute("""
            UPDATE expense_purchase_orders
            SET ap_status = 'PAID', paid_date = ?
            WHERE epo_number = ?
        """, (paid_date, epo_id))
        connection.commit()
        return {
            'ok': True,
            'epo_number': epo_id,
            'ap_status': 'PAID',
            'paid_date': paid_date,
            'message': f"Expense PO #{epo_id} marked PAID.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def cancel_expense_po(epo_number):
    """Cancel an unreceived (`PENDING_APPROVAL` or `APPROVED`) Expense PO."""
    try:
        if isinstance(epo_number, bool):
            raise ValueError
        epo_id = int(epo_number)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid Expense PO number.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT status FROM expense_purchase_orders WHERE epo_number = ?", (epo_id,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Expense PO #{epo_id} not found."}
        if row[0] not in ('PENDING_APPROVAL', 'APPROVED'):
            return {'ok': False, 'message': f"Cannot cancel Expense PO #{epo_id} with status '{row[0]}'."}

        cursor.execute(
            "UPDATE expense_purchase_orders SET status = 'CANCELLED' WHERE epo_number = ?",
            (epo_id,),
        )
        connection.commit()
        return {
            'ok': True,
            'epo_number': epo_id,
            'status': 'CANCELLED',
            'message': f"Expense PO #{epo_id} cancelled.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_expense_po_summary():
    """Return KPI totals and category spend breakdown across Expense POs."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT
                e.epo_number,
                e.status,
                e.ap_status,
                e.shipping_tax_cost,
                COALESCE(SUM(ei.quantity * ei.unit_cost), 0.0) AS subtotal
            FROM expense_purchase_orders e
            LEFT JOIN expense_po_items ei ON e.epo_number = ei.epo_number
            GROUP BY e.epo_number
        """)
        pending_count = 0
        approved_count = 0
        open_ap_count = 0
        open_ap_balance = 0.0
        paid_total = 0.0
        total_spend = 0.0
        for r in cursor.fetchall():
            st = r['status']
            ap = r['ap_status']
            total = float(r['subtotal'] or 0.0) + float(r['shipping_tax_cost'] or 0.0)
            if st == 'PENDING_APPROVAL':
                pending_count += 1
            elif st == 'APPROVED':
                approved_count += 1
            if st not in ('CANCELLED', 'REJECTED'):
                total_spend += total
            if st == 'RECEIVED' and ap == 'OPEN_AP':
                open_ap_count += 1
                open_ap_balance += total
            elif st == 'RECEIVED' and ap == 'PAID':
                paid_total += total

        cursor.execute("""
            SELECT
                ei.expense_category,
                ROUND(COALESCE(SUM(ei.quantity * ei.unit_cost), 0.0), 2) AS category_spend
            FROM expense_po_items ei
            JOIN expense_purchase_orders e ON ei.epo_number = e.epo_number
            WHERE e.status NOT IN ('CANCELLED', 'REJECTED')
            GROUP BY ei.expense_category
            ORDER BY category_spend DESC
        """)
        by_category = [
            {'expense_category': r['expense_category'], 'spend': round(float(r['category_spend'] or 0.0), 2)}
            for r in cursor.fetchall()
        ]
        return {
            'pending_approval_count': pending_count,
            'approved_count': approved_count,
            'open_ap_count': open_ap_count,
            'open_ap_balance': round(open_ap_balance, 2),
            'paid_total': round(paid_total, 2),
            'total_spend': round(total_spend, 2),
            'by_category': by_category,
        }
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return {
            'pending_approval_count': 0,
            'approved_count': 0,
            'open_ap_count': 0,
            'open_ap_balance': 0.0,
            'paid_total': 0.0,
            'total_spend': 0.0,
            'by_category': [],
        }
    finally:
        if connection:
            connection.close()


# =============================================================================
# CLI WRAPPERS: MULTI-SUPPLIER & EXPENSE POS
# =============================================================================

def manage_product_vendors_cli():
    """Interactively view or link an approved supplier for a catalog SKU."""
    print("\n--- Approved SKU Suppliers ---")
    sku_raw = input("Enter Product ID: ").strip()
    vendors = get_product_vendors(sku_raw)
    if not vendors:
        print(f"[!] Product #{sku_raw} not found.")
        return

    print(f"\nSuppliers for Product #{sku_raw}:")
    for v in vendors:
        pref = " [PREFERRED]" if v['is_preferred'] else ""
        origin = "Primary" if v['is_catalog_primary'] else "Alternate"
        print(
            f"  Brand #{v['brand_id']} {v['brand_name']} ({origin}){pref} | "
            f"${v['vendor_cost']:,.2f} | {v['lead_time_days']}d lead"
        )

    action = input("\nAdd/update an approved vendor? (y/n): ").strip().lower()
    if action != 'y':
        return

    brand_id = input("Enter Vendor Brand ID: ").strip()
    cost = input("Enter Negotiated Unit Cost: $").strip()
    lead = input("Enter Lead Time (days) [14]: ").strip() or '14'
    v_sku = input("Vendor SKU (optional): ").strip() or None
    pref = input("Mark as preferred supplier? (y/n): ").strip().lower() == 'y'
    res = upsert_product_vendor(sku_raw, brand_id, cost, lead, vendor_sku=v_sku, is_preferred=pref)
    print(res['message'])


def expense_po_cli():
    """Interactively list or submit Non-Inventory / Expense Purchase Orders."""
    print("\n--- Expense (Non-Inventory) Purchase Orders ---")
    items = get_expense_pos(status_filter='ALL')
    if items:
        for e in items:
            print(
                f"  EPO #{e['epo_number']} | {e['vendor_name']} ({e['department']}) | "
                f"{e['status']} / {e['ap_status']} | ${e['total_cost']:,.2f}"
            )
    else:
        print("  No expense purchase orders recorded yet.")

    if input("\nSubmit a new Expense PO? (y/n): ").strip().lower() != 'y':
        return

    vendor = input("Vendor Name: ").strip()
    dept = input(f"Department ({'/'.join(EXPENSE_DEPARTMENTS)}) [Warehouse]: ").strip() or 'Warehouse'
    default_eta = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    eta = input(f"Expected Delivery Date (YYYY-MM-DD) [{default_eta}]: ").strip() or default_eta
    cat = input(f"Category ({'/'.join(EXPENSE_CATEGORIES)}) [Warehouse Consumables]: ").strip() or 'Warehouse Consumables'
    desc = input("Item Description: ").strip()
    qty = input("Quantity: ").strip()
    cost = input("Unit Cost: $").strip()
    res = create_expense_po(
        vendor_name=vendor,
        items=[{'expense_category': cat, 'description': desc, 'quantity': qty, 'unit_cost': cost}],
        expected_delivery_date=eta,
        department=dept,
    )
    print(res['message'])

