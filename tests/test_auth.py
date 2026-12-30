"""
Unit Tests for Authentication, RBAC & User Management (`auth.py`).

Covers PBKDF2-HMAC-SHA256 hashing/verification, role permission enforcement
(including ADMIN full wildcard access), default bootstrap Admin seeding, user
CRUD safeguards against removing the last active ADMIN, CLI login/admin menus,
and sanitized user dicts without password hashes.
"""

from unittest.mock import patch
import pytest
import auth


def test_password_hashing_and_verification():
    """Verify PBKDF2 hashes use random per-user salts and verify in constant time."""
    h1 = auth.hash_password("secret123")
    h2 = auth.hash_password("secret123")
    assert h1 != h2  # Random salt per hash
    assert auth.verify_password("secret123", h1) is True
    assert auth.verify_password("wrong", h1) is False
    assert auth.verify_password("secret123", "malformed-no-colon") is False
    assert auth.verify_password("secret123", "zz:yy") is False

    with pytest.raises(ValueError):
        auth.hash_password("")


def test_role_permission_matrix_and_session():
    """Verify ADMIN has unrestricted access, roles stay scoped, and no-session fails closed."""
    auth.clear_current_user()
    assert auth.get_current_user() is None
    assert auth.get_current_username() == 'system'
    assert auth.has_permission('ANALYTICS') is False

    admin = {'username': 'boss', 'role': 'ADMIN'}
    assert auth.has_permission('USER_MANAGE', admin) is True
    assert auth.has_permission('ANALYTICS', admin) is True
    assert auth.has_permission('ANYTHING_CUSTOM', admin) is True

    selector = {'username': 'picker', 'role': 'SELECTOR'}
    assert auth.has_permission('FULFILLMENT', selector) is True
    assert auth.has_permission('ANALYTICS', selector) is False
    assert auth.has_permission('USER_MANAGE', selector) is False

    finance = {'username': 'cfo', 'role': 'FINANCE'}
    assert auth.has_permission('FINANCE_MANAGE', finance) is True
    assert auth.has_permission('ANALYTICS', finance) is True
    assert auth.has_permission('PURCHASING', finance) is False

    auth.set_current_user(selector)
    assert auth.get_current_username() == 'picker'
    assert auth.has_permission('FULFILLMENT') is True
    auth.clear_current_user()


def test_user_crud_and_last_admin_safeguards(mock_db):
    """Verify default admin seeding, CRUD validations, hash omission, and last-admin protection."""
    assert auth.ensure_default_admin() is True
    assert auth.ensure_default_admin() is False  # Idempotent: does not duplicate/overwrite

    admin = auth.authenticate_user('ADMIN', auth.DEFAULT_ADMIN_PASSWORD)
    assert admin is not None
    assert admin['role'] == 'ADMIN'
    assert 'password_hash' not in admin

    # Invalid create guards
    assert auth.create_user('', 'Name', 'SALES', 'pass123') is None
    assert auth.create_user('alice', 'Alice', 'BADROLE', 'pass123') is None
    assert auth.create_user('alice', 'Alice', 'SALES', '12') is None
    assert auth.create_user('admin', 'Dup Admin', 'ADMIN', 'pass123') is None

    # Create valid user
    alice = auth.create_user('alice', 'Alice Sales', 'sales', 'pass1234')
    assert alice is not None and alice['role'] == 'SALES'
    assert 'password_hash' not in alice

    # Cannot demote or deactivate the sole active ADMIN
    assert auth.update_user_role('admin', 'SALES') is False
    assert auth.set_user_active('admin', False) is False

    # Promote Alice to ADMIN -> now demoting/deactivating admin is allowed
    assert auth.update_user_role('alice', 'ADMIN') is True
    assert auth.update_user_role('admin', 'FINANCE') is True

    # Password change & deactivate flow
    assert auth.change_password('alice', '12') is False
    assert auth.change_password('alice', 'newpass99') is True
    assert auth.authenticate_user('alice', 'pass1234') is None
    assert auth.authenticate_user('alice', 'newpass99') is not None

    assert auth.set_user_active('admin', False) is True
    assert auth.authenticate_user('admin', auth.DEFAULT_ADMIN_PASSWORD) is None
    assert len(auth.list_users(include_inactive=True)) == 2
    assert len(auth.list_users(include_inactive=False)) == 1


