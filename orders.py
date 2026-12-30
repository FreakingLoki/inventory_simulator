"""
Order Submission, Soft Allocation Feasibility & Invoice History Module.

Executes the transactional lifecycle of converting quotes into allocated orders:
validating Available-To-Promise (ATP) inventory feasibility and "Push Order Dates"
for backordered items, locking in point-of-sale prices and fully landed costs
(`base_cost + avg_freight_cost`), soft-allocating warehouse stock (`quantity_allocated`)
awaiting physical shipment in `fulfillment.py`, charging customer credit ledgers,
and rendering historical sales ledgers and invoices.
"""

import sqlite3
import math
from datetime import datetime
import auth
import database
import quotes
import customers


def get_next_invoice_number():
    """
    Determine the next sequential invoice number for a new order.

    Queries the current maximum `invoice_number` in the `orders` table and
    increments it by 1, defaulting to 1001 if no orders exist yet.

    Returns:
        int: Next available unique invoice number.
    """
    connection = database.get_connection()
    cursor = connection.cursor()
    cursor.execute("SELECT MAX(invoice_number) FROM orders;")
    result = cursor.fetchone()[0]
    connection.close()
    return result + 1 if result else 1001


def normalize_order_lines(order_payload):
    """
    Normalize either a Multi-Line Cart or a legacy single-hero quote into aggregated lines.

    Combines duplicate `product_id` entries so ATP feasibility validation and
    soft-allocation updates always reflect total SKU demand across the order.

    Args:
        order_payload (dict): Cart payload (`{'items': [...]}`) or legacy quote
                              payload (`{'hero': ..., 'quantity': ..., 'accessories': ...}`).

    Returns:
        list[dict]: Aggregated line item dicts keyed with `id`, `name`, `inventory`,
                    `allocated`, `incoming`, `restock_date`, `price`, `base_cost`,
                    `avg_freight_cost`, and summed `quantity`.
    """
    if 'items' in order_payload:
        raw_lines = order_payload['items']
    else:
        raw_lines = quotes.quote_to_cart_lines(order_payload)

    merged = {}
    for line in raw_lines:
        pid = int(line['id'])
        if pid in merged:
            merged[pid]['quantity'] = float(merged[pid]['quantity']) + float(line['quantity'])
        else:
            copied = dict(line)
            copied['id'] = pid
            copied['quantity'] = float(line['quantity'])
            merged[pid] = copied
    return list(merged.values())


def check_order_feasibility(quote_data):
    """
    Evaluate whether an order (cart or single-hero quote) can be allocated now, delayed, or rejected.

    Computes Available-To-Promise (ATP) stock per aggregated SKU by subtracting
    already-allocated units from on-hand stock (`available = inventory - allocated`)
    and comparing required quantities against `available` and `available + incoming`:
    - If any item exceeds `available + incoming`, the order is rejected.
    - If any item exceeds `available` alone but is covered by `incoming`, the
      order requires a delay and the fulfillment date is pushed to the latest
      `restock_date` across all backordered items.
    - Otherwise, the order is ready for immediate fulfillment today.

    Args:
        quote_data (dict): Cart payload (`{'items': [...]}`) or legacy quote dict.

    Returns:
        tuple[bool, str | None, str]:
            - is_possible (bool): True if fulfillable now or on a pushed date.
            - order_date (str | None): ISO date ('YYYY-MM-DD') of fulfillment, or None if rejected.
            - status_msg (str): 'READY NOW', 'DELAY REQUIRED', or a detailed 'REJECTED: ...' reason.
    """
    lines = normalize_order_lines(quote_data)
    if not lines:
        return False, None, "REJECTED: Order contains no line items."

    latest_restock_date = datetime.now()
    requires_delay = False

    for item in lines:
        needed = item['quantity']
        allocated = item.get('allocated', 0)
        available = item['inventory'] - allocated
        incoming = item.get('incoming') or 0

        if needed > available:
            if not incoming or needed > (available + incoming):
                return False, None, (
                    f"REJECTED: '{item['name']}' requires {needed:g}, but warehouse only has "
                    f"{max(0, available)} available ({item['inventory']} on hand, {allocated} allocated) "
                    f"and {incoming} incoming."
                )
            requires_delay = True
            item_date = (
                datetime.strptime(item['restock_date'], '%Y-%m-%d')
                if item.get('restock_date')
                else datetime.now()
            )
            latest_restock_date = max(latest_restock_date, item_date)

    if requires_delay:
        return True, latest_restock_date.strftime('%Y-%m-%d'), "DELAY REQUIRED"
    return True, datetime.now().strftime('%Y-%m-%d'), "READY NOW"


