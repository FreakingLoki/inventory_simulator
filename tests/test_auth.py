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