def test_login_prompt_and_admin_menu(mock_db, capsys):
    """Verify CLI login lockout/cancel/success and ADMIN-only user management menu."""
    auth.ensure_default_admin()
    auth.clear_current_user()

    # Cancel login
    with patch('builtins.input', side_effect=['q']):
        assert auth.login_prompt() is None

    # Lockout after 2 failures
    with patch('builtins.input', side_effect=['admin', 'admin']), \
         patch('getpass.getpass', side_effect=['bad1', 'bad2']):
        assert auth.login_prompt(max_attempts=2) is None
    assert "Maximum login attempts reached" in capsys.readouterr().out

    # Successful login
    with patch('builtins.input', side_effect=['admin']), \
         patch('getpass.getpass', return_value=auth.DEFAULT_ADMIN_PASSWORD):
        logged = auth.login_prompt()
    assert logged is not None and logged['role'] == 'ADMIN'

    try:
        # Non-ADMIN denied access
        auth.set_current_user({'user_id': 99, 'username': 'bob', 'role': 'SALES'})
        auth.user_management_menu()
        assert "Access denied" in capsys.readouterr().out

        # ADMIN exercises all menu options
        auth.set_current_user(logged)
        menu_inputs = [
            '01',
            '02', 'jdoe', 'Jane Doe', 'SELECTOR',
            '03', 'jdoe', 'FINANCE',
            '04', 'jdoe',
            '05', 'jdoe', 'd',
            '05', 'jdoe', 'x',
            '05', 'jdoe', 'a',
            'bad', '99',
        ]
        with patch('builtins.input', side_effect=menu_inputs), \
             patch('getpass.getpass', side_effect=['pickpass', 'newpickpass']):
            auth.user_management_menu()
        out = capsys.readouterr().out
        assert "Created user 'jdoe'" in out
        assert "Updated role for 'jdoe' to 'FINANCE'" in out
        assert "Password updated for 'jdoe'" in out
        assert "deactivated" in out
        assert "activated" in out
        assert "Invalid selection" in out
    finally:
        auth.clear_current_user()


