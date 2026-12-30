"""
Order Fulfillment, Pick-Ticket Generation & Shipping Module.

Executes the Hard Fulfillment half of the Order Allocation vs. Fulfillment
lifecycle. While `orders.py` soft-allocates inventory at order entry, this
module handles warehouse floor picking (geographically sorted pick tickets
built from `warehouse_locations` and `product_locations`), physical shipment
verification and stock deduction upon truck loading (`fulfill_order()`), and
order cancellation with allocation release and ledger refunds (`cancel_order()`).
"""

import sqlite3
from datetime import datetime
import auditing
import database


def get_open_orders():
    """
    Retrieve all open (`ALLOCATED`) orders along with physical readiness flags.

    Joins `orders`, `order_items`, `inventory_status`, and (left-joined)
    `customers` to compute item counts, locked order totals, and whether every
    line item has sufficient physical `quantity_on_hand` to ship immediately.

    Returns:
        list[dict]: Open allocated orders ordered by target `order_date` and
                    `invoice_number` ascending. Returns an empty list on error.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # is_ready evaluates to 1 only if every line item has physical stock >= ordered qty
        cursor.execute("""
            SELECT o.invoice_number, o.order_date,
                   COALESCE(c.customer_name, 'GUEST') AS customer,
                   COUNT(oi.order_item_id) AS item_count,
                   SUM(oi.quantity * oi.price_at_sale) AS order_total,
                   MIN(CASE WHEN i.quantity_on_hand >= oi.quantity THEN 1 ELSE 0 END) AS is_ready
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            JOIN inventory_status i ON oi.product_id = i.product_id
            LEFT JOIN customers c ON o.account_number = c.account_number
            WHERE o.order_status = 'ALLOCATED'
            GROUP BY o.invoice_number
            ORDER BY o.order_date ASC, o.invoice_number ASC
        """)
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        print(f"Database Error: {e}")
        return []
    finally:
        if connection:
            connection.close()


def display_open_orders():
    """
    Print a formatted queue of open (`ALLOCATED`) orders awaiting truck loading.

    Distinguishes orders whose physical stock is ready on the floor
    (`READY TO SHIP`) from backordered allocations waiting on an incoming PO
    (`AWAITING STOCK`).
    """
    open_orders = get_open_orders()
    if not open_orders:
        print("\n[!] No open (allocated) orders awaiting fulfillment.")
        return

    print("\n" + "=" * 92)
    print(f"{'OPEN ORDERS AWAITING FULFILLMENT':^92}")
    print("=" * 92)
    print(f"{'INV #':<8} | {'Target Date':<12} | {'Customer':<24} | {'Items':<5} | {'Total':>12} | {'Status'}")
    print("-" * 92)
    for row in open_orders:
        readiness = "READY TO SHIP" if row['is_ready'] else "AWAITING STOCK"
        print(
            f"{row['invoice_number']:<8} | {row['order_date']:<12} | {row['customer']:<24} | "
            f"{row['item_count']:<5} | ${row['order_total']:>11,.2f} | {readiness}"
        )
    print("=" * 92 + "\n")


def get_pick_ticket_data(invoice_number):
    """
    Fetch header metadata and geographically sorted pick lines for an invoice.

    Each line item is matched to its primary pick bin (or first assigned bin if
    no primary pick is flagged) via `product_locations` and `warehouse_locations`,
    then sorted by `building -> floor -> room -> aisle -> rack (numeric) -> level`,
    placing any unslotted items at the end.

    Args:
        invoice_number (int | str): Invoice number to generate a pick ticket for.

    Returns:
        tuple[dict | None, list[dict] | None]:
            `(header, lines)` if the invoice exists, or `(None, None)` if not
            found or a database error occurs.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Fetch invoice header and customer display name
        cursor.execute("""
            SELECT o.invoice_number, o.order_date, o.order_status, o.shipped_date,
                   o.ship_to_address,
                   COALESCE(c.customer_name, 'GUEST') AS customer_name,
                   c.primary_contact_name, c.phone AS customer_phone
            FROM orders o
            LEFT JOIN customers c ON o.account_number = c.account_number
            WHERE o.invoice_number = ?
        """, (invoice_number,))
        header = cursor.fetchone()
        if not header:
            return None, None

        # Join each line item with its primary pick slot (falling back to first assigned bin)
        cursor.execute("""
            SELECT oi.product_id, b.brand_name, p.product_name, p.sub_type, p.unit,
                   oi.quantity AS qty_to_pick, i.quantity_on_hand,
                   wl.barcode, wl.building, wl.floor, wl.room, wl.aisle, wl.rack, wl.level
            FROM order_items oi
            JOIN products p ON oi.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN inventory_status i ON oi.product_id = i.product_id
            LEFT JOIN product_locations pl ON p.product_id = pl.product_id
                AND pl.location_id = (
                    SELECT pl2.location_id FROM product_locations pl2
                    WHERE pl2.product_id = p.product_id
                    ORDER BY pl2.is_primary_pick DESC, pl2.location_id ASC
                    LIMIT 1
                )
            LEFT JOIN warehouse_locations wl ON pl.location_id = wl.location_id
            WHERE oi.invoice_number = ?
            ORDER BY
                CASE WHEN wl.barcode IS NULL THEN 1 ELSE 0 END,
                wl.building, wl.floor, wl.room, wl.aisle,
                CAST(wl.rack AS INTEGER), wl.level
        """, (invoice_number,))
        lines = [dict(row) for row in cursor.fetchall()]
        return dict(header), lines
    except sqlite3.Error as e:
        print(f"Database Error: {e}")
        return None, None
    finally:
        if connection:
            connection.close()