def submit_order(quote_data, customer, grand_total, order_date, created_by=None, ship_to_address=None):
    """
    Atomically persist an allocated order, soft-reserve stock, and bill the customer.

    Supports both Multi-Line Carts (`{'items': [...]}`) and legacy single-hero
    quote dictionaries via `normalize_order_lines()`. Within one transaction:
    1. Creates the invoice header in `orders` with `order_status = 'ALLOCATED'`.
    2. Inserts every line item into `order_items`, locking in both
       `price_at_sale` and fully landed `cost_at_sale` (`base_cost + avg_freight_cost`).
    3. Soft-allocates stock by incrementing `inventory_status.quantity_allocated`.
    4. Adds `grand_total` to the customer's `unpaid_balance` if not a Guest order.

    Args:
        quote_data (dict): Cart payload or legacy hero quote dict.
        customer (dict | None): Customer record dict, or None for Guest checkouts.
        grand_total (float): Total dollar value of the finalized order.
        order_date (str): Target fulfillment/order date in 'YYYY-MM-DD' format.
    """
    lines = normalize_order_lines(quote_data)
    if not lines:
        print("[!] Cannot submit an empty order.")
        return None

    connection = database.get_connection()
    cursor = connection.cursor()
    invoice_nbr = get_next_invoice_number()
    # Guest orders are logged under account number 0
    acct_num = customer['account_number'] if customer else 0

    try:
        # Ensure reserved Guest account #0 exists to satisfy the orders.account_number foreign key
        if not customer:
            cursor.execute("""
                INSERT OR IGNORE INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
                VALUES (0, 'GUEST', 0.0, 0.0)
            """)

        # 1. Insert the order header record in ALLOCATED status (awaiting truck loading)
        actor = created_by if created_by else auth.get_current_username()
        cursor.execute(
            "INSERT INTO orders (invoice_number, account_number, order_date, order_status, created_by, ship_to_address) VALUES (?, ?, ?, 'ALLOCATED', ?, ?)",
            (invoice_nbr, acct_num, order_date, actor, ship_to_address)
        )

        # 2. Log every normalized line item with locked POS price/landed cost and soft-allocate stock
        for item in lines:
            prod_id = int(item['id'])
            qty_needed = item['quantity']
            landed_cost = float(item.get('base_cost', 0.0)) + float(item.get('avg_freight_cost', 0.0))
            cursor.execute(
                "INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale) VALUES (?, ?, ?, ?, ?)",
                (invoice_nbr, prod_id, qty_needed, item['price'], landed_cost)
            )
            cursor.execute(
                "UPDATE inventory_status SET quantity_allocated = quantity_allocated + ? WHERE product_id = ?",
                (qty_needed, prod_id)
            )

        # 3. Update the customer's unpaid balance ledger (skipped for Guest checkouts)
        if customer:
            cursor.execute("UPDATE customers SET unpaid_balance = unpaid_balance + ? WHERE account_number = ?",
                           (grand_total, acct_num))

        connection.commit()
        print(f"\n[SUCCESS] Invoice #{invoice_nbr} successfully logged for {order_date} (Status: ALLOCATED).")
        print(f"Stock soft-allocated (awaiting truck loading) and ${grand_total:,.2f} charged to record.")
        return invoice_nbr
    except sqlite3.Error as e:
        connection.rollback()
        print(f"Transaction failed! Changes rolled back. Error: {e}")
        return None
    finally:
        connection.close()