def test_operator_attribution_persists_across_modules(mock_db):
    """Verify active session username is stamped onto orders, payments, POs, books, and ledger rows."""
    import auditing
    import customers
    import orders
    import purchasing

    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance)
        VALUES (1001, 'Delta Lumber', 10000.0, 500.0)
    """)
    mock_db.commit()

    auth.set_current_user({'user_id': 7, 'username': 'jesse_admin', 'full_name': 'Jesse', 'role': 'ADMIN'})
    try:
        # 1. Order submission
        orders.submit_order(
            {'items': [{'id': 100001, 'name': 'Double-4 Siding', 'price': 252.0, 'base_cost': 150.0, 'avg_freight_cost': 15.0, 'quantity': 2}]},
            {'account_number': 1001, 'unpaid_balance': 500.0},
            504.0,
            '2026-12-25',
        )
        assert cursor.execute("SELECT created_by FROM orders WHERE invoice_number = 1001").fetchone()[0] == 'jesse_admin'

        # 2. Customer payment recording
        with patch('builtins.input', side_effect=['1001', '100']):
            customers.record_payment()
        assert cursor.execute("SELECT recorded_by FROM payments ORDER BY payment_id DESC LIMIT 1").fetchone()[0] == 'jesse_admin'

        # 3. Purchase order creation
        po_num = purchasing.create_purchase_order(1, [{'product_id': 100001, 'quantity_ordered': 10}], '2027-01-10')
        assert cursor.execute("SELECT created_by FROM purchase_orders WHERE po_number = ?", (po_num,)).fetchone()[0] == 'jesse_admin'

        # 4. Cycle count book & inventory transaction
        book_id = auditing.create_cycle_count_book('RANDOM', count=1)
        assert cursor.execute("SELECT created_by FROM cycle_count_books WHERE book_id = ?", (book_id,)).fetchone()[0] == 'jesse_admin'

        auditing.log_inventory_transaction(cursor, 100001, 'CYCLE_COUNT', 1, 87, 88, reference_id='MANUAL')
        mock_db.commit()
        txns = auditing.get_inventory_transactions(product_id=100001, limit=1)
        assert txns[0]['performed_by'] == 'jesse_admin'
    finally:
        auth.clear_current_user()


def test_auth_edge_branches_and_menu_failures(mock_db, capsys):
    """Verify empty user directory, validation guards, own-role sync, and failing menu branches."""
    # Empty directory display
    auth.display_users()
    assert "No user accounts found" in capsys.readouterr().out

    # Empty/non-string authenticate guards
    assert auth.authenticate_user('', 'pass') is None
    assert auth.authenticate_user('admin', 12345) is None

    # Seed admin + second admin so own-role sync can demote logged-in user safely
    auth.ensure_default_admin()
    second = auth.create_user('boss2', 'Second Admin', 'ADMIN', 'pass1234')
    assert second is not None

    # Missing-user / invalid-role guards
    assert auth.update_user_role('ghost', 'SALES') is False
    assert auth.update_user_role('admin', 'NOT_A_ROLE') is False
    assert auth.set_user_active('', True) is False
    assert auth.set_user_active('ghost', False) is False
    assert auth.change_password('', 'pass1234') is False
    assert auth.change_password('ghost', 'pass1234') is False

    # Active-session own-role synchronization
    auth.set_current_user(second)
    try:
        assert auth.update_user_role('boss2', 'FINANCE') is True
        assert auth.get_current_user()['role'] == 'FINANCE'

        # Restore ADMIN to exercise failing menu branches for options 02-05
        second['role'] = 'ADMIN'
        auth.set_current_user(second)
        fail_inputs = [
            '02', 'admin', 'Dup', 'SALES',      # Duplicate username -> create fails
            '03', 'ghost', 'SALES',             # Missing user -> role update fails
            '04', 'ghost',                      # Missing user -> password change fails
            '05', 'ghost', 'd',                 # Missing user -> status update fails
            '99',
        ]
        with patch('builtins.input', side_effect=fail_inputs), \
             patch('getpass.getpass', side_effect=['pw1234', 'pw5678']):
            auth.user_management_menu()
        out = capsys.readouterr().out
        assert "Could not create user" in out
        assert "Role update failed" in out
        assert "Password update failed" in out
        assert "Status update failed" in out
    finally:
        auth.clear_current_user()


def test_auth_db_error_rollbacks(monkeypatch, failing_db_factory):
    """Verify `sqlite3.Error` triggers rollback and safe failure returns across `auth.py`."""
    import database

    def _run_with_failing(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    res, c_seed = _run_with_failing(lambda: auth.ensure_default_admin())
    assert res is False
    assert c_seed.rollback_calls == 1

    res, c_create = _run_with_failing(lambda: auth.create_user('bob', 'Bob Builder', 'SALES', 'pw1234'))
    assert res is None
    assert c_create.rollback_calls == 1

    res, _ = _run_with_failing(lambda: auth.authenticate_user('bob', 'pw1234'))
    assert res is None

    res, _ = _run_with_failing(lambda: auth.list_users())
    assert res == []

    res, c_role = _run_with_failing(lambda: auth.update_user_role('bob', 'FINANCE'))
    assert res is False
    assert c_role.rollback_calls == 1

    res, c_act = _run_with_failing(lambda: auth.set_user_active('bob', False))
    assert res is False
    assert c_act.rollback_calls == 1

    res, c_pw = _run_with_failing(lambda: auth.change_password('bob', 'newpw1234'))
    assert res is False
    assert c_pw.rollback_calls == 1

    res, c_pref = _run_with_failing(
        lambda: auth.update_user_display_preferences('bob', theme_preference='dark')
    )
    assert res['ok'] is False
    assert c_pref.rollback_calls == 1


def test_update_user_display_preferences(mock_db):
    """Verify theme and color-vision accessibility preferences validate and persist per user."""
    auth.ensure_default_admin()
    user = auth.get_user_by_username('admin')
    assert user['theme_preference'] == 'light'
    assert user['color_vision_mode'] == 'default'

    # Validation guards
    assert auth.update_user_display_preferences('', theme_preference='dark')['ok'] is False
    assert auth.update_user_display_preferences('admin')['ok'] is False
    assert auth.update_user_display_preferences('admin', theme_preference='neon')['ok'] is False
    assert auth.update_user_display_preferences('admin', color_vision_mode='xray')['ok'] is False
    assert auth.update_user_display_preferences('nobody', theme_preference='dark')['ok'] is False

    # Valid update persists & syncs active session
    auth.set_current_user(user)
    try:
        res = auth.update_user_display_preferences(
            'ADMIN', theme_preference='High-Contrast', color_vision_mode='Deuteranopia'
        )
        assert res['ok'] is True
        assert res['user']['theme_preference'] == 'high-contrast'
        assert res['user']['color_vision_mode'] == 'deuteranopia'
        assert auth.get_current_user()['theme_preference'] == 'high-contrast'
        assert auth.get_current_user()['color_vision_mode'] == 'deuteranopia'

        # Re-read from DB & authenticate
        reloaded = auth.get_user_by_username('admin')
        assert reloaded['theme_preference'] == 'high-contrast'
        assert reloaded['color_vision_mode'] == 'deuteranopia'

        authed = auth.authenticate_user('admin', auth.DEFAULT_ADMIN_PASSWORD)
        assert authed['theme_preference'] == 'high-contrast'
        assert authed['color_vision_mode'] == 'deuteranopia'

        # Partial update preserves other field
        partial = auth.update_user_display_preferences('admin', theme_preference='dark')
        assert partial['ok'] is True
        assert partial['user']['theme_preference'] == 'dark'
        assert partial['user']['color_vision_mode'] == 'deuteranopia'
    finally:
        auth.clear_current_user()


