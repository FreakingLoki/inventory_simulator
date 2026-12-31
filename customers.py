"""
Customer Account & Financial Ledger Management Module.

Provides client lookup utilities, credit-limit authorization checks for
order submission, new account onboarding, payment recording, and the
interactive Customer Management CLI menu.
"""

import re
import secrets
import sqlite3
from datetime import datetime
import auditing
import auth
import database

VALID_BILLING_TERMS = ('Net 30', 'Net 15', 'Net 60', 'Due on Receipt', 'COD')
VALID_ADDRESS_TYPES = ('BILLING', 'DELIVERY')
VALID_PAYMENT_METHOD_TYPES = ('CREDIT_CARD', 'ACH')


def _format_address_line(row):
    """Format a customer address row into a concise single-line delivery/billing string."""
    street = row['street_line1'] or ''
    if row['street_line2']:
        street = f"{street}, {row['street_line2']}"
    return f"{row['label']}: {street}, {row['city']}, {row['state']} {row['postal_code']}"


def _format_payment_method_label(row):
    """Format a tokenized payment method safely for UI and payment ledger summaries."""
    base = f"{row['provider_brand']} •••• {row['masked_last4']}"
    if row['method_type'] == 'CREDIT_CARD' and row['exp_month'] and row['exp_year']:
        return f"{base} (Exp {int(row['exp_month']):02d}/{row['exp_year']})"
    return base


def _clean_optional_text(value):
    """Return stripped text or None when blank."""
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned if cleaned else None


