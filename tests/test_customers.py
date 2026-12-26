"""
Unit Tests for Customer Account & Ledger Operations (`customers.py`).

Validates customer onboarding, account lookup, credit-limit evaluation, and
transactional payment recording against the isolated in-memory `mock_db`.
"""

from unittest.mock import patch
import customers


def test_add_customer(mock_db):
    """Verify `add_customer()` creates a new account starting at #1001 with $0 balance."""
    # Patch intercepts the two input() calls (name, credit_limit) in order
    with patch('builtins.input', side_effect=['Delta Lumber', '750']):
        customers.add_customer()

    # Confirm the customer record was persisted with expected defaults
    customer = customers.find_customer(1001)
    assert customer is not None
    assert customer['customer_name'] == 'Delta Lumber'
    assert customer['credit_limit'] == 750.0
    assert customer['unpaid_balance'] == 0.0


def test_find_customer(mock_db):
    """Verify `find_customer()` retrieves an existing customer profile by account number."""
    # Setup: manually insert a sample customer record into the in-memory DB
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date) 
        VALUES (1006, 'Fred''s Lumber', 6000, 1565.48, '2026-03-12')
    """)
    mock_db.commit()

    customer = customers.find_customer(1006)
    assert customer is not None
    assert customer['customer_name'] == "Fred's Lumber"
    assert customer['unpaid_balance'] == 1565.48


def test_check_credit_status():
    """Verify `check_credit_status()` approves orders under limit and denies overages."""
    # Pure business-logic test using a mock customer dict (no DB needed)
    mock_customer = {'credit_limit': 5000.0, 'unpaid_balance': 1673.06}

    # Order under remaining credit limit ($5,000 - $1,673.06 = $3,326.94 available)
    approved, msg = customers.check_credit_status(mock_customer, 1000.0)
    assert approved is True
    assert msg == "Credit approved."

    # Order exceeding remaining credit limit
    denied, msg = customers.check_credit_status(mock_customer, 4000.0)
    assert denied is False
    assert "Credit Denied" in msg


def test_record_payment(mock_db):
    """Verify `record_payment()` reduces unpaid balance and logs an audit row in `payments`."""
    cursor = mock_db.cursor()
    # Setup: insert a customer with an active unpaid balance
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance) 
        VALUES (1010, 'Juniper Lumber', 25000, 6190.8)
    """)
    mock_db.commit()

    # Mock inputs: Account Number (1010), followed by Payment Amount ($190.80)
    with patch('builtins.input', side_effect=['1010', '190.80']):
        customers.record_payment()

    # Verify customer unpaid balance decreased to exactly $6,000.00
    updated_cust = customers.find_customer(1010)
    assert updated_cust['unpaid_balance'] == 6000.0

    # Verify the immutable payments ledger logged the transaction
    cursor.execute("SELECT payment_amount FROM payments WHERE account_number = 1010")
    payment = cursor.fetchone()
    assert payment is not None
    assert payment[0] == 190.80


def test_add_customer_validation_and_case_insensitive_duplicate(mock_db, capsys):
    """Verify `add_customer()` rejects blank names, negative limits, and case-insensitive duplicates."""
    # Blank customer name
    with patch('builtins.input', side_effect=['   ']):
        customers.add_customer()
    assert "cannot be empty" in capsys.readouterr().out

    # Negative credit limit
    with patch('builtins.input', side_effect=['Bad Credit Co', '-500']):
        customers.add_customer()
    assert "cannot be negative" in capsys.readouterr().out

    # Valid insert followed by case-insensitive duplicate
    with patch('builtins.input', side_effect=['Delta Lumber', '1000', 'delta lumber', '2000']):
        customers.add_customer()
        customers.add_customer()
    assert "already exists" in capsys.readouterr().out

    cursor = mock_db.cursor()
    cursor.execute("SELECT COUNT(*) FROM customers")
    assert cursor.fetchone()[0] == 1