def modify_quote(quote_data):
    """
    Interactively adjust hero/accessory quantities or remove add-ons from a quote.

    Updates `quote_data` in place (normalizing edited accessory counts back into
    `quantity_multiplier` relative to the hero quantity) and refreshes
    `quote_data['warnings']` via `quotes.rebuild_stock_warnings()` after every
    change so stock alerts and feasibility checks remain accurate.

    Args:
        quote_data (dict): Active quote payload produced by `quotes.generate_quote()`.

    Returns:
        dict: The updated `quote_data` dictionary.
    """
    while True:
        print("\n--- Modify Quote ---")
        print(f"01: Change Main Item Quantity (Current: {quote_data['quantity']:g} {quote_data['hero']['unit']})")
        print("02: Edit Accessory Quantity")
        print("03: Remove an Accessory")
        print("04: Done Modifying")

        choice = input("\nSelect Modification Option: ").strip()

        match choice:
            case '01':
                try:
                    new_qty = float(input("Enter new main item quantity: "))
                    if new_qty <= 0:
                        print("[!] Quantity must be greater than zero.")
                        continue
                    quote_data['quantity'] = new_qty
                    quote_data['warnings'] = quotes.rebuild_stock_warnings(
                        quote_data['hero'], quote_data['quantity'], quote_data['accessories']
                    )
                    print(f"[SUCCESS] Main quantity updated to {new_qty:g}.")
                except ValueError:
                    print("[!] Invalid numeric entry.")

            case '02':
                accs = quote_data['accessories']
                if accs == "None" or not accs:
                    print("[!] No accessories on this quote.")
                    continue

                print("\nCurrent Accessories:")
                for idx, acc in enumerate(accs, start=1):
                    curr_qty = math.ceil(quote_data['quantity'] * acc['quantity_multiplier'])
                    print(f"  {idx:02d}: {acc['name']} (Current Qty: {curr_qty})")

                try:
                    sel = int(input("Select accessory number to edit: "))
                    if not (1 <= sel <= len(accs)):
                        print("[!] Selection out of range.")
                        continue
                    new_acc_qty = float(input(f"Enter new quantity for {accs[sel - 1]['name']} (0 to remove): "))
                    if new_acc_qty < 0:
                        print("[!] Quantity cannot be negative.")
                        continue
                    if new_acc_qty == 0:
                        removed = accs.pop(sel - 1)
                        if not accs:
                            quote_data['accessories'] = "None"
                        print(f"[SUCCESS] Removed {removed['name']} from quote.")
                    else:
                        accs[sel - 1]['quantity_multiplier'] = new_acc_qty / quote_data['quantity']
                        print(f"[SUCCESS] Updated {accs[sel - 1]['name']} to {math.ceil(new_acc_qty)} units.")
                    quote_data['warnings'] = quotes.rebuild_stock_warnings(
                        quote_data['hero'], quote_data['quantity'], quote_data['accessories']
                    )
                except ValueError:
                    print("[!] Invalid numeric entry.")

            case '03':
                accs = quote_data['accessories']
                if accs == "None" or not accs:
                    print("[!] No accessories on this quote.")
                    continue

                print("\nCurrent Accessories:")
                for idx, acc in enumerate(accs, start=1):
                    print(f"  {idx:02d}: {acc['name']}")

                try:
                    sel = int(input("Select accessory number to remove: "))
                    if not (1 <= sel <= len(accs)):
                        print("[!] Selection out of range.")
                        continue
                    removed = accs.pop(sel - 1)
                    if not accs:
                        quote_data['accessories'] = "None"
                    quote_data['warnings'] = quotes.rebuild_stock_warnings(
                        quote_data['hero'], quote_data['quantity'], quote_data['accessories']
                    )
                    print(f"[SUCCESS] Removed {removed['name']} from quote.")
                except ValueError:
                    print("[!] Invalid numeric entry.")

            case '04':
                return quote_data

            case _:
                print("Invalid selection.")