def display_pick_ticket(invoice_number):
    """
    Render a formatted, geographically ordered Pick Ticket for warehouse selectors.

    Args:
        invoice_number (int | str): Invoice number to print a pick ticket for.
    """
    header, lines = get_pick_ticket_data(invoice_number)
    if not header:
        print(f"[!] Invoice #{invoice_number} not found.")
        return

    print("\n" + "=" * 96)
    print(f"{'WAREHOUSE PICK TICKET: INV #' + str(header['invoice_number']):^96}")
    print(f"{'Customer: ' + header['customer_name'] + ' | Target Date: ' + header['order_date'] + ' | Status: ' + header['order_status']:^96}")
    if header.get('ship_to_address'):
        print(f"Ship To: {header['ship_to_address']}")
    print("=" * 96)
    print(f"{'Bin Barcode':<22} | {'SKU':<8} | {'Item':<34} | {'Pick Qty':<14} | {'Stock Check'}")
    print("-" * 96)
    for line in lines:
        barcode = line['barcode'] if line['barcode'] else "[UNSLOTTED]"
        item_label = f"{line['brand_name']} {line['product_name']}"[:34]
        qty_str = f"{line['qty_to_pick']:g} {line['unit']}"
        stock_flag = "OK" if line['quantity_on_hand'] >= line['qty_to_pick'] else f"SHORT ({line['quantity_on_hand']} on hand)"
        print(f"{barcode:<22} | {line['product_id']:<8} | {item_label:<34} | {qty_str:<14} | {stock_flag}")
    print("=" * 96 + "\n")


