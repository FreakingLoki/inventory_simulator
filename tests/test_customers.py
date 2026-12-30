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


def test_crm_profile_addresses_and_tokenized_payment_vault(mock_db, capsys):
    """Verify CRM contact CRUD, address defaults, PCI/NACHA tokenization guards, and 360° profile."""
    import orders
    import quotes

    # Seed two customers via create_customer with CRM fields + validation guards
    assert customers.create_customer('Bad Terms', 5000, billing_terms='Net 999')['ok'] is False
    assert customers.create_customer('Bad Email', 5000, email='not-an-email')['ok'] is False
    assert customers.create_customer('Bad Email2', 5000, email='user@.com')['ok'] is False

    c1 = customers.create_customer(
        'Keystone CRM', 25000,
        primary_contact_name='Jordan King',
        phone='614-555-0100',
        fax='614-555-0101',
        email='ap@keystone.example.com',
        billing_terms='Net 15',
        crm_notes='Prefers morning drops',
    )
    assert c1['ok'] is True
    acct = c1['customer']['account_number']
    c2 = customers.create_customer('Other Builder', 15000)
    assert c2['ok'] is True

    # Profile update guards + valid update
    assert customers.update_customer_crm_profile('bad', phone='123')['ok'] is False
    assert customers.update_customer_crm_profile(0, phone='123')['ok'] is False
    assert customers.update_customer_crm_profile(acct)['ok'] is False
    assert customers.update_customer_crm_profile(acct, customer_name='   ')['ok'] is False
    assert customers.update_customer_crm_profile(acct, email='broken')['ok'] is False
    assert customers.update_customer_crm_profile(acct, billing_terms='Bogus')['ok'] is False
    assert customers.update_customer_crm_profile(9999, phone='123')['ok'] is False
    assert customers.update_customer_crm_profile(acct, customer_name='other builder')['ok'] is False

    upd = customers.update_customer_crm_profile(
        acct, customer_name='Keystone CRM LLC', primary_contact_name='Jordan K.',
        phone='614-555-0199', fax='', email='billing@keystone.example.com',
        billing_terms='Net 60', crm_notes='Forklift on site',
    )
    assert upd['ok'] is True
    assert upd['customer']['billing_terms'] == 'Net 60'
    assert upd['customer']['fax'] is None

    # Address CRUD, guards, auto-default & promotion on delete
    assert customers.get_customer_addresses('bad') == []
    assert customers.add_customer_address(0, 'DELIVERY', 'X', '1 St', 'Col', 'OH', '43215')['ok'] is False
    assert customers.add_customer_address('bad', 'DELIVERY', 'X', '1 St', 'Col', 'OH', '43215')['ok'] is False
    assert customers.add_customer_address(acct, 'SHIP', 'X', '1 St', 'Col', 'OH', '43215')['ok'] is False
    assert customers.add_customer_address(acct, 'DELIVERY', '', '1 St', 'Col', 'OH', '43215')['ok'] is False
    assert customers.add_customer_address(9999, 'DELIVERY', 'X', '1 St', 'Col', 'OH', '43215')['ok'] is False

    a1 = customers.add_customer_address(
        acct, 'DELIVERY', 'Main Yard', '100 Yard Rd', 'Columbus', 'OH', '43215',
        recipient_name='Site Super', street_line2='Gate B', delivery_instructions='Call 30m ahead',
    )
    assert a1['ok'] is True and a1['address']['is_default'] == 1
    a2 = customers.add_customer_address(
        acct, 'DELIVERY', 'Job Site 2', '200 Ridge Ave', 'Columbus', 'OH', '43215',
        is_default=True,
    )
    assert a2['ok'] is True and a2['address']['is_default'] == 1
    d_addrs = customers.get_customer_addresses(acct, address_type='DELIVERY')
    assert d_addrs[0]['address_id'] == a2['address_id']

    # Address update guards + valid edit
    assert customers.update_customer_address('bad', a1['address_id'], label='X')['ok'] is False
    assert customers.update_customer_address(acct, 9999, label='X')['ok'] is False
    assert customers.update_customer_address(acct, a1['address_id'], address_type='BAD')['ok'] is False
    assert customers.update_customer_address(acct, a1['address_id'], label='   ')['ok'] is False
    assert customers.update_customer_address(
        acct, a1['address_id'], label='Main Yard West', street_line2='', recipient_name='Ops Desk', is_default=True
    )['ok'] is True

    # Delete default address -> promotes remaining sibling
    assert customers.delete_customer_address('bad', 1)['ok'] is False
    assert customers.delete_customer_address(acct, 9999)['ok'] is False
    assert customers.delete_customer_address(acct, a1['address_id'])['ok'] is True
    assert customers.get_customer_addresses(acct, 'DELIVERY')[0]['is_default'] == 1

    # Tokenized payment vault & PCI/NACHA anti-PAN guards
    assert customers.get_customer_payment_methods('bad') == []
    assert customers.add_customer_payment_method('bad', 'CREDIT_CARD', 'Visa', '4242', exp_month=12, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(0, 'CREDIT_CARD', 'Visa', '4242', exp_month=12, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CRYPTO', 'BTC', '4242')['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', '', '4242')['ok'] is False
    # Raw 16-digit PAN rejected in masked_last4 and in processor_token
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', 'Visa', '4111222233334444', exp_month=12, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', 'Visa', '4444', processor_token='4111222233334444', exp_month=12, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', 'Visa', '4444', processor_token='short', exp_month=12, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', 'Visa', '4444', exp_month=13, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(acct, 'CREDIT_CARD', 'Visa', '4444', exp_month=True, exp_year=2028)['ok'] is False
    assert customers.add_customer_payment_method(9999, 'ACH', 'Chase ACH', '8819')['ok'] is False

    pm1 = customers.add_customer_payment_method(
        acct, 'CREDIT_CARD', 'Visa', '4242', exp_month=8, exp_year=2028, billing_name='Keystone CRM LLC',
    )
    assert pm1['ok'] is True
    assert pm1['payment_method']['processor_token'].startswith('tok_cc_')
    assert pm1['payment_method']['is_default'] == 1

    pm2 = customers.add_customer_payment_method(
        acct, 'ACH', 'Huntington ACH', '8819', processor_token='tok_ach_custom_8819', is_default=True,
    )
    assert pm2['ok'] is True and pm2['payment_method']['is_default'] == 1
    assert customers.set_default_customer_payment_method('bad', 1)['ok'] is False
    assert customers.set_default_customer_payment_method(acct, 9999)['ok'] is False
    assert customers.set_default_customer_payment_method(acct, pm1['method_id'])['ok'] is True

    # Apply payment using saved tokenized method + missing method guard
    assert customers.apply_customer_payment(acct, 100.0, payment_method_id=9999)['ok'] is False
    pay_res = customers.apply_customer_payment(acct, 100.0, recorded_by='fin_rep', payment_method_id=pm1['method_id'])
    assert pay_res['ok'] is True
    assert pay_res['payment_method_summary'] == 'Visa •••• 4242'

    # Revoke default method -> promotes remaining method
    assert customers.delete_customer_payment_method('bad', 1)['ok'] is False
    assert customers.delete_customer_payment_method(acct, 9999)['ok'] is False
    assert customers.delete_customer_payment_method(acct, pm1['method_id'])['ok'] is True
    assert customers.get_customer_payment_methods(acct)[0]['method_id'] == pm2['method_id']
    assert customers.get_customer_payment_methods(acct)[0]['is_default'] == 1

    # Place an order referencing a saved delivery address & confirm invoice/pick-ticket snapshots
    assert orders.place_order([{'product_id': 100001, 'quantity': 1}], account_number=None, ship_to_address_id=a2['address_id'])['ok'] is False
    assert orders.place_order([{'product_id': 100001, 'quantity': 1}], account_number=acct, ship_to_address_id=9999)['ok'] is False
    ord_res = orders.place_order(
        [{'product_id': 100001, 'quantity': 2}], account_number=acct, ship_to_address_id=a2['address_id'], created_by='cs_rep',
    )
    assert ord_res['ok'] is True
    assert 'Job Site 2' in ord_res['ship_to_address']

    import fulfillment
    inv_data = orders.get_invoice_data(ord_res['invoice_number'])
    orders.display_invoice(inv_data)
    fulfillment.display_pick_ticket(ord_res['invoice_number'])
    printed = capsys.readouterr().out
    assert printed.count('Ship To:') >= 2

    # 360° CRM profile & CLI smoke test
    assert customers.get_customer_crm_profile('bad') is None
    assert customers.get_customer_crm_profile(9999) is None
    profile = customers.get_customer_crm_profile(acct)
    assert len(profile['addresses']) == 1
    assert len(profile['payment_methods']) == 1
    assert len(profile['recent_orders']) == 1
    assert len(profile['recent_payments']) == 1

    with patch('builtins.input', side_effect=['9999']):
        customers.customer_crm_cli()
    with patch('builtins.input', side_effect=[str(acct), 'y', 'New Contact', '614-555-7777', 'ops@keystone.example.com']):
        customers.customer_crm_cli()
    assert "CRM profile updated" in capsys.readouterr().out


def test_crm_db_error_rollbacks(monkeypatch, failing_db_factory):
    """Verify `sqlite3.Error` triggers clean rollback/defaults on all CRM service functions."""
    import database

    def _fail(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    assert _fail(lambda: customers.update_customer_crm_profile(1001, phone='123'))[1].rollback_calls == 1
    assert _fail(lambda: customers.get_customer_addresses(1001))[0] == []
    assert _fail(lambda: customers.add_customer_address(1001, 'DELIVERY', 'Yard', '1 St', 'Col', 'OH', '43215'))[1].rollback_calls == 1
    assert _fail(lambda: customers.update_customer_address(1001, 1, label='Yard'))[1].rollback_calls == 1
    assert _fail(lambda: customers.delete_customer_address(1001, 1))[1].rollback_calls == 1
    assert _fail(lambda: customers.get_customer_payment_methods(1001))[0] == []
    assert _fail(lambda: customers.add_customer_payment_method(1001, 'ACH', 'Chase', '1234'))[1].rollback_calls == 1
    assert _fail(lambda: customers.set_default_customer_payment_method(1001, 1))[1].rollback_calls == 1
    assert _fail(lambda: customers.delete_customer_payment_method(1001, 1))[1].rollback_calls == 1




