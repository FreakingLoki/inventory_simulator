"""
Customer Account & Financial Ledger Management Module.

Provides client lookup utilities, credit-limit authorization checks for
order submission, new account onboarding, payment recording, and the
interactive Customer Management CLI menu.
"""

import sqlite3
from datetime import datetime

# Path to the primary normalized SQLite database file
DB_FILE = 'wms_normalized.db'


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
        connection = sqlite3.connect(DB_FILE)
        # Use sqlite3.Row so the fetched record can be converted directly to a dict
        connection.row_factory = sqlite3.Row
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
        connection = sqlite3.connect(DB_FILE)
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
        connection = sqlite3.connect(DB_FILE)
        cursor = connection.cursor()

        # 1. Log the permanent payment transaction record for audit history
        cursor.execute("""
            INSERT INTO payments (account_number, payment_amount, payment_date) 
            VALUES (?, ?, ?)
        """, (account_number, payment_amount, payment_date))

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


def customer_management_menu():
    """
    Display and handle the interactive Customer Management submenu.

    Loops until the user selects '04' to return to the Main Menu, providing
    access to account lookup, customer onboarding, and payment recording.
    """
    while True:
        print(f"\n--- Customer Management ---")
        print("01: Look Up Customer Account")
        print("02: Add New Customer")
        print("03: Record a Payment")
        print("04: Return to Main Menu")

        choice = input("\nEnter Selection: ")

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
                add_customer()
            case '03':
                record_payment()
            case '04':
                break
            case _:
                print("Invalid selection.")