def handle_quote_actions(quote_data, customer=None):
    """
    Present a generated quote to the user and handle submission, modification, or disposal.

    Recalculates the grand total on each loop iteration, displays the quote
    summary, and prompts the user to submit, modify quantities/accessories, or discard.
    Before submitting, enforces customer credit-limit checks, stock feasibility
    checks, and explicit user confirmation if a "Push Order Date" delay is needed.

    Args:
        quote_data (dict): Quote payload produced by `quotes.generate_quote()`.
        customer (dict | None): Associated customer record, or None for Guest.
    """
    while True:
        # Compute grand total across the hero item and any rounded-up accessory counts
        hero_total = quote_data['hero']['price'] * quote_data['quantity']
        accessory_total = 0
        if quote_data['accessories'] != "None":
            accessory_total = sum((acc['price'] * math.ceil(quote_data['quantity'] * acc['quantity_multiplier']))
                                  for acc in quote_data['accessories'])
        grand_total = hero_total + accessory_total

        quotes.display_quote(quote_data['hero'], quote_data['quantity'], quote_data['accessories'],
                             quote_data['warnings'])

        print(f" --- Customer: {customer['customer_name'] if customer else 'Guest'} --- ")
        print("01: Submit and Finalize Order")
        print("02: Modify Quantities (Add/Remove items)")
        print("03: Discard Quote")

        choice = input("\nEnter Selection: ")
        match choice:
            case "01":
                # Gate 1: Verify customer credit availability (Guest accounts bypass credit check)
                if customer:
                    allowed, message = customers.check_credit_status(customer, grand_total)
                    if not allowed:
                        print(f"\n{message}")
                        continue

                # Gate 2: Verify warehouse + incoming stock can cover the entire order
                is_possible, order_date, status_msg = check_order_feasibility(quote_data)
                if not is_possible:
                    print(f"\n[!] ORDER BLOCKED: {status_msg}\nPlease modify quantities or discard the quote.")
                    continue

                # Gate 3: If stock requires waiting for an incoming truck, confirm pushed date
                if order_date != datetime.now().strftime('%Y-%m-%d'):
                    print(
                        f"\n[!] INVENTORY SHORTAGE: This order exceeds current on-hand stock.\nThe earliest we can fulfill this entire order is: {order_date}")
                    if input("Would you like to reserve this stock and push the order date? (y/n): ").lower() != 'y':
                        print("Order cancelled by user.")
                        continue

                submit_order(quote_data, customer, grand_total, order_date)
                break
            case "02":
                modify_quote(quote_data)
            case "03":
                if input("Are you sure you'd like to discard this quote? (y/n): ").lower() == "y":
                    print("Quote discarded")
                    break


