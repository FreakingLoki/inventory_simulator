"""
Warehouse Logistics & Stock Operations Module.

Handles real-time inventory queries (`get_stock_level`, `get_allocation_level`,
`get_restock_info`, `check_stock_status`), incoming purchase order receiving
(partial and full deliveries with moving-average landed freight tracking), and
manual physical cycle-count reconciliations.
"""

import sqlite3
from datetime import datetime
import auditing
import database
import purchasing


def get_stock_level(product_id):
    """
    Retrieve the current on-hand quantity for a specific product.

    Args:
        product_id (int | str): Catalog ID of the product.

    Returns:
        int | None: Quantity on hand if the product exists, or None if not found
                    or a database error occurs.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = ?", (product_id,))
        item = cursor.fetchone()
        return item['quantity_on_hand'] if item else None
    except sqlite3.Error as e:
        print(f"Error: {e}")
    finally:
        if connection:
            connection.close()


def get_allocation_level(product_id):
    """
    Retrieve the current soft-allocated quantity for a specific product.

    Args:
        product_id (int | str): Catalog ID of the product.

    Returns:
        int | None: Quantity currently reserved by open allocated orders, or
                    None if not found or a database error occurs.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT quantity_allocated FROM inventory_status WHERE product_id = ?", (product_id,))
        item = cursor.fetchone()
        return item['quantity_allocated'] if item else None
    except sqlite3.Error as e:
        print(f"Error: {e}")
    finally:
        if connection:
            connection.close()