def _validate_optional_email(email_text):
    """Validate basic email format when a non-empty value is supplied."""
    cleaned = _clean_optional_text(email_text)
    if cleaned is None:
        return True, None
    if '@' not in cleaned:
        return False, None
    local, domain = cleaned.split('@', 1)
    if not local or '.' not in domain or domain.startswith('.') or domain.endswith('.'):
        return False, None
    return True, cleaned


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
        print("07: Customer Service & CRM Profile")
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
            case '07':
                customer_crm_cli()
            case '99':
                break
            case _:
                print("Invalid selection.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_all_customers(include_guest=False):
    """Return customer accounts ordered by account number with CRM summary counts."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        where_sql = "" if include_guest else "WHERE c.account_number != 0"
        cursor.execute(f"""
            SELECT c.account_number, c.customer_name, c.credit_limit, c.unpaid_balance,
                   c.last_payment_date, c.primary_contact_name, c.phone, c.fax, c.email,
                   COALESCE(c.billing_terms, 'Net 30') AS billing_terms, c.crm_notes,
                   (SELECT COUNT(*) FROM customer_addresses ca WHERE ca.account_number = c.account_number) AS address_count,
                   (SELECT COUNT(*) FROM customer_payment_methods pm WHERE pm.account_number = c.account_number) AS payment_method_count
            FROM customers c
            {where_sql}
            ORDER BY c.account_number ASC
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


def create_customer(
    customer_name,
    credit_limit,
    primary_contact_name=None,
    phone=None,
    fax=None,
    email=None,
    billing_terms='Net 30',
    crm_notes=None,
    performed_by=None,
):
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

    terms_clean = (billing_terms or 'Net 30').strip()
    if terms_clean not in VALID_BILLING_TERMS:
        return {
            'ok': False, 'customer': None,
            'message': f"Invalid billing terms '{terms_clean}'. Choose from: {', '.join(VALID_BILLING_TERMS)}.",
        }
    email_ok, email_clean = _validate_optional_email(email)
    if not email_ok:
        return {'ok': False, 'customer': None, 'message': 'Invalid email address format.'}

    contact_clean = _clean_optional_text(primary_contact_name)
    phone_clean = _clean_optional_text(phone)
    fax_clean = _clean_optional_text(fax)
    notes_clean = _clean_optional_text(crm_notes)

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

        cursor.execute("""
            INSERT INTO customers (
                account_number, customer_name, credit_limit, unpaid_balance,
                primary_contact_name, phone, fax, email, billing_terms, crm_notes
            )
            VALUES (?, ?, ?, 0.0, ?, ?, ?, ?, ?, ?)
        """, (new_acct, clean_name, limit, contact_clean, phone_clean, fax_clean, email_clean, terms_clean, notes_clean))
        auditing.log_audit_event(
            cursor, 'CUSTOMER', new_acct, 'CUSTOMER_CREATE',
            changes={
                'customer_name': {'old': None, 'new': clean_name},
                'credit_limit': {'old': None, 'new': limit},
                'billing_terms': {'old': None, 'new': terms_clean},
            },
            actor=performed_by,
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
                'primary_contact_name': contact_clean,
                'phone': phone_clean,
                'fax': fax_clean,
                'email': email_clean,
                'billing_terms': terms_clean,
                'crm_notes': notes_clean,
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


def apply_customer_payment(
    account_number,
    payment_amount,
    recorded_by=None,
    payment_method_id=None,
    payment_method_summary=None,
):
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

        summary = None
        if payment_method_id is not None:
            cursor.execute(
                "SELECT provider_brand, masked_last4 FROM customer_payment_methods WHERE method_id = ? AND account_number = ?",
                (int(payment_method_id), acct),
            )
            pm = cursor.fetchone()
            if not pm:
                return {'ok': False, 'new_balance': None, 'message': f"Payment method #{payment_method_id} not found for Account #{acct}."}
            summary = f"{pm['provider_brand']} •••• {pm['masked_last4']}"
        else:
            summary = _clean_optional_text(payment_method_summary)

        payment_date = datetime.now().strftime('%Y-%m-%d')
        actor = recorded_by if recorded_by else auth.get_current_username()
        cursor.execute("""
            INSERT INTO payments (account_number, payment_amount, payment_date, recorded_by, payment_method_summary)
            VALUES (?, ?, ?, ?, ?)
        """, (acct, amount, payment_date, actor, summary))
        cursor.execute(
            "UPDATE customers SET unpaid_balance = unpaid_balance - ?, last_payment_date = ? WHERE account_number = ?",
            (amount, payment_date, acct),
        )
        new_balance = round(float(cust['unpaid_balance'] or 0.0) - amount, 2)
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'PAYMENT_RECORDED',
            changes={
                'unpaid_balance': {'old': round(float(cust['unpaid_balance'] or 0.0), 2), 'new': new_balance},
                'payment_amount': {'old': None, 'new': round(amount, 2)},
                'payment_method': {'old': None, 'new': summary},
            },
            actor=actor,
        )
        connection.commit()
        return {
            'ok': True,
            'account_number': acct,
            'payment_amount': round(amount, 2),
            'payment_date': payment_date,
            'payment_method_summary': summary,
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
                   COALESCE(recorded_by, 'system') AS recorded_by,
                   payment_method_summary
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


def set_customer_credit_limit(account_number, new_limit, performed_by=None, reason=None):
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
        cursor.execute("SELECT customer_name, credit_limit FROM customers WHERE account_number = ?", (acct,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Customer #{acct} not found."}
        old_limit = round(float(row[1] or 0.0), 2)
        cursor.execute("UPDATE customers SET credit_limit = ? WHERE account_number = ?", (limit, acct))
        if old_limit != round(limit, 2):
            auditing.log_audit_event(
                cursor, 'CUSTOMER', acct, 'CREDIT_LIMIT_UPDATE',
                changes={'credit_limit': {'old': old_limit, 'new': round(limit, 2)}},
                reason=reason,
                actor=performed_by,
            )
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


# =============================================================================
# CUSTOMER SERVICE & CRM PROFILE LAYER (ADDRESSES & TOKENIZED PAYMENT VAULT)
# =============================================================================

def update_customer_crm_profile(
    account_number,
    customer_name=None,
    primary_contact_name=None,
    phone=None,
    fax=None,
    email=None,
    billing_terms=None,
    crm_notes=None,
    performed_by=None,
):
    """Update a customer's CRM contact details, billing terms, or internal notes."""
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return {'ok': False, 'customer': None, 'message': 'Invalid account number.'}
    if acct == 0:
        return {'ok': False, 'customer': None, 'message': 'Guest account #0 cannot be edited.'}

    updates = []
    params = []

    if customer_name is not None:
        clean_name = str(customer_name).strip()
        if not clean_name:
            return {'ok': False, 'customer': None, 'message': 'Customer name cannot be empty.'}
        updates.append('customer_name = ?')
        params.append(clean_name)

    if primary_contact_name is not None:
        updates.append('primary_contact_name = ?')
        params.append(_clean_optional_text(primary_contact_name))
    if phone is not None:
        updates.append('phone = ?')
        params.append(_clean_optional_text(phone))
    if fax is not None:
        updates.append('fax = ?')
        params.append(_clean_optional_text(fax))
    if email is not None:
        email_ok, email_clean = _validate_optional_email(email)
        if not email_ok:
            return {'ok': False, 'customer': None, 'message': 'Invalid email address format.'}
        updates.append('email = ?')
        params.append(email_clean)
    if billing_terms is not None:
        terms_clean = str(billing_terms).strip()
        if terms_clean not in VALID_BILLING_TERMS:
            return {
                'ok': False, 'customer': None,
                'message': f"Invalid billing terms '{terms_clean}'. Choose from: {', '.join(VALID_BILLING_TERMS)}.",
            }
        updates.append('billing_terms = ?')
        params.append(terms_clean)
    if crm_notes is not None:
        updates.append('crm_notes = ?')
        params.append(_clean_optional_text(crm_notes))

    if not updates:
        return {'ok': False, 'customer': None, 'message': 'No profile fields provided to update.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM customers WHERE account_number = ?", (acct,))
        before_row = cursor.fetchone()
        if not before_row:
            return {'ok': False, 'customer': None, 'message': f"Customer #{acct} not found."}

        if customer_name is not None:
            cursor.execute(
                "SELECT 1 FROM customers WHERE LOWER(customer_name) = LOWER(?) AND account_number != ?",
                (str(customer_name).strip(), acct),
            )
            if cursor.fetchone():
                return {'ok': False, 'customer': None, 'message': 'Another customer already uses that name.'}

        params.append(acct)
        cursor.execute(f"UPDATE customers SET {', '.join(updates)} WHERE account_number = ?", tuple(params))
        cursor.execute("SELECT * FROM customers WHERE account_number = ?", (acct,))
        updated = dict(cursor.fetchone())
        before_dict = dict(before_row)
        diff = {}
        for col in ('customer_name', 'primary_contact_name', 'phone', 'fax', 'email', 'billing_terms', 'crm_notes'):
            if before_dict.get(col) != updated.get(col):
                diff[col] = {'old': before_dict.get(col), 'new': updated.get(col)}
        if diff:
            auditing.log_audit_event(
                cursor, 'CUSTOMER', acct, 'CUSTOMER_CRM_UPDATE',
                changes=diff, actor=performed_by,
            )
        connection.commit()
        updated['available_credit'] = round(
            max(0.0, float(updated['credit_limit'] or 0.0) - float(updated['unpaid_balance'] or 0.0)), 2
        )
        return {'ok': True, 'customer': updated, 'message': f"CRM profile updated for {updated['customer_name']}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'customer': None, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_customer_addresses(account_number, address_type=None):
    """List billing and/or delivery addresses for `account_number`, defaults first."""
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        if address_type:
            atype = str(address_type).strip().upper()
            cursor.execute("""
                SELECT * FROM customer_addresses
                WHERE account_number = ? AND address_type = ?
                ORDER BY is_default DESC, address_id ASC
            """, (acct, atype))
        else:
            cursor.execute("""
                SELECT * FROM customer_addresses
                WHERE account_number = ?
                ORDER BY address_type ASC, is_default DESC, address_id ASC
            """, (acct,))
        rows = []
        for r in cursor.fetchall():
            item = dict(r)
            item['formatted'] = _format_address_line(item)
            rows.append(item)
        return rows
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def add_customer_address(
    account_number,
    address_type,
    label,
    street_line1,
    city,
    state,
    postal_code,
    recipient_name=None,
    street_line2=None,
    delivery_instructions=None,
    is_default=False,
    performed_by=None,
):
    """Create a billing or delivery address and enforce a single default per type."""
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number.'}
    if acct == 0:
        return {'ok': False, 'message': 'Cannot attach addresses to Guest account #0.'}

    atype = str(address_type or '').strip().upper()
    if atype not in VALID_ADDRESS_TYPES:
        return {'ok': False, 'message': f"Address type must be one of: {', '.join(VALID_ADDRESS_TYPES)}."}

    required = {
        'label': label, 'street_line1': street_line1,
        'city': city, 'state': state, 'postal_code': postal_code,
    }
    cleaned = {}
    for key, val in required.items():
        c = _clean_optional_text(val)
        if not c:
            return {'ok': False, 'message': f"Field '{key}' is required."}
        cleaned[key] = c

    recip_clean = _clean_optional_text(recipient_name)
    line2_clean = _clean_optional_text(street_line2)
    instr_clean = _clean_optional_text(delivery_instructions)

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM customers WHERE account_number = ?", (acct,))
        if not cursor.fetchone():
            return {'ok': False, 'message': f"Customer #{acct} not found."}

        cursor.execute(
            "SELECT COUNT(*) FROM customer_addresses WHERE account_number = ? AND address_type = ?",
            (acct, atype),
        )
        existing_count = int(cursor.fetchone()[0])
        default_flag = 1 if (is_default or existing_count == 0) else 0
        if default_flag == 1:
            cursor.execute(
                "UPDATE customer_addresses SET is_default = 0 WHERE account_number = ? AND address_type = ?",
                (acct, atype),
            )

        cursor.execute("""
            INSERT INTO customer_addresses (
                account_number, address_type, label, recipient_name, street_line1, street_line2,
                city, state, postal_code, delivery_instructions, is_default
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            acct, atype, cleaned['label'], recip_clean, cleaned['street_line1'], line2_clean,
            cleaned['city'], cleaned['state'], cleaned['postal_code'], instr_clean, default_flag,
        ))
        new_id = int(cursor.lastrowid)
        cursor.execute("SELECT * FROM customer_addresses WHERE address_id = ?", (new_id,))
        addr = dict(cursor.fetchone())
        addr['formatted'] = _format_address_line(addr)
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'CUSTOMER_ADDRESS_ADD',
            changes={'address_type': {'old': None, 'new': atype}, 'address': {'old': None, 'new': addr['formatted']}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'address_id': new_id, 'address': addr, 'message': f"Added {atype.lower()} address '{cleaned['label']}'."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def update_customer_address(
    account_number,
    address_id,
    address_type=None,
    label=None,
    recipient_name=None,
    street_line1=None,
    street_line2=None,
    city=None,
    state=None,
    postal_code=None,
    delivery_instructions=None,
    is_default=None,
    performed_by=None,
):
    """Update an existing customer address and keep per-type default flags consistent."""
    try:
        if isinstance(account_number, bool) or isinstance(address_id, bool):
            raise ValueError
        acct = int(account_number)
        addr_id = int(address_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number or address ID.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT * FROM customer_addresses WHERE address_id = ? AND account_number = ?",
            (addr_id, acct),
        )
        existing = cursor.fetchone()
        if not existing:
            return {'ok': False, 'message': f"Address #{addr_id} not found for Account #{acct}."}

        eff_type = str(address_type).strip().upper() if address_type is not None else existing['address_type']
        if eff_type not in VALID_ADDRESS_TYPES:
            return {'ok': False, 'message': f"Address type must be one of: {', '.join(VALID_ADDRESS_TYPES)}."}

        updates = ['address_type = ?']
        params = [eff_type]
        for col, val in (
            ('label', label), ('street_line1', street_line1),
            ('city', city), ('state', state), ('postal_code', postal_code),
        ):
            if val is not None:
                c = _clean_optional_text(val)
                if not c:
                    return {'ok': False, 'message': f"Field '{col}' cannot be empty."}
                updates.append(f"{col} = ?")
                params.append(c)

        for col, val in (
            ('recipient_name', recipient_name),
            ('street_line2', street_line2),
            ('delivery_instructions', delivery_instructions),
        ):
            if val is not None:
                updates.append(f"{col} = ?")
                params.append(_clean_optional_text(val))

        if is_default is not None:
            flag = 1 if is_default else 0
            if flag == 1:
                cursor.execute(
                    "UPDATE customer_addresses SET is_default = 0 WHERE account_number = ? AND address_type = ?",
                    (acct, eff_type),
                )
            updates.append('is_default = ?')
            params.append(flag)

        params.extend([addr_id, acct])
        cursor.execute(
            f"UPDATE customer_addresses SET {', '.join(updates)} WHERE address_id = ? AND account_number = ?",
            tuple(params),
        )
        cursor.execute("SELECT * FROM customer_addresses WHERE address_id = ?", (addr_id,))
        addr = dict(cursor.fetchone())
        addr['formatted'] = _format_address_line(addr)
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'CUSTOMER_ADDRESS_UPDATE',
            changes={
                'address_id': {'old': addr_id, 'new': addr_id},
                'label': {'old': existing['label'], 'new': addr['label']},
                'is_default': {'old': int(existing['is_default'] or 0), 'new': int(addr['is_default'] or 0)},
            },
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'address': addr, 'message': f"Updated address '{addr['label']}'."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_customer_address(account_number, address_id, performed_by=None):
    """Delete a customer address and promote a sibling address if it was the default."""
    try:
        if isinstance(account_number, bool) or isinstance(address_id, bool):
            raise ValueError
        acct = int(account_number)
        addr_id = int(address_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number or address ID.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT address_type, is_default FROM customer_addresses WHERE address_id = ? AND account_number = ?",
            (addr_id, acct),
        )
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Address #{addr_id} not found for Account #{acct}."}

        atype = row['address_type']
        was_default = int(row['is_default'] or 0) == 1
        cursor.execute(
            "DELETE FROM customer_addresses WHERE address_id = ? AND account_number = ?",
            (addr_id, acct),
        )
        if was_default:
            cursor.execute("""
                SELECT address_id FROM customer_addresses
                WHERE account_number = ? AND address_type = ?
                ORDER BY address_id ASC LIMIT 1
            """, (acct, atype))
            nxt = cursor.fetchone()
            if nxt:
                cursor.execute("UPDATE customer_addresses SET is_default = 1 WHERE address_id = ?", (nxt['address_id'],))
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'CUSTOMER_ADDRESS_DELETE',
            changes={'address_id': {'old': addr_id, 'new': None}, 'address_type': {'old': atype, 'new': None}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'message': f"Deleted address #{addr_id}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_customer_payment_methods(account_number):
    """Return tokenized payment methods on file for `account_number` (defaults first)."""
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT * FROM customer_payment_methods
            WHERE account_number = ?
            ORDER BY is_default DESC, method_id ASC
        """, (acct,))
        rows = []
        for r in cursor.fetchall():
            item = dict(r)
            item['display_label'] = _format_payment_method_label(item)
            rows.append(item)
        return rows
    except sqlite3.Error:
        return []
    finally:
        if connection:
            connection.close()


def add_customer_payment_method(
    account_number,
    method_type,
    provider_brand,
    masked_last4,
    processor_token=None,
    exp_month=None,
    exp_year=None,
    billing_name=None,
    is_default=False,
    performed_by=None,
):
    """
    Store a strictly tokenized payment method placeholder (PCI-DSS / NACHA safe).

    Rejects raw card PANs or bank account numbers in both `masked_last4` and
    `processor_token`. Generates an opaque `tok_cc_...` / `tok_ach_...` token
    when `processor_token` is omitted.
    """
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number.'}
    if acct == 0:
        return {'ok': False, 'message': 'Cannot store payment methods for Guest account #0.'}

    mtype = str(method_type or '').strip().upper()
    if mtype not in VALID_PAYMENT_METHOD_TYPES:
        return {'ok': False, 'message': f"Method type must be one of: {', '.join(VALID_PAYMENT_METHOD_TYPES)}."}

    brand_clean = _clean_optional_text(provider_brand)
    if not brand_clean:
        return {'ok': False, 'message': 'Provider brand (e.g., Visa, Chase ACH) is required.'}

    last4 = str(masked_last4 or '').strip()
    if not (len(last4) == 4 and last4.isdigit()):
        return {
            'ok': False,
            'message': 'Raw card or bank account numbers are prohibited. Provide strictly the 4-digit last4 mask.',
        }

    tok_clean = _clean_optional_text(processor_token)
    if tok_clean is None:
        prefix = 'cc' if mtype == 'CREDIT_CARD' else 'ach'
        tok_clean = f"tok_{prefix}_{secrets.token_hex(8)}"
    else:
        if re.search(r'\d{8,}', tok_clean):
            return {
                'ok': False,
                'message': 'Processor token rejected: looks like a raw card/account number (8+ consecutive digits).',
            }
        if len(tok_clean) < 6:
            return {'ok': False, 'message': 'Processor token must be at least 6 characters.'}

    norm_exp_m = None
    norm_exp_y = None
    if mtype == 'CREDIT_CARD':
        try:
            if isinstance(exp_month, bool) or isinstance(exp_year, bool):
                raise ValueError
            norm_exp_m = int(exp_month)
            norm_exp_y = int(exp_year)
        except (TypeError, ValueError):
            return {'ok': False, 'message': 'Credit card entries require numeric expiration month and year.'}
        if not (1 <= norm_exp_m <= 12) or not (2024 <= norm_exp_y <= 2100):
            return {'ok': False, 'message': 'Expiration month must be 1-12 and year must be 2024-2100.'}

    billing_clean = _clean_optional_text(billing_name)
    created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM customers WHERE account_number = ?", (acct,))
        if not cursor.fetchone():
            return {'ok': False, 'message': f"Customer #{acct} not found."}

        cursor.execute("SELECT COUNT(*) FROM customer_payment_methods WHERE account_number = ?", (acct,))
        existing_count = int(cursor.fetchone()[0])
        default_flag = 1 if (is_default or existing_count == 0) else 0
        if default_flag == 1:
            cursor.execute("UPDATE customer_payment_methods SET is_default = 0 WHERE account_number = ?", (acct,))

        cursor.execute("""
            INSERT INTO customer_payment_methods (
                account_number, method_type, provider_brand, masked_last4,
                processor_token, exp_month, exp_year, billing_name, is_default, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            acct, mtype, brand_clean, last4, tok_clean,
            norm_exp_m, norm_exp_y, billing_clean, default_flag, created_at,
        ))
        new_id = int(cursor.lastrowid)
        cursor.execute("SELECT * FROM customer_payment_methods WHERE method_id = ?", (new_id,))
        method = dict(cursor.fetchone())
        method['display_label'] = _format_payment_method_label(method)
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'PAYMENT_METHOD_ADD',
            changes={
                'method_type': {'old': None, 'new': mtype},
                'display_label': {'old': None, 'new': method['display_label']},
                'processor_token': {'old': None, 'new': tok_clean},
            },
            actor=performed_by,
        )
        connection.commit()
        return {
            'ok': True,
            'method_id': new_id,
            'payment_method': method,
            'message': f"Saved tokenized method {method['display_label']}.",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def set_default_customer_payment_method(account_number, method_id, performed_by=None):
    """Mark one tokenized payment method as the default for `account_number`."""
    try:
        if isinstance(account_number, bool) or isinstance(method_id, bool):
            raise ValueError
        acct = int(account_number)
        mid = int(method_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number or payment method ID.'}

    connection = None
    try:
        connection = database.get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT 1 FROM customer_payment_methods WHERE method_id = ? AND account_number = ?",
            (mid, acct),
        )
        if not cursor.fetchone():
            return {'ok': False, 'message': f"Payment method #{mid} not found for Account #{acct}."}

        cursor.execute("UPDATE customer_payment_methods SET is_default = 0 WHERE account_number = ?", (acct,))
        cursor.execute("UPDATE customer_payment_methods SET is_default = 1 WHERE method_id = ? AND account_number = ?", (mid, acct))
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'PAYMENT_METHOD_DEFAULT',
            changes={'default_method_id': {'old': None, 'new': mid}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'message': f"Payment method #{mid} set as default."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def delete_customer_payment_method(account_number, method_id, performed_by=None):
    """Revoke a tokenized payment method and promote the earliest remaining one if needed."""
    try:
        if isinstance(account_number, bool) or isinstance(method_id, bool):
            raise ValueError
        acct = int(account_number)
        mid = int(method_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid account number or payment method ID.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute(
            "SELECT is_default FROM customer_payment_methods WHERE method_id = ? AND account_number = ?",
            (mid, acct),
        )
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"Payment method #{mid} not found for Account #{acct}."}

        was_default = int(row['is_default'] or 0) == 1
        cursor.execute(
            "DELETE FROM customer_payment_methods WHERE method_id = ? AND account_number = ?",
            (mid, acct),
        )
        if was_default:
            cursor.execute("""
                SELECT method_id FROM customer_payment_methods
                WHERE account_number = ? ORDER BY method_id ASC LIMIT 1
            """, (acct,))
            nxt = cursor.fetchone()
            if nxt:
                cursor.execute("UPDATE customer_payment_methods SET is_default = 1 WHERE method_id = ?", (nxt['method_id'],))
        auditing.log_audit_event(
            cursor, 'CUSTOMER', acct, 'PAYMENT_METHOD_REVOKE',
            changes={'method_id': {'old': mid, 'new': None}},
            actor=performed_by,
        )
        connection.commit()
        return {'ok': True, 'message': f"Removed tokenized payment method #{mid}."}
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()


def get_customer_crm_profile(account_number):
    """Return a 360-degree CRM payload combining profile, addresses, tokens, orders, and payments."""
    try:
        if isinstance(account_number, bool):
            raise ValueError
        acct = int(account_number)
    except (TypeError, ValueError):
        return None

    cust = find_customer(acct)
    if not cust:
        return None

    cust['available_credit'] = round(
        max(0.0, float(cust['credit_limit'] or 0.0) - float(cust['unpaid_balance'] or 0.0)), 2
    )
    cust['billing_terms'] = cust.get('billing_terms') or 'Net 30'
    addresses = get_customer_addresses(acct)
    payment_methods = get_customer_payment_methods(acct)
    recent_payments = get_customer_payments(acct)[:10]

    recent_orders = []
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("""
            SELECT o.invoice_number, o.order_date, o.order_status, o.shipped_date,
                   o.ship_to_address,
                   ROUND(COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0), 2) AS order_total
            FROM orders o
            LEFT JOIN order_items oi ON o.invoice_number = oi.invoice_number
            WHERE o.account_number = ?
            GROUP BY o.invoice_number
            ORDER BY o.invoice_number DESC
            LIMIT 10
        """, (acct,))
        recent_orders = [dict(r) for r in cursor.fetchall()]
    except sqlite3.Error:
        recent_orders = []
    finally:
        if connection:
            connection.close()

    cust['addresses'] = addresses
    cust['payment_methods'] = payment_methods
    cust['recent_payments'] = recent_payments
    cust['recent_orders'] = recent_orders
    return cust


def customer_crm_cli():
    """Interactively view and optionally update a customer's CRM profile from the CLI."""
    print("\n--- Customer Service & CRM Profile ---")
    acct = input("Enter Customer Account Number: ").strip()
    profile = get_customer_crm_profile(acct)
    if not profile:
        print(f"[!] Customer #{acct} not found.")
        return

    print(f"\nAccount #{profile['account_number']}: {profile['customer_name']} ({profile['billing_terms']})")
    print(f"  Contact : {profile.get('primary_contact_name') or 'N/A'}")
    print(f"  Phone   : {profile.get('phone') or 'N/A'} | Fax: {profile.get('fax') or 'N/A'}")
    print(f"  Email   : {profile.get('email') or 'N/A'}")
    print(f"  Notes   : {profile.get('crm_notes') or 'None'}")

    print("\nAddresses:")
    if profile['addresses']:
        for a in profile['addresses']:
            dflag = " [DEFAULT]" if a['is_default'] else ""
            print(f"  [{a['address_type']}]{dflag} {a['formatted']}")
    else:
        print("  None on file.")

    print("\nTokenized Payment Methods:")
    if profile['payment_methods']:
        for pm in profile['payment_methods']:
            dflag = " [DEFAULT]" if pm['is_default'] else ""
            print(f"  [{pm['method_type']}]{dflag} {pm['display_label']} ({pm['processor_token']})")
    else:
        print("  None on file.")

    if input("\nUpdate contact details? (y/n): ").strip().lower() == 'y':
        contact = input("Primary Contact Name [blank to skip]: ")
        phone = input("Phone [blank to skip]: ")
        email = input("Email [blank to skip]: ")
        res = update_customer_crm_profile(
            profile['account_number'],
            primary_contact_name=contact if contact.strip() else None,
            phone=phone if phone.strip() else None,
            email=email if email.strip() else None,
        )
        print(res['message'])