def handle_cart_actions(cart, customer=None):
    """
    Interactive multi-line quote/order builder allowing standalone SKUs and estimator packages.

    Supports mixing any catalog items (e.g., siding, roofing, spray foam, corrugated panels)
    with full kit/site-estimated packages on one invoice, enforcing customer credit,
    aggregated ATP feasibility, and push-date confirmation before submission.

    Args:
        cart (dict): Active cart dictionary created by `quotes.create_empty_cart()`.
        customer (dict | None): Associated customer record, or None for Guest.
    """
    while True:
        quotes.display_cart(cart)
        grand_total = quotes.calculate_cart_total(cart)

        print(f" --- Customer: {customer['customer_name'] if customer else 'Guest'} ---")
        print("01: Add Standalone Product (Any SKU)")
        print("02: Add Estimated Job Package (Kit / Site Estimator)")
        print("03: Edit Line Item Quantity")
        print("04: Remove Line Item")
        print("05: Submit and Finalize Order")
        print("06: Discard Quote / Cart")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                prod_id = input("Enter Product ID: ").strip()
                product = quotes.fetch_product_for_cart(prod_id)
                if not product:
                    print(f"[!] Product ID '{prod_id}' not found.")
                    continue
                try:
                    qty = float(input(f"Enter quantity of {product['unit']}s: ").strip())
                except ValueError:
                    print("[!] Invalid numeric quantity.")
                    continue
                if quotes.add_line_to_cart(cart, product, qty, package_label="Standalone"):
                    print(f"[SUCCESS] Added {qty:g} {product['unit']} of {product['name']} to cart.")

            case '02':
                prod_id = input("Enter Main / Hero Product ID for package: ").strip()
                if not prod_id:
                    print("[!] Invalid Product ID.")
                    continue
                pkg_quote = quotes.generate_quote(prod_id)
                if pkg_quote:
                    count = quotes.add_package_to_cart(cart, pkg_quote)
                    print(f"[SUCCESS] Added/merged {count} package line(s) into cart.")

            case '03':
                if not cart['items']:
                    print("[!] Cart is empty.")
                    continue
                try:
                    sel = int(input("Select line # to edit: ").strip())
                    if not (1 <= sel <= len(cart['items'])):
                        print("[!] Selection out of range.")
                        continue
                    new_qty = float(input(f"Enter new quantity for {cart['items'][sel - 1]['name']} (0 to remove): ").strip())
                    if new_qty < 0:
                        print("[!] Quantity cannot be negative.")
                        continue
                    if new_qty == 0:
                        removed = cart['items'].pop(sel - 1)
                        print(f"[SUCCESS] Removed {removed['name']} from cart.")
                    else:
                        cart['items'][sel - 1]['quantity'] = new_qty
                        print(f"[SUCCESS] Updated {cart['items'][sel - 1]['name']} to {new_qty:g}.")
                    cart['warnings'] = quotes.rebuild_cart_warnings(cart['items'])
                except ValueError:
                    print("[!] Invalid numeric entry.")

            case '04':
                if not cart['items']:
                    print("[!] Cart is empty.")
                    continue
                try:
                    sel = int(input("Select line # to remove: ").strip())
                    if not (1 <= sel <= len(cart['items'])):
                        print("[!] Selection out of range.")
                        continue
                    removed = cart['items'].pop(sel - 1)
                    cart['warnings'] = quotes.rebuild_cart_warnings(cart['items'])
                    print(f"[SUCCESS] Removed {removed['name']} from cart.")
                except ValueError:
                    print("[!] Invalid numeric entry.")

            case '05':
                if not cart['items']:
                    print("[!] Cannot submit an empty cart. Add at least one item.")
                    continue

                # Gate 1: Customer credit limit verification
                if customer:
                    allowed, message = customers.check_credit_status(customer, grand_total)
                    if not allowed:
                        print(f"\n{message}")
                        continue

                # Gate 2: Aggregated ATP stock feasibility across all lines
                is_possible, order_date, status_msg = check_order_feasibility(cart)
                if not is_possible:
                    print(f"\n[!] ORDER BLOCKED: {status_msg}\nPlease modify quantities or discard the cart.")
                    continue

                # Gate 3: Confirm push order date when waiting on incoming POs
                if order_date != datetime.now().strftime('%Y-%m-%d'):
                    print(
                        f"\n[!] INVENTORY SHORTAGE: This order exceeds current on-hand stock.\n"
                        f"The earliest we can fulfill this entire order is: {order_date}"
                    )
                    if input("Would you like to reserve this stock and push the order date? (y/n): ").lower() != 'y':
                        print("Order cancelled by user.")
                        continue

                submit_order(cart, customer, grand_total, order_date)
                break

            case '06':
                if input("Are you sure you'd like to discard this cart? (y/n): ").lower() == 'y':
                    print("Cart discarded.")
                    break

            case _:
                print("Invalid selection.")


def start_quote_flow():
    """
    Initiate the interactive multi-line Quote / New Order workflow.

    Prompts for a Customer Account Number (or 0/blank for Guest), initializes
    an empty multi-line cart, and hands off to `handle_cart_actions()` so the
    user can combine standalone SKUs and estimated job packages on one invoice.
    """
    print("\n ----- Customer Selection -----")
    account_number = input("Enter Customer Account Number or 0 for Guest: ").strip()
    if account_number and account_number != "0":
        current_customer = customers.find_customer(account_number)
        if not current_customer:
            print(f"[!] Customer Account #{account_number} not found. Enter 0 for Guest or verify the account number.")
            return
    else:
        current_customer = None

    cart = quotes.create_empty_cart()
    handle_cart_actions(cart, current_customer)