def get_restock_info(product_id):
    """
    Retrieve incoming shipment quantity and expected restock date for a product.

    Args:
        product_id (int | str): Catalog ID of the product.

    Returns:
        tuple[int | None, str | None] | None: (quantity_incoming, expected_restock_date)
            if found, (None, None) if not found, or None on database error.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = ?",
                       (product_id,))
        item = cursor.fetchone()
        return (item['quantity_incoming'], item['expected_restock_date']) if item else (None, None)
    except sqlite3.Error as e:
        print(f"Error: {e}")
    finally:
        if connection:
            connection.close()


def check_stock_status():
    """
    Display a quick stock-on-hand, allocated, available, and incoming restock ETA lookup.

    Delegates database reads to `get_stock_level()`, `get_allocation_level()`,
    and `get_restock_info()` for a lightweight operational check without pulling
    full catalog/sales JOINs.
    """
    print("\n--- Quick Stock & Restock ETA Check ---")
    product_id = input("Enter Product ID: ").strip()

    on_hand = get_stock_level(product_id)
    if on_hand is None:
        print(f"[!] Product ID {product_id} not found in inventory.")
        return

    allocated = get_allocation_level(product_id) or 0
    available = max(0, on_hand - allocated)
    incoming, restock_date = get_restock_info(product_id)
    print(f"Product #{product_id} | On-Hand: {on_hand} units | Allocated: {allocated} | Available: {available}")
    if incoming and incoming > 0:
        print(f"Incoming Shipment: {incoming} units (ETA: {restock_date or 'TBD'})")
    else:
        print("Incoming Shipment: None scheduled")


def receive_po():
    """
    Process an incoming dock delivery (Purchase Order) for a product.

    Supports both partial and full deliveries:
    - Captures outside carrier freight charges and updates the product's
      moving-average `avg_freight_cost` (`(current_avg + freight_per_unit) / 2`)
      so future orders lock in accurate landed costs.
    - For partial deliveries (`received_qty < incoming`), increments on-hand stock
      and decrements the remaining incoming pipeline while preserving the restock date.
    - For full deliveries (`received_qty >= incoming`), adds all received units
      to on-hand stock, zeroes `quantity_incoming`, and clears `expected_restock_date`.
    """
    product_id = input("\nEnter Product ID to receive: ").strip()
    connection = database.get_connection()
    cursor = connection.cursor()

    try:
        # Look up the product's currently scheduled incoming pipeline and on-hand total
        cursor.execute(
            "SELECT quantity_incoming, expected_restock_date, quantity_on_hand FROM inventory_status WHERE product_id = ?",
            (product_id,),
        )
        result = cursor.fetchone()

        if not result:
            print(f"[!] Product ID {product_id} not found in inventory.")
            return

        # Prefer relational Purchase Order lines ordered FIFO by ETA & PO #
        cursor.execute("""
            SELECT pi.po_item_id, pi.po_number, pi.quantity_ordered, pi.quantity_received, po.expected_delivery_date
            FROM po_items pi
            JOIN purchase_orders po ON pi.po_number = po.po_number
            WHERE pi.product_id = ?
              AND po.status IN ('OPEN', 'PARTIAL')
              AND pi.quantity_ordered > pi.quantity_received
            ORDER BY po.expected_delivery_date ASC, po.po_number ASC
        """, (product_id,))
        open_po_lines = cursor.fetchall()

        qty_before = int(result[2] or 0)
        if open_po_lines:
            incoming = sum(row[2] - row[3] for row in open_po_lines)
            restock_date = open_po_lines[0][4]
        else:
            incoming, restock_date, _ = result

        if incoming <= 0:
            print(f"[-] No incoming stock expected for Product {product_id}.")
            return

        print(f"Expected Delivery: {incoming} units (Scheduled for {restock_date}).")

        try:
            received_qty = int(input(f"Enter quantity received (Expected: {incoming}): "))

            # Validate positive quantity before prompting for freight or dividing by received_qty
            if received_qty <= 0:
                print("Receiving cancelled or invalid amount.")
                return

            # Capture outside carrier freight cost to maintain moving-average landed cost
            freight_bill = float(input("Enter total outside carrier freight cost for this shipment: $") or 0)
            if freight_bill < 0:
                print("[!] Freight cost cannot be negative. Receiving cancelled.")
                return

            if freight_bill > 0:
                freight_per_unit = freight_bill / received_qty

                # Update the moving-average freight cost in the products catalog
                cursor.execute("""
                    UPDATE products
                    SET avg_freight_cost = ((avg_freight_cost + ?) / 2)
                    WHERE product_id = ?
                    """, (freight_per_unit, product_id))

            if open_po_lines:
                # Allocate received units FIFO across open PO lines (over-deliveries apply to final open line)
                remaining_to_apply = received_qty
                touched_pos = {}
                last_idx = len(open_po_lines) - 1
                for idx, (po_item_id, po_number, qty_ordered, qty_received, _) in enumerate(open_po_lines):
                    open_rem = qty_ordered - qty_received
                    apply_qty = remaining_to_apply if idx == last_idx else min(open_rem, remaining_to_apply)
                    if apply_qty > 0:
                        cursor.execute("""
                            UPDATE po_items
                            SET quantity_received = quantity_received + ?
                            WHERE po_item_id = ?
                        """, (apply_qty, po_item_id))
                        touched_pos[po_number] = touched_pos.get(po_number, 0) + apply_qty
                        remaining_to_apply -= apply_qty
                    if remaining_to_apply <= 0:
                        break

                today_str = datetime.now().strftime("%Y-%m-%d")
                for po_number, po_units in touched_pos.items():
                    po_freight = round(freight_bill * (po_units / received_qty), 2) if freight_bill > 0 else 0.0
                    cursor.execute("""
                        SELECT COUNT(*)
                        FROM po_items
                        WHERE po_number = ? AND quantity_received < quantity_ordered
                    """, (po_number,))
                    still_open = cursor.fetchone()[0]
                    new_status = 'RECEIVED' if still_open == 0 else 'PARTIAL'
                    rec_date = today_str if new_status == 'RECEIVED' else None
                    cursor.execute("""
                        UPDATE purchase_orders
                        SET total_freight_cost = total_freight_cost + ?,
                            status = ?,
                            received_date = COALESCE(?, received_date)
                        WHERE po_number = ?
                    """, (po_freight, new_status, rec_date, po_number))

                cursor.execute("""
                    UPDATE inventory_status
                    SET quantity_on_hand = quantity_on_hand + ?
                    WHERE product_id = ?
                """, (received_qty, product_id))
                purchasing.sync_incoming_pipeline(cursor, product_id)
                auditing.log_inventory_transaction(
                    cursor,
                    product_id,
                    'PO_RECEIVE',
                    received_qty,
                    qty_before,
                    qty_before + received_qty,
                    reference_id=",".join(f"PO-{num}" for num in touched_pos),
                    notes="FIFO dock delivery receipt",
                )

                if received_qty < incoming:
                    print(
                        f"[SUCCESS] Partial delivery of {received_qty} received. {incoming - received_qty} still on backorder.")
                else:
                    print(f"[SUCCESS] Shipment fully received! {received_qty} units added.")
            else:
                # Legacy scalar fallback when no relational PO lines exist for the SKU
                if received_qty < incoming:
                    cursor.execute("""
                        UPDATE inventory_status 
                        SET quantity_on_hand = quantity_on_hand + ?,
                            quantity_incoming = quantity_incoming - ?
                        WHERE product_id = ?
                    """, (received_qty, received_qty, product_id))
                    print(
                        f"[SUCCESS] Partial delivery of {received_qty} received. {incoming - received_qty} still on backorder.")
                else:
                    cursor.execute("""
                        UPDATE inventory_status 
                        SET quantity_on_hand = quantity_on_hand + ?,
                            quantity_incoming = 0,
                            expected_restock_date = NULL
                        WHERE product_id = ?
                    """, (received_qty, product_id))
                    print(f"[SUCCESS] Shipment fully received! {received_qty} units added.")
                auditing.log_inventory_transaction(
                    cursor,
                    product_id,
                    'PO_RECEIVE',
                    received_qty,
                    qty_before,
                    qty_before + received_qty,
                    reference_id="DIRECT-RECEIPT",
                    notes="Direct dock delivery receipt",
                )
            connection.commit()
        except ValueError:
            print("Invalid input. Must be a whole number.")

    except sqlite3.Error as e:
        print(f"Database Error: {e}")
    finally:
        connection.close()


def cycle_count():
    """
    Perform a manual physical inventory audit (cycle count) for a single product.

    Displays the system's recorded `quantity_on_hand`, `quantity_allocated`,
    and unallocated `available` counts, prompts for the actual counted quantity
    on the warehouse floor, warns if the physical count drops below active
    allocations, and reconciles any discrepancy.
    """
    product_id = input("\nEnter Product ID to audit: ").strip()
    connection = database.get_connection()
    cursor = connection.cursor()

    try:
        # Retrieve current system stock and soft-allocated levels for comparison
        cursor.execute("SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = ?", (product_id,))
        result = cursor.fetchone()

        if not result:
            print(f"[!] Product ID {product_id} not found.")
            return

        current_stock, allocated = result
        available = max(0, current_stock - allocated)
        print(f"System shows {current_stock} units on hand ({allocated} allocated, {available} available).")

        # Capture physical floor count and reconcile any variance
        try:
            new_stock = int(input("Enter actual physical count: "))
            if new_stock < 0:
                print("[!] Physical count cannot be negative.")
                return
            if new_stock < allocated:
                print(
                    f"[!] WARNING: New physical count ({new_stock}) is below currently allocated stock ({allocated}). "
                    "Review open orders in Fulfillment."
                )
            if new_stock != current_stock:
                cursor.execute("UPDATE inventory_status SET quantity_on_hand = ? WHERE product_id = ?",
                               (new_stock, product_id))
                auditing.log_inventory_transaction(
                    cursor,
                    product_id,
                    'CYCLE_COUNT',
                    new_stock - current_stock,
                    current_stock,
                    new_stock,
                    reference_id="MANUAL",
                    notes="Manual single-item cycle count",
                )
                auditing.log_audit_event(
                    cursor,
                    'INVENTORY',
                    product_id,
                    'STOCK_ADJUST',
                    changes={
                        'quantity_on_hand': {'old': current_stock, 'new': new_stock},
                        'delta': {'old': 0, 'new': new_stock - current_stock},
                    },
                    reason="Manual single-item cycle count",
                )
                connection.commit()
                print(f"[SUCCESS] Inventory adjusted by {new_stock - current_stock} units. New total: {new_stock}")
            else:
                print("Count matches system. No adjustment needed.")
        except ValueError:
            print("Invalid input. Must be a whole number.")

    except sqlite3.Error as e:
        print(f"Database Error: {e}")
    finally:
        connection.close()


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_stock_summary(product_id):
    """Return on-hand, allocated, available, incoming, and restock ETA for one SKU."""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return None
    on_hand = get_stock_level(pid)
    if on_hand is None:
        return None
    allocated = get_allocation_level(pid) or 0
    incoming, restock_date = get_restock_info(pid)
    return {
        'product_id': pid,
        'quantity_on_hand': int(on_hand),
        'quantity_allocated': int(allocated),
        'available': max(0, int(on_hand) - int(allocated)),
        'quantity_incoming': int(incoming or 0),
        'expected_restock_date': restock_date,
    }


def adjust_stock_cycle_count(product_id, new_stock, performed_by=None, notes=None, reason=None):
    """Reconcile a single SKU's physical count; requires a change reason when stock changes."""
    try:
        pid = int(product_id)
        if isinstance(new_stock, bool):
            raise ValueError
        target = int(new_stock)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Product ID and physical count must be whole numbers.'}
    if target < 0:
        return {'ok': False, 'message': 'Physical count cannot be negative.'}

    resolved_reason = str(reason if reason is not None else (notes or '')).strip()

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT quantity_on_hand, quantity_allocated FROM inventory_status WHERE product_id = ?",
            (pid,),
        )
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Product #{pid} not found."}
        current, allocated = int(row[0] or 0), int(row[1] or 0)
        delta = target - current
        below_alloc = target < allocated
        if delta != 0:
            if len(resolved_reason) < 3:
                return {
                    'ok': False,
                    'message': 'A change reason (at least 3 characters) is required when adjusting on-hand inventory.',
                }
            cursor.execute("UPDATE inventory_status SET quantity_on_hand = ? WHERE product_id = ?", (target, pid))
            auditing.log_inventory_transaction(
                cursor,
                pid,
                'CYCLE_COUNT',
                delta,
                current,
                target,
                reference_id='MANUAL',
                notes=resolved_reason,
                performed_by=performed_by,
            )
            auditing.log_audit_event(
                cursor,
                'INVENTORY',
                pid,
                'STOCK_ADJUST',
                changes={
                    'quantity_on_hand': {'old': current, 'new': target},
                    'delta': {'old': 0, 'new': delta},
                },
                reason=resolved_reason,
                actor=performed_by,
            )
            connection.commit()
        return {
            'ok': True,
            'product_id': pid,
            'previous_qty': current,
            'new_qty': target,
            'delta': delta,
            'below_allocated_warning': below_alloc,
            'quantity_allocated': allocated,
            'message': f"Adjusted by {delta:+d} units." if delta != 0 else "Count matches system; no adjustment needed.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def receive_sku_stock(product_id, received_qty, freight_bill=0.0, performed_by=None):
    """Receive incoming stock for one SKU (FIFO across open POs or legacy scalar fallback)."""
    try:
        pid = int(product_id)
        if isinstance(received_qty, bool):
            raise ValueError
        qty = int(received_qty)
        freight = float(freight_bill or 0.0)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid product ID, quantity, or freight amount.'}
    if qty <= 0:
        return {'ok': False, 'message': 'Received quantity must be greater than zero.'}
    if freight < 0:
        return {'ok': False, 'message': 'Freight cost cannot be negative.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT quantity_incoming, expected_restock_date, quantity_on_hand FROM inventory_status WHERE product_id = ?",
            (pid,),
        )
        result = cursor.fetchone()
        if not result:
            return {'ok': False, 'message': f"Product #{pid} not found."}

        cursor.execute("""
            SELECT pi.po_item_id, pi.po_number, pi.quantity_ordered, pi.quantity_received, po.expected_delivery_date
            FROM po_items pi
            JOIN purchase_orders po ON pi.po_number = po.po_number
            WHERE pi.product_id = ?
              AND po.status IN ('OPEN', 'PARTIAL')
              AND pi.quantity_ordered > pi.quantity_received
            ORDER BY po.expected_delivery_date ASC, po.po_number ASC
        """, (pid,))
        open_po_lines = cursor.fetchall()

        qty_before = int(result[2] or 0)
        incoming = sum(r[2] - r[3] for r in open_po_lines) if open_po_lines else int(result[0] or 0)
        if incoming <= 0:
            return {'ok': False, 'message': f"No incoming stock expected for Product #{pid}."}

        if freight > 0:
            freight_per_unit = freight / qty
            cursor.execute(
                "UPDATE products SET avg_freight_cost = ((avg_freight_cost + ?) / 2) WHERE product_id = ?",
                (freight_per_unit, pid),
            )

        touched_pos = {}
        if open_po_lines:
            remaining_to_apply = qty
            last_idx = len(open_po_lines) - 1
            for idx, (po_item_id, po_number, qty_ordered, qty_received, _) in enumerate(open_po_lines):
                open_rem = qty_ordered - qty_received
                apply_qty = remaining_to_apply if idx == last_idx else min(open_rem, remaining_to_apply)
                if apply_qty > 0:
                    cursor.execute(
                        "UPDATE po_items SET quantity_received = quantity_received + ? WHERE po_item_id = ?",
                        (apply_qty, po_item_id),
                    )
                    touched_pos[po_number] = touched_pos.get(po_number, 0) + apply_qty
                    remaining_to_apply -= apply_qty
                if remaining_to_apply <= 0:
                    break

            today_str = datetime.now().strftime("%Y-%m-%d")
            for po_number, po_units in touched_pos.items():
                po_freight = round(freight * (po_units / qty), 2) if freight > 0 else 0.0
                cursor.execute(
                    "SELECT COUNT(*) FROM po_items WHERE po_number = ? AND quantity_received < quantity_ordered",
                    (po_number,),
                )
                still_open = cursor.fetchone()[0]
                new_status = 'RECEIVED' if still_open == 0 else 'PARTIAL'
                rec_date = today_str if new_status == 'RECEIVED' else None
                cursor.execute("""
                    UPDATE purchase_orders
                    SET total_freight_cost = total_freight_cost + ?,
                        status = ?,
                        received_date = COALESCE(?, received_date)
                    WHERE po_number = ?
                """, (po_freight, new_status, rec_date, po_number))

            cursor.execute(
                "UPDATE inventory_status SET quantity_on_hand = quantity_on_hand + ? WHERE product_id = ?",
                (qty, pid),
            )
            purchasing.sync_incoming_pipeline(cursor, pid)
            ref_id = ",".join(f"PO-{num}" for num in touched_pos)
            note = "FIFO dock delivery receipt"
        else:
            if qty < incoming:
                cursor.execute("""
                    UPDATE inventory_status
                    SET quantity_on_hand = quantity_on_hand + ?,
                        quantity_incoming = quantity_incoming - ?
                    WHERE product_id = ?
                """, (qty, qty, pid))
            else:
                cursor.execute("""
                    UPDATE inventory_status
                    SET quantity_on_hand = quantity_on_hand + ?,
                        quantity_incoming = 0,
                        expected_restock_date = NULL
                    WHERE product_id = ?
                """, (qty, pid))
            ref_id = "DIRECT-RECEIPT"
            note = "Direct dock delivery receipt"

        auditing.log_inventory_transaction(
            cursor, pid, 'PO_RECEIVE', qty, qty_before, qty_before + qty,
            reference_id=ref_id, notes=note, performed_by=performed_by,
        )
        connection.commit()
        return {
            'ok': True,
            'product_id': pid,
            'received_qty': qty,
            'new_on_hand': qty_before + qty,
            'remaining_incoming': max(0, incoming - qty),
            'touched_pos': list(touched_pos.keys()),
            'message': f"Received {qty} unit(s) for Product #{pid}.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()