def test_add_customer_non_numeric_limit_and_payment_guards(mock_db, capsys):
    """Verify invalid numeric inputs and missing-customer guards in `customers.py`."""
    # Non-numeric credit limit
    with patch('builtins.input', side_effect=['Acme Builders', 'not-a-num']):
        customers.add_customer()
    assert "whole number" in capsys.readouterr().out

    # Payment for missing account
    with patch('builtins.input', side_effect=['9999']):
        customers.record_payment()
    assert "Customer not found" in capsys.readouterr().out

    # Seed account 1010 and test 0 payment + non-numeric payment
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1010, 'Juniper Lumber', 25000, 1000.0)
    """)
    mock_db.commit()

    with patch('builtins.input', side_effect=['1010', '0', '1010', 'abc']):
        customers.record_payment()
        customers.record_payment()
    out = capsys.readouterr().out
    assert "greater than zero" in out
    assert "valid dollar amount" in out


def test_list_customers_excludes_guest_and_handles_empty(mock_db, capsys):
    """Verify `list_customers()` handles empty directory and excludes Guest account #0."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance) VALUES (0, 'GUEST', 0.0, 0.0)")
    mock_db.commit()

    customers.list_customers()
    assert "No registered customers found" in capsys.readouterr().out

    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date)
        VALUES (1001, 'Delta Lumber', 5000.0, 1200.0, '2030-01-15')
    """)
    mock_db.commit()

    customers.list_customers()
    out = capsys.readouterr().out
    assert "CUSTOMER DIRECTORY" in out
    assert "Delta Lumber" in out
    assert "3,800.00" in out
    assert "GUEST" not in out


def test_view_payment_history_and_update_credit_limit(mock_db, capsys):
    """Verify `view_payment_history()` and `update_credit_limit()` behavior and validation."""
    # Missing customer checks
    with patch('builtins.input', side_effect=['9999', '9999']):
        customers.view_payment_history()
        customers.update_credit_limit()
    assert "Customer not found" in capsys.readouterr().out

    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1001, 'Delta Lumber', 5000.0, 1000.0)
    """)
    mock_db.commit()

    # Empty payment history
    with patch('builtins.input', side_effect=['1001']):
        customers.view_payment_history()
    assert "No payment history found" in capsys.readouterr().out

    # Log payment then view history
    with patch('builtins.input', side_effect=['1001', '250.00', '1001']):
        customers.record_payment()
        customers.view_payment_history()
    hist_out = capsys.readouterr().out
    assert "PAYMENT HISTORY: Delta Lumber" in hist_out
    assert "250.00" in hist_out

    # Update credit limit: negative, non-numeric, then valid
    with patch('builtins.input', side_effect=['1001', '-100', '1001', 'bad', '1001', '12000']):
        customers.update_credit_limit()
        customers.update_credit_limit()
        customers.update_credit_limit()
    lim_out = capsys.readouterr().out
    assert "cannot be negative" in lim_out
    assert "whole number" in lim_out
    assert "updated to $12,000" in lim_out
    assert customers.find_customer(1001)['credit_limit'] == 12000.0


def test_customer_management_menu_routes_all_options(mock_db, capsys):
    """Verify `customer_management_menu()` handles options 01-06, invalid choice, and 99 exit."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1001, 'Delta Lumber', 5000.0, 250.0)
    """)
    mock_db.commit()

    inputs = ['01', '1001', '01', '9999', '02', '03', '04', '05', '06', 'bad', '99']
    with patch('builtins.input', side_effect=inputs), \
         patch('customers.list_customers') as mock_list, \
         patch('customers.add_customer') as mock_add, \
         patch('customers.record_payment') as mock_pay, \
         patch('customers.view_payment_history') as mock_hist, \
         patch('customers.update_credit_limit') as mock_limit:
        customers.customer_management_menu()

    mock_list.assert_called_once()
    mock_add.assert_called_once()
    mock_pay.assert_called_once()
    mock_hist.assert_called_once()
    mock_limit.assert_called_once()
    out = capsys.readouterr().out
    assert "Customer: Delta Lumber" in out
    assert "Customer not found" in out
    assert "Invalid selection" in out


def test_customer_management_menu_blocks_finance_for_sales_role(mock_db, capsys):
    """Verify a SALES-role operator is denied access to finance options 04, 05, and 06."""
    import auth

    auth.set_current_user({'user_id': 5, 'username': 'sales_rep', 'full_name': 'Sam Sales', 'role': 'SALES'})
    try:
        with patch('builtins.input', side_effect=['04', '05', '06', '99']), \
             patch('customers.record_payment') as mock_pay, \
             patch('customers.view_payment_history') as mock_hist, \
             patch('customers.update_credit_limit') as mock_limit:
            customers.customer_management_menu()

        mock_pay.assert_not_called()
        mock_hist.assert_not_called()
        mock_limit.assert_not_called()
        out = capsys.readouterr().out
        assert out.count("Access denied: FINANCE or ADMIN role required.") == 3
    finally:
        auth.clear_current_user()


def test_customers_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and cleanup across `customers.py`."""
    import database

    fake_cust = {
        'account_number': 1001, 'customer_name': 'Delta Lumber',
        'credit_limit': 5000.0, 'unpaid_balance': 500.0,
    }

    def _run_with_failing(fn, inputs=()):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        with patch('builtins.input', side_effect=list(inputs)):
            res = fn()
        assert conn.closed is True
        return res, conn

    res, _ = _run_with_failing(lambda: customers.find_customer(1001))
    assert res is None

    _run_with_failing(customers.add_customer, ['Delta Lumber', '5000'])
    _run_with_failing(customers.list_customers)

    with patch('customers.find_customer', return_value=fake_cust):
        _, c_pay = _run_with_failing(customers.record_payment, ['1001', '100'])
        assert c_pay.rollback_calls == 1
        _run_with_failing(customers.view_payment_history, ['1001'])
        _, c_lim = _run_with_failing(customers.update_credit_limit, ['1001', '8000'])
        assert c_lim.rollback_calls == 1

    out = capsys.readouterr().out
    assert "Transaction rolled back" in out
    assert "Database Error" in out