def get_invoice_data(invoice_number):
    """
    Fetch all header and line-item details for a single historical invoice.

    Joins `orders`, `order_items`, `products`, `brands`, and (left-joined)
    `customers` so Guest invoices without a customer row still resolve cleanly.
    Line totals are computed dynamically from locked-in `price_at_sale`.

    Args:
        invoice_number (int | str): Invoice number to retrieve.

    Returns:
        list[dict] | None: List of line-item dicts for the invoice, or None if
                           not found or a database error occurs.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        sql_query = """
            SELECT o.invoice_number, o.order_date as date, o.order_status, o.shipped_date,
                   o.account_number, COALESCE(o.created_by, 'system') as created_by,
                   o.ship_to_address,
                   b.brand_name as brand, p.product_name as name, 
                   oi.quantity, p.unit, (oi.quantity * oi.price_at_sale) as line_total,
                   c.customer_name
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            JOIN products p ON oi.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            LEFT JOIN customers c ON o.account_number = c.account_number
            WHERE o.invoice_number = ?
        """
        cursor.execute(sql_query, (invoice_number,))
        rows = cursor.fetchall()
        return [dict(row) for row in rows] if rows else None
    except sqlite3.Error as e:
        print(f"Error fetching invoice data:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def display_invoice(invoice_data):
    """
    Render a formatted single-invoice receipt to the terminal.

    Args:
        invoice_data (list[dict] | None): Line-item records returned by `get_invoice_data()`.
    """
    if not invoice_data:
        print("\n[!] No invoice data to display.")
        return

    # Extract shared header metadata from the first line item
    header = invoice_data[0]
    customer = header['customer_name'] if header['customer_name'] else "GUEST"
    status = header.get('order_status', 'SHIPPED')
    shipped_date = header.get('shipped_date')

    print("\n" + "=" * 60)
    print(f"{'INVOICE: #' + str(header['invoice_number']):^60}")
    print(f"{'Date: ' + header['date']:^60}")
    print(f"{'Status: ' + status:^60}")
    if shipped_date:
        print(f"{'Shipped: ' + shipped_date:^60}")
    print(f"{'Customer: ' + customer:^60}")
    if header.get('ship_to_address'):
        print(f"Ship To: {header['ship_to_address']}")
    if header.get('created_by'):
        print(f"{'Entered By: ' + str(header['created_by']):^60}")
    print("=" * 60)

    # Print each line item and accumulate the invoice grand total
    grand_total = 0
    for row in invoice_data:
        print(
            f"- {row['brand']} {row['name']:.<35} {row['quantity']:>5} {row['unit']:<6} | ${row['line_total']:>10,.2f}")
        grand_total += row['line_total']

    print("-" * 60)
    print(f"{'TOTAL DUE:':>48} ${grand_total:>10,.2f}")
    print("=" * 60 + "\n")


def get_recent_orders_summary():
    """
    Query an aggregated summary of all historical orders, newest first.

    Groups `order_items` by `invoice_number` to compute each order's total
    revenue using locked-in `price_at_sale` values, substituting 'GUEST'
    for orders with no matching customer record.

    Returns:
        list[dict] | None: List of order summary dicts ordered descending by
                           invoice number, or None on database error.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        sql_query = """
            SELECT o.invoice_number, o.order_date as date, o.order_status as status,
                   COALESCE(c.customer_name, 'GUEST') as customer,
                   SUM(oi.quantity * oi.price_at_sale) as order_total
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            LEFT JOIN customers c ON o.account_number = c.account_number
            GROUP BY o.invoice_number
            ORDER BY o.invoice_number DESC
        """
        cursor.execute(sql_query)
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        print(f"Database Error: {e}")
        return None
    finally:
        if connection:
            connection.close()


def display_order_ledger(summary_data):
    """
    Print the formatted historical Sales Ledger table to the terminal.

    Args:
        summary_data (list[dict]): Order summary rows from `get_recent_orders_summary()`.
    """
    print("\n" + "=" * 82)
    print(f"{'SALES LEDGER / ORDER HISTORY':^82}")
    print("=" * 82)
    print(f"{'INV #':<10} | {'Date':<12} | {'Status':<10} | {'Customer':<25} | {'Total'}")
    print("-" * 82)
    for row in summary_data:
        print(f"{row['invoice_number']:<10} | {row['date']:<12} | {row['status']:<10} | "
              f"{row['customer']:<25} | ${row['order_total']:>10,.2f}")
    print("=" * 82)


