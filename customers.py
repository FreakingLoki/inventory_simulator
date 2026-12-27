"""
Customer Account & Financial Ledger Management Module.

Provides client lookup utilities, credit-limit authorization checks for
order submission, new account onboarding, payment recording, and the
interactive Customer Management CLI menu.
"""

import sqlite3
from datetime import datetime
import auth
import database


def find_customer(account_number):
    """
    Retrieve a customer's profile and ledger record by account number.

    Args:
        account_number (int | str): The unique account number to look up.

    Returns:
        dict | None: A dictionary of the customer's database columns if found,
                     or None if no matching account exists or an error occurs.
    """
    connection = None
    try:
        # Use sqlite3.Row so the fetched record can be converted directly to a dict
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM customers WHERE account_number = ?", (account_number,))
        customer = cursor.fetchone()
        return dict(customer) if customer else None
    except Exception as e:
        print(f"Error:\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def check_credit_status(customer, order_total):
    """
    Evaluate whether a customer's available credit covers a proposed order total.

    Calculates the customer's projected balance (`unpaid_balance + order_total`)
    and compares it against their `credit_limit`.

    Args:
        customer (dict): Customer record containing 'unpaid_balance' and 'credit_limit'.
        order_total (float): Grand total of the quote/order being evaluated.

    Returns:
        tuple[bool, str]: (True, approval message) if within credit limit, or
                          (False, denial message detailing the overage) if exceeded.
    """
    projected_balance = customer['unpaid_balance'] + order_total
    if projected_balance > customer['credit_limit']:
        overage = projected_balance - customer['credit_limit']
        return False, f"Credit Denied: Order Total ${order_total:,.2f} is ${overage:,.2f} over the limit."
    return True, "Credit approved."


def add_customer():
    """
    Interactively onboard a new customer account into the database.

    Prompts for a unique customer name and whole-dollar credit limit,
    validates that no duplicate customer name exists, assigns the next
    sequential account number (starting at 1001), and inserts the new
    account with a $0.00 starting unpaid balance.
    """
    print(f"\n--- Adding a new customer ---")
    new_customer_name = input("Enter the customer's name: ").strip()
    if not new_customer_name:
        print("[!] Customer name cannot be empty.")
        return

    # Validate that the credit limit is a non-negative whole number
    try:
        new_customer_credit_limit = int(input("Enter the customer's credit limit: "))
        if new_customer_credit_limit < 0:
            print("[!] Credit limit cannot be negative.")
            return
    except ValueError:
        print("Invalid entry. Credit limit must be a whole number.")
        return

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # Prevent duplicate accounts under the same customer name (case-insensitive)
        cursor.execute("SELECT * FROM customers WHERE LOWER(customer_name) = LOWER(?)", (new_customer_name,))
        existing_customer = cursor.fetchone()

        if existing_customer is None:
            # Generate the next sequential account number, defaulting to 1001 if table is empty
            cursor.execute("SELECT MAX(account_number) FROM customers")
            max_account = cursor.fetchone()[0]
            new_account_number = (max_account + 1) if max_account else 1001

            # Insert the new customer profile with zero initial debt
            cursor.execute("""
                INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance) 
                VALUES (?, ?, ?, ?)
            """, (new_account_number, new_customer_name, new_customer_credit_limit, 0.0))

            connection.commit()
            print(
                f"[SUCCESS] {new_customer_name} added as Account #{new_account_number} with a credit limit of ${new_customer_credit_limit:,}")
        else:
            print("[!] A customer with that name already exists. Customers need to have unique names.")

    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def record_payment():
    """
    Record a customer payment and atomically reduce their unpaid balance.

    Looks up the customer by account number, validates a positive payment
    amount, logs an immutable payment record in the `payments` table, and
    deducts the payment from `customers.unpaid_balance` while updating
    `last_payment_date` within a single SQL transaction.
    """
    print(f"\n--- Record Customer Payment ---")
    account_number = input("Enter Customer Account Number: ").strip()
    customer = find_customer(account_number)

    if not customer:
        print("[!] Customer not found.")
        return

    print(f"Customer: {customer['customer_name']}")
    print(f"Current Unpaid Balance: ${customer['unpaid_balance']:,.2f}")

    # Parse and validate that the entered payment amount is strictly positive
    try:
        payment_amount = float(input("Enter payment amount: $"))
        if payment_amount <= 0:
            print("Payment must be greater than zero.")
            return
    except ValueError:
        print("Invalid entry. Please enter a valid dollar amount.")
        return

    payment_date = datetime.now().strftime('%Y-%m-%d')
    connection = None

    try:
        connection = database.get_connection()
        cursor = connection.cursor()

        # 1. Log the permanent payment transaction record for audit history
        actor = auth.get_current_username()
        cursor.execute("""
            INSERT INTO payments (account_number, payment_amount, payment_date, recorded_by) 
            VALUES (?, ?, ?, ?)
        """, (account_number, payment_amount, payment_date, actor))

        # 2. Update the active customer financial ledger
        cursor.execute("""
            UPDATE customers 
            SET unpaid_balance = unpaid_balance - ?, 
                last_payment_date = ?
            WHERE account_number = ?
        """, (payment_amount, payment_date, account_number))

        connection.commit()
        new_balance = customer['unpaid_balance'] - payment_amount
        print(f"[SUCCESS] ${payment_amount:,.2f} applied to account. New balance: ${new_balance:,.2f}")

    except sqlite3.Error as e:
        # Roll back both inserts/updates if either statement fails
        if connection:
            connection.rollback()
        print(f"Database Error: Transaction rolled back.\n{e}")
    finally:
        if connection:
            connection.close()


def list_customers():
    """
    Display a formatted directory of all registered customer accounts.

    Excludes the reserved Guest account (`account_number = 0`) and displays
    credit limits, current unpaid balances, available remaining credit, and
    last payment dates ordered by account number.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT account_number, customer_name, credit_limit, unpaid_balance, last_payment_date
            FROM customers
            WHERE account_number != 0
            ORDER BY account_number ASC
        """)
        rows = cursor.fetchall()

        if not rows:
            print("\n[!] No registered customers found.")
            return

        print("\n" + "=" * 96)
        print(f"{'CUSTOMER DIRECTORY':^96}")
        print("=" * 96)
        print(
            f"{'Acct #':<8} | {'Customer Name':<26} | {'Credit Limit':>12} | "
            f"{'Unpaid Bal':>12} | {'Available':>12} | {'Last Payment'}"
        )
        print("-" * 96)
        for row in rows:
            available = max(0.0, row['credit_limit'] - row['unpaid_balance'])
            last_pay = row['last_payment_date'] or "N/A"
            print(
                f"{row['account_number']:<8} | {row['customer_name'][:26]:<26} | "
                f"${row['credit_limit']:>11,.2f} | ${row['unpaid_balance']:>11,.2f} | "
                f"${available:>11,.2f} | {last_pay}"
            )
        print("=" * 96 + "\n")
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def view_payment_history():
    """
    Display all recorded payment transactions for a specific customer account.

    Looks up the customer by account number, retrieves all matching records from
    `payments` (newest first), and prints an itemized payment ledger with the
    cumulative total paid.
    """
    print("\n--- Customer Payment History ---")
    account_number = input("Enter Customer Account Number: ").strip()
    customer = find_customer(account_number)
    if not customer:
        print("[!] Customer not found.")
        return

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT payment_id, payment_amount, payment_date
            FROM payments
            WHERE account_number = ?
            ORDER BY payment_date DESC, payment_id DESC
        """, (account_number,))
        rows = cursor.fetchall()

        if not rows:
            print(f"[!] No payment history found for {customer['customer_name']} (#{account_number}).")
            return

        print("\n" + "=" * 56)
        print(f"{'PAYMENT HISTORY: ' + customer['customer_name'] + ' (#' + str(account_number) + ')':^56}")
        print("=" * 56)
        print(f"{'Pay ID':<8} | {'Date':<14} | {'Amount':>14}")
        print("-" * 56)
        total_paid = 0.0
        for row in rows:
            total_paid += row['payment_amount']
            print(f"{row['payment_id']:<8} | {row['payment_date']:<14} | ${row['payment_amount']:>13,.2f}")
        print("-" * 56)
        print(f"{'Total Payments Recorded:':<25} ${total_paid:>13,.2f}")
        print("=" * 56 + "\n")
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def update_credit_limit():
    """
    Update the approved credit limit for an existing registered customer.

    Displays the customer's current limit and unpaid balance, validates a
    non-negative whole-dollar credit limit, and persists the update.
    """
    print("\n--- Update Customer Credit Limit ---")
    account_number = input("Enter Customer Account Number: ").strip()
    customer = find_customer(account_number)
    if not customer:
        print("[!] Customer not found.")
        return

    print(
        f"Customer: {customer['customer_name']} | Current Limit: ${customer['credit_limit']:,.2f} | "
        f"Unpaid Balance: ${customer['unpaid_balance']:,.2f}"
    )

    try:
        new_limit = int(input("Enter new credit limit: "))
        if new_limit < 0:
            print("[!] Credit limit cannot be negative.")
            return
    except ValueError:
        print("Invalid entry. Credit limit must be a whole number.")
        return

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "UPDATE customers SET credit_limit = ? WHERE account_number = ?",
            (new_limit, account_number),
        )
        connection.commit()
        print(f"[SUCCESS] Credit limit for {customer['customer_name']} updated to ${new_limit:,}.")
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def customer_management_menu():
    """
    Display and handle the interactive Customer Management submenu.

    Loops until the user selects '99' to return to the Main Menu, providing
    access to account lookup, customer directory listing, onboarding, payment
    recording, payment history inspection, and credit limit updates.
    """
    while True:
        user = auth.get_current_user()
        can_finance = (user is None) or auth.has_permission('FINANCE_MANAGE', user)

        print(f"\n--- Customer Management ---")
        print("01: Look Up Customer Account")
        print("02: List All Customers")
        print("03: Add New Customer")
        if can_finance:
            print("04: Record a Payment")
            print("05: View Payment History")
            print("06: Update Credit Limit")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ")

        if choice in ('04', '05', '06') and not can_finance:
            print("[!] Access denied: FINANCE or ADMIN role required.")
            continue

        match choice:
            case '01':
                # Quick inline lookup displaying credit limit and current balance
                acct = input("\nEnter Account Number: ").strip()
                cust = find_customer(acct)
                if cust:
                    print(
                        f"\nCustomer: {cust['customer_name']} | Limit: ${cust['credit_limit']:,.2f} | Balance: ${cust['unpaid_balance']:,.2f}")
                else:
                    print("[!] Customer not found.")
            case '02':
                list_customers()
            case '03':
                add_customer()
            case '04':
                record_payment()
            case '05':
                view_payment_history()
            case '06':
                update_credit_limit()
            case '99':
                break
            case _:
                print("Invalid selection.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_all_customers(include_guest=False):
    """Return customer accounts ordered by account number with computed `available_credit`."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        where_sql = "" if include_guest else "WHERE account_number != 0"
        cursor.execute(f"""
            SELECT account_number, customer_name, credit_limit, unpaid_balance, last_payment_date
            FROM customers
            {where_sql}
            ORDER BY account_number ASC
        """)
        rows = []
        for r in cursor.fetchall():
            item = dict(r)
            item['available_credit'] = round(max(0.0, float(item['credit_limit'] or 0.0) - float(item['unpaid_balance'] or 0.0)), 2)
            rows.append(item)
        return rows
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def create_customer(customer_name, credit_limit):
    """Validate and create a new unique customer account starting at #1001."""
    clean_name = (customer_name or '').strip()
    if not clean_name:
        return {'ok': False, 'customer': None, 'message': 'Customer name cannot be empty.'}
    try:
        limit = float(credit_limit)
    except (TypeError, ValueError):
        return {'ok': False, 'customer': None, 'message': 'Credit limit must be numeric.'}
    if limit < 0:
        return {'ok': False, 'customer': None, 'message': 'Credit limit cannot be negative.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM customers WHERE LOWER(customer_name) = LOWER(?)", (clean_name,))
        if cursor.fetchone():
            return {'ok': False, 'customer': None, 'message': 'A customer with that name already exists.'}

        cursor.execute("SELECT MAX(account_number) FROM customers")
        max_acct = cursor.fetchone()[0]
        new_acct = (int(max_acct) + 1) if max_acct else 1001

        cursor.execute(
            "INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance) VALUES (?, ?, ?, 0.0)",
            (new_acct, clean_name, limit),
        )
        connection.commit()
        return {
            'ok': True,
            'customer': {
                'account_number': new_acct,
                'customer_name': clean_name,
                'credit_limit': limit,
                'unpaid_balance': 0.0,
                'available_credit': limit,
                'last_payment_date': None,
            },
            'message': f"{clean_name} added as Account #{new_acct}.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'customer': None, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def apply_customer_payment(account_number, payment_amount, recorded_by=None):
    """Record a payment and deduct from the customer's unpaid balance atomically."""
    try:
        acct = int(account_number)
        amount = float(payment_amount)
    except (TypeError, ValueError):
        return {'ok': False, 'new_balance': None, 'message': 'Invalid account number or payment amount.'}
    if amount <= 0:
        return {'ok': False, 'new_balance': None, 'message': 'Payment amount must be greater than zero.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT account_number, customer_name, unpaid_balance FROM customers WHERE account_number = ?", (acct,))
        cust = cursor.fetchone()
        if not cust:
            return {'ok': False, 'new_balance': None, 'message': f"Customer #{acct} not found."}

        payment_date = datetime.now().strftime('%Y-%m-%d')
        actor = recorded_by if recorded_by else auth.get_current_username()
        cursor.execute(
            "INSERT INTO payments (account_number, payment_amount, payment_date, recorded_by) VALUES (?, ?, ?, ?)",
            (acct, amount, payment_date, actor),
        )
        cursor.execute(
            "UPDATE customers SET unpaid_balance = unpaid_balance - ?, last_payment_date = ? WHERE account_number = ?",
            (amount, payment_date, acct),
        )
        connection.commit()
        new_balance = round(float(cust['unpaid_balance'] or 0.0) - amount, 2)
        return {
            'ok': True,
            'account_number': acct,
            'payment_amount': round(amount, 2),
            'payment_date': payment_date,
            'new_balance': new_balance,
            'message': f"${amount:,.2f} applied to {cust['customer_name']}.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'new_balance': None, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_customer_payments(account_number):
    """Return payment history rows for `account_number`, newest first."""
    try:
        acct = int(account_number)
    except (TypeError, ValueError):
        return []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT payment_id, account_number, payment_amount, payment_date,
                   COALESCE(recorded_by, 'system') AS recorded_by
            FROM payments
            WHERE account_number = ?
            ORDER BY payment_date DESC, payment_id DESC
        """, (acct,))
        return [dict(r) for r in cursor.fetchall()]
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def set_customer_credit_limit(account_number, new_limit):
    """Update a registered customer's approved credit limit."""
    try:
        acct = int(account_number)
        limit = float(new_limit)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number or credit limit.'}
    if limit < 0:
        return {'ok': False, 'message': 'Credit limit cannot be negative.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT customer_name FROM customers WHERE account_number = ?", (acct,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Customer #{acct} not found."}
        cursor.execute("UPDATE customers SET credit_limit = ? WHERE account_number = ?", (limit, acct))
        connection.commit()
        return {'ok': True, 'account_number': acct, 'credit_limit': limit, 'message': f"Credit limit updated for {row[0]}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_ar_kpis(period='all', as_of_date=None):
    """Return period-scoped collected payments, unpaid balances, and YoY comparison."""
    import analytics

    start_date, end_date, prior_start, prior_end = analytics.resolve_period_window(period, as_of_date=as_of_date)
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        pay_clauses = []
        pay_params = []
        if start_date:
            pay_clauses.append("payment_date >= ?")
            pay_params.append(start_date)
        if end_date:
            pay_clauses.append("payment_date <= ?")
            pay_params.append(end_date)
        pay_where = f"WHERE {' AND '.join(pay_clauses)}" if pay_clauses else ""

        cursor.execute(f"""
            SELECT COUNT(*) AS pay_count, COALESCE(SUM(payment_amount), 0.0) AS collected
            FROM payments
            {pay_where}
        """, tuple(pay_params))
        p_row = cursor.fetchone()
        collected = round(float(p_row['collected'] or 0.0), 2)
        pay_count = int(p_row['pay_count'] or 0)

        cursor.execute("""
            SELECT
                COUNT(*) AS customer_count,
                COALESCE(SUM(unpaid_balance), 0.0) AS total_unpaid,
                COALESCE(SUM(credit_limit), 0.0) AS total_limit,
                COALESCE(SUM(CASE WHEN credit_limit > 0 AND (unpaid_balance / credit_limit) >= 0.8 THEN 1 ELSE 0 END), 0) AS high_risk_count
            FROM customers
            WHERE account_number != 0
        """)
        c_row = cursor.fetchone()
        total_unpaid = round(float(c_row['total_unpaid'] or 0.0), 2)
        total_limit = round(float(c_row['total_limit'] or 0.0), 2)

        result = {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'collected_payments': collected,
            'payment_count': pay_count,
            'total_unpaid_balance': total_unpaid,
            'total_credit_limit': total_limit,
            'credit_utilization_pct': analytics._safe_pct(total_unpaid, total_limit),
            'customer_count': int(c_row['customer_count'] or 0),
            'high_risk_count': int(c_row['high_risk_count'] or 0),
        }
        if prior_start and prior_end:
            cursor.execute(
                "SELECT COALESCE(SUM(payment_amount), 0.0) AS prior_collected, COUNT(*) AS prior_cnt FROM payments WHERE payment_date >= ? AND payment_date <= ?",
                (prior_start, prior_end),
            )
            pr = cursor.fetchone()
            prior_col = round(float(pr['prior_collected'] or 0.0), 2)
            result['yoy_comparison'] = {
                'prior_start_date': prior_start,
                'prior_end_date': prior_end,
                'prior_collected_payments': prior_col,
                'prior_payment_count': int(pr['prior_cnt'] or 0),
                'collected_delta_pct': analytics._pct_change(collected, prior_col),
            }
        return result
    except sqlite3.Error:
        return {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'collected_payments': 0.0, 'payment_count': 0,
            'total_unpaid_balance': 0.0, 'total_credit_limit': 0.0,
            'credit_utilization_pct': 0.0, 'customer_count': 0, 'high_risk_count': 0,
        }
    finally:
        if connection:
            connection.close()