def fulfill_order(invoice_number):
    """
    Execute Hard Fulfillment: load an allocated order onto a truck and ship it.

    Within a single atomic SQLite transaction:
    1. Confirms the order exists and is currently in `'ALLOCATED'` status.
    2. Verifies every line item has sufficient physical `quantity_on_hand`
       (blocking shipment if any backordered incoming PO has not yet arrived).
    3. Deducts `quantity_on_hand` and releases `quantity_allocated` for every item.
    4. Transitions `orders.order_status` to `'SHIPPED'` and records `shipped_date`.

    Args:
        invoice_number (int | str): Invoice number to fulfill and ship.

    Returns:
        bool: True if the order was shipped cleanly; False if blocked or failed.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT invoice_number, order_status FROM orders WHERE invoice_number = ?", (invoice_number,))
        order = cursor.fetchone()
        if not order:
            print(f"[!] Invoice #{invoice_number} not found.")
            return False

        if order['order_status'] != 'ALLOCATED':
            print(f"[!] Cannot fulfill Invoice #{invoice_number}: current status is '{order['order_status']}'.")
            return False

        # Fetch all line items joined with live on-hand and allocated quantities
        cursor.execute("""
            SELECT oi.product_id, oi.quantity, p.product_name, i.quantity_on_hand, i.quantity_allocated
            FROM order_items oi
            JOIN products p ON oi.product_id = p.product_id
            JOIN inventory_status i ON oi.product_id = i.product_id
            WHERE oi.invoice_number = ?
        """, (invoice_number,))
        items = cursor.fetchall()

        # Verify physical floor stock covers every line item before deducting anything
        shortages = []
        for item in items:
            if item['quantity_on_hand'] < item['quantity']:
                shortages.append(
                    f"  - {item['product_name']} (#{item['product_id']}): Need {item['quantity']:g}, "
                    f"only {item['quantity_on_hand']} on hand (receive incoming PO first)."
                )

        if shortages:
            print(f"\n[!] FULFILLMENT BLOCKED for Invoice #{invoice_number} — physical stock shortage:")
            for msg in shortages:
                print(msg)
            return False

        # Deduct physical stock and release soft allocations for every line item
        for item in items:
            qty_before = int(item['quantity_on_hand'])
            qty_int = int(round(item['quantity']))
            cursor.execute("""
                UPDATE inventory_status
                SET quantity_on_hand = quantity_on_hand - ?,
                    quantity_allocated = MAX(0, quantity_allocated - ?)
                WHERE product_id = ?
            """, (item['quantity'], item['quantity'], item['product_id']))
            auditing.log_inventory_transaction(
                cursor,
                item['product_id'],
                'ORDER_SHIP',
                -qty_int,
                qty_before,
                qty_before - qty_int,
                reference_id=f"INV-{invoice_number}",
                notes=f"Shipped invoice #{invoice_number}",
            )

        ship_date = datetime.now().strftime('%Y-%m-%d')
        cursor.execute("""
            UPDATE orders
            SET order_status = 'SHIPPED', shipped_date = ?
            WHERE invoice_number = ?
        """, (ship_date, invoice_number))

        connection.commit()
        print(f"\n[SUCCESS] Invoice #{invoice_number} shipped on {ship_date}. Physical inventory deducted.")
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Fulfillment failed! Changes rolled back. Error: {e}")
        return False
    finally:
        if connection:
            connection.close()


def cancel_order(invoice_number):
    """
    Cancel an unshipped (`ALLOCATED`) order, releasing reserved stock and credit.

    Within a single atomic SQLite transaction:
    1. Confirms the order exists and is currently `'ALLOCATED'` (already shipped
       or cancelled orders cannot be cancelled).
    2. Decrements `inventory_status.quantity_allocated` for every line item
       without altering `quantity_on_hand`.
    3. Refunds the invoice total from `customers.unpaid_balance` (unless Guest #0).
    4. Sets `orders.order_status` to `'CANCELLED'`.

    Args:
        invoice_number (int | str): Invoice number to cancel.

    Returns:
        bool: True if cancelled cleanly; False if blocked or failed.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute(
            "SELECT invoice_number, account_number, order_status FROM orders WHERE invoice_number = ?",
            (invoice_number,)
        )
        order = cursor.fetchone()
        if not order:
            print(f"[!] Invoice #{invoice_number} not found.")
            return False

        if order['order_status'] != 'ALLOCATED':
            print(f"[!] Cannot cancel Invoice #{invoice_number}: current status is '{order['order_status']}'.")
            return False

        cursor.execute("""
            SELECT product_id, quantity, price_at_sale
            FROM order_items
            WHERE invoice_number = ?
        """, (invoice_number,))
        items = cursor.fetchall()

        # Release soft allocations across all line items and sum total credit to refund
        order_total = 0.0
        for item in items:
            order_total += item['quantity'] * item['price_at_sale']
            cursor.execute("""
                UPDATE inventory_status
                SET quantity_allocated = MAX(0, quantity_allocated - ?)
                WHERE product_id = ?
            """, (item['quantity'], item['product_id']))

        # Refund customer unpaid balance for non-Guest accounts
        if order['account_number'] and order['account_number'] != 0:
            cursor.execute("""
                UPDATE customers
                SET unpaid_balance = MAX(0.0, unpaid_balance - ?)
                WHERE account_number = ?
            """, (order_total, order['account_number']))

        cursor.execute("UPDATE orders SET order_status = 'CANCELLED' WHERE invoice_number = ?", (invoice_number,))

        connection.commit()
        print(f"\n[SUCCESS] Invoice #{invoice_number} cancelled. Allocated stock released.")
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Cancellation failed! Changes rolled back. Error: {e}")
        return False
    finally:
        if connection:
            connection.close()


def fulfillment_menu():
    """
    Display and handle the interactive Order Fulfillment & Shipping submenu.

    Loops until the user selects '99' to return to the Main Menu, exposing the
    open allocation queue, geographic pick-ticket printing, Hard Fulfillment,
    and order cancellation.
    """
    while True:
        print("\n--- Order Fulfillment & Shipping ---")
        print("01: View Open (Allocated) Orders")
        print("02: Generate Pick Ticket (Geographically Sorted)")
        print("03: Ship / Fulfill Order (Hard Fulfillment)")
        print("04: Cancel Allocated Order (Release Stock)")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ").strip()

        match choice:
            case '01':
                display_open_orders()
            case '02':
                inv = input("Enter Invoice # for Pick Ticket: ").strip()
                if inv:
                    display_pick_ticket(inv)
            case '03':
                inv = input("Enter Invoice # to Ship (Hard Fulfillment): ").strip()
                if inv:
                    fulfill_order(inv)
            case '04':
                inv = input("Enter Invoice # to Cancel: ").strip()
                if inv:
                    confirm = input(f"Are you sure you want to cancel Invoice #{inv}? (y/n): ").strip().lower()
                    if confirm == 'y':
                        cancel_order(inv)
                    else:
                        print("Cancellation aborted.")
            case '99':
                break
            case _:
                print("Invalid selection.")