def order_history_manager():
    """
    Run the interactive Order History & Invoice Drill-Down viewer.

    Continuously refreshes and displays the sales ledger, allowing the user to
    inspect any individual invoice by number until they enter 'q' (or blank)
    to return to the Main Menu.
    """
    while True:
        summary = get_recent_orders_summary()
        if not summary:
            print("\n[!] No order history found.")
            break
        display_order_ledger(summary)
        choice = input("\nEnter Invoice # to view details (or 'q' to return to Main Menu): ").strip()

        if choice.lower() == 'q' or not choice:
            break

        # Drill down into the requested invoice's itemized receipt
        invoice_data = get_invoice_data(choice)
        if invoice_data:
            display_invoice(invoice_data)
            input("Press Enter to return to the Ledger...")
        else:
            print(f"Invoice #{choice} not found.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def place_order(
    items,
    account_number=None,
    allow_push_date=False,
    created_by=None,
    ship_to_address_id=None,
    ship_to_address=None,
):
    """
    Validate credit, ATP stock feasibility, and atomically submit a multi-line order.

    Always loads live pricing, landed costs, and inventory status from SQLite via
    `quotes.fetch_product_for_cart()` so HTTP clients cannot tamper with prices.

    Args:
        items (list[dict]): Line specs `[{'product_id': int, 'quantity': float, 'package_label': str?}]`.
        account_number (int | None): Registered customer account #, or None/0 for Guest.
        allow_push_date (bool): Whether caller confirmed pushing order date for incoming POs.
        created_by (str | None): Explicit operator username for attribution.

    Returns:
        dict: `{ok, invoice_number, order_date, grand_total, requires_delay, warnings, message}`.
    """
    if not items:
        return {
            'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
            'requires_delay': False, 'warnings': [], 'message': 'Order must include at least one line item.',
        }

    customer = None
    if account_number not in (None, '', 0, '0'):
        customer = customers.find_customer(account_number)
        if not customer:
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
                'requires_delay': False, 'warnings': [], 'message': f"Customer account #{account_number} not found.",
            }

    cart = quotes.create_empty_cart()
    for entry in items:
        pid = entry.get('product_id') if isinstance(entry, dict) else None
        qty = entry.get('quantity') if isinstance(entry, dict) else None
        label = (entry.get('package_label') or 'Standalone') if isinstance(entry, dict) else 'Standalone'
        product = quotes.fetch_product_for_cart(pid)
        if not product:
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
                'requires_delay': False, 'warnings': [], 'message': f"Product #{pid} not found.",
            }
        if not quotes.add_line_to_cart(cart, product, qty, package_label=label):
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
                'requires_delay': False, 'warnings': [], 'message': f"Invalid quantity for Product #{pid}.",
            }

    grand_total = quotes.calculate_cart_total(cart)
    if customer:
        allowed, msg = customers.check_credit_status(customer, grand_total)
        if not allowed:
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': grand_total,
                'requires_delay': False, 'warnings': cart['warnings'], 'message': msg,
            }

    is_possible, order_date, status_msg = check_order_feasibility(cart)
    if not is_possible:
        return {
            'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': grand_total,
            'requires_delay': False, 'warnings': cart['warnings'], 'message': status_msg,
        }

    requires_delay = (status_msg == 'DELAY REQUIRED')
    if requires_delay and not allow_push_date:
        return {
            'ok': False, 'invoice_number': None, 'order_date': order_date, 'grand_total': grand_total,
            'requires_delay': True, 'warnings': cart['warnings'],
            'message': f"Order exceeds current on-hand stock. Earliest ship date is {order_date}. Confirm push date to reserve.",
        }

    resolved_ship_to = None
    if ship_to_address_id is not None:
        if not customer:
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
                'requires_delay': False, 'warnings': [],
                'message': 'A registered customer account is required to use a saved delivery address.',
            }
        addrs = customers.get_customer_addresses(customer['account_number'])
        match = next((a for a in addrs if int(a['address_id']) == int(ship_to_address_id)), None)
        if not match:
            return {
                'ok': False, 'invoice_number': None, 'order_date': None, 'grand_total': 0.0,
                'requires_delay': False, 'warnings': [],
                'message': f"Delivery address #{ship_to_address_id} not found for Account #{customer['account_number']}.",
            }
        resolved_ship_to = match['formatted']
        if match.get('delivery_instructions'):
            resolved_ship_to = f"{resolved_ship_to} ({match['delivery_instructions']})"
    elif ship_to_address and str(ship_to_address).strip():
        resolved_ship_to = str(ship_to_address).strip()

    invoice_nbr = submit_order(
        cart, customer, grand_total, order_date,
        created_by=created_by, ship_to_address=resolved_ship_to,
    )
    if invoice_nbr is None:
        return {
            'ok': False, 'invoice_number': None, 'order_date': order_date, 'grand_total': grand_total,
            'requires_delay': requires_delay, 'warnings': cart['warnings'], 'message': 'Order submission failed.',
        }

    return {
        'ok': True, 'invoice_number': int(invoice_nbr), 'order_date': order_date,
        'grand_total': grand_total, 'requires_delay': requires_delay,
        'ship_to_address': resolved_ship_to,
        'warnings': cart['warnings'], 'message': f"Invoice #{invoice_nbr} created for {order_date}.",
    }


def get_sales_kpis(period='all', as_of_date=None):
    """Return period-scoped order counts, revenue, AOV, and YoY comparison for Sales managers."""
    import analytics

    start_date, end_date, prior_start, prior_end = analytics.resolve_period_window(period, as_of_date=as_of_date)
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        clauses = []
        params = []
        if start_date:
            clauses.append("o.order_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("o.order_date <= ?")
            params.append(end_date)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        cursor.execute(f"""
            SELECT
                COALESCE(SUM(CASE WHEN o.order_status != 'CANCELLED' THEN 1 ELSE 0 END), 0) AS active_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'SHIPPED' THEN 1 ELSE 0 END), 0) AS shipped_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'ALLOCATED' THEN 1 ELSE 0 END), 0) AS allocated_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'CANCELLED' THEN 1 ELSE 0 END), 0) AS cancelled_orders
            FROM orders o
            {where_sql}
        """, tuple(params))
        hdr = cursor.fetchone()

        rev_clauses = ["o.order_status != 'CANCELLED'"] + clauses
        cursor.execute(f"""
            SELECT COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS rev
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            WHERE {' AND '.join(rev_clauses)}
        """, tuple(params))
        rev = round(float(cursor.fetchone()['rev'] or 0.0), 2)
        total_orders = int(hdr['active_orders'] or 0)

        result = {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'total_orders': total_orders,
            'shipped_orders': int(hdr['shipped_orders'] or 0),
            'allocated_orders': int(hdr['allocated_orders'] or 0),
            'cancelled_orders': int(hdr['cancelled_orders'] or 0),
            'total_revenue': rev,
            'average_order_value': round(rev / total_orders, 2) if total_orders > 0 else 0.0,
        }
        if prior_start and prior_end:
            cursor.execute("""
                SELECT COUNT(DISTINCT o.invoice_number) AS p_orders,
                       COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS p_rev
                FROM orders o
                JOIN order_items oi ON o.invoice_number = oi.invoice_number
                WHERE o.order_status != 'CANCELLED' AND o.order_date >= ? AND o.order_date <= ?
            """, (prior_start, prior_end))
            pr = cursor.fetchone()
            p_rev = round(float(pr['p_rev'] or 0.0), 2)
            p_ord = int(pr['p_orders'] or 0)
            result['yoy_comparison'] = {
                'prior_start_date': prior_start,
                'prior_end_date': prior_end,
                'prior_revenue': p_rev,
                'prior_orders': p_ord,
                'revenue_delta_pct': analytics._pct_change(rev, p_rev),
                'orders_delta_pct': analytics._pct_change(total_orders, p_ord),
            }
        return result
    except sqlite3.Error:
        return {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'total_orders': 0, 'shipped_orders': 0, 'allocated_orders': 0,
            'cancelled_orders': 0, 'total_revenue': 0.0, 'average_order_value': 0.0,
        }
    finally:
        if connection:
            connection.close()


