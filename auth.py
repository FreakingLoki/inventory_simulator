"""
Authentication, Role-Based Access Control (RBAC) & User Management Module.

Uses pure Python standard library cryptography (`hashlib.pbkdf2_hmac` with
per-user random salts and constant-time `hmac.compare_digest`) so no external
packages are required. Separates the pure User/RBAC Service Layer (safe for
reuse inside a future FastAPI web backend) from thin CLI prompts/menus.
"""

import getpass
import hashlib
import hmac
import os
import sqlite3
from datetime import datetime
import database

DEFAULT_ACTOR = 'system'
DEFAULT_ADMIN_USERNAME = 'admin'
DEFAULT_ADMIN_PASSWORD = 'admin123'
PBKDF2_ITERATIONS = 100_000

VALID_THEMES = ('light', 'dark', 'high-contrast')
VALID_COLOR_VISION_MODES = (
    'default', 'deuteranopia', 'protanopia', 'tritanopia', 'achromatopsia',
)

VALID_ROLES = (
    'ADMIN',
    'SALES',
    'SALES_MANAGER',
    'CUSTOMER_SERVICE',
    'CUSTOMER_SERVICE_MANAGER',
    'SELECTOR',
    'FULFILLMENT_MANAGER',
    'INVENTORY_CONTROL',
    'INVENTORY_MANAGER',
    'FINANCE',
    'FINANCE_MANAGER',
)

MANAGER_MANAGED_ROLES = {
    'SALES_MANAGER': {'SALES'},
    'CUSTOMER_SERVICE_MANAGER': {'CUSTOMER_SERVICE'},
    'FULFILLMENT_MANAGER': {'SELECTOR'},
    'INVENTORY_MANAGER': {'INVENTORY_CONTROL'},
    'FINANCE_MANAGER': {'FINANCE'},
}

ROLE_PERMISSIONS = {
    'ADMIN': {'*'},
    'SALES': {
        'QUOTE_ORDER', 'CATALOG_VIEW', 'ORDER_HISTORY',
        'CUSTOMER_VIEW', 'CUSTOMER_MANAGE', 'CRM_VIEW', 'CRM_MANAGE',
    },
    'SALES_MANAGER': {
        'QUOTE_ORDER', 'CATALOG_VIEW', 'ORDER_HISTORY',
        'CUSTOMER_VIEW', 'CUSTOMER_MANAGE', 'CRM_VIEW', 'CRM_MANAGE',
        'PAYMENT_METHODS_MANAGE',
        'PRICING_MANAGE', 'SALES_KPI', 'TEAM_PASSWORD_RESET',
        'EXPENSE_PO_APPROVE', 'CHANGE_LOG_VIEW',
    },
    'CUSTOMER_SERVICE': {
        'QUOTE_ORDER', 'CATALOG_VIEW', 'ORDER_HISTORY',
        'CUSTOMER_VIEW', 'CUSTOMER_MANAGE',
        'CRM_VIEW', 'CRM_MANAGE', 'PAYMENT_METHODS_MANAGE',
    },
    'CUSTOMER_SERVICE_MANAGER': {
        'QUOTE_ORDER', 'CATALOG_VIEW', 'ORDER_HISTORY',
        'CUSTOMER_VIEW', 'CUSTOMER_MANAGE',
        'CRM_VIEW', 'CRM_MANAGE', 'PAYMENT_METHODS_MANAGE',
        'SALES_KPI', 'TEAM_PASSWORD_RESET', 'EXPENSE_PO_APPROVE',
        'CHANGE_LOG_VIEW',
    },
    'SELECTOR': {
        'CATALOG_VIEW', 'FULFILLMENT', 'STOCK_CHECK',
    },
    'FULFILLMENT_MANAGER': {
        'CATALOG_VIEW', 'FULFILLMENT', 'STOCK_CHECK',
        'CRM_VIEW', 'WAREHOUSE_KPI', 'TEAM_PASSWORD_RESET',
        'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'CHANGE_LOG_VIEW',
    },
    'INVENTORY_CONTROL': {
        'CATALOG_VIEW', 'INVENTORY_MANAGE', 'WAREHOUSE_MANAGE',
        'PURCHASING', 'AUDITING', 'STOCK_CHECK',
        'EXPENSE_PO_MANAGE',
    },
    'INVENTORY_MANAGER': {
        'CATALOG_VIEW', 'INVENTORY_MANAGE', 'WAREHOUSE_MANAGE',
        'PURCHASING', 'AUDITING', 'STOCK_CHECK',
        'PRICING_MANAGE', 'AUDITING_KPI', 'WAREHOUSE_KPI', 'TEAM_PASSWORD_RESET',
        'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'CHANGE_LOG_VIEW',
    },
    'FINANCE': {
        'CATALOG_VIEW', 'ORDER_HISTORY', 'CUSTOMER_VIEW',
        'CRM_VIEW', 'PAYMENT_METHODS_MANAGE',
        'FINANCE_MANAGE', 'ANALYTICS', 'PURCHASING_VIEW',
        'EXPENSE_PO_MANAGE',
    },
    'FINANCE_MANAGER': {
        'CATALOG_VIEW', 'ORDER_HISTORY', 'CUSTOMER_VIEW',
        'CRM_VIEW', 'CRM_MANAGE', 'PAYMENT_METHODS_MANAGE',
        'FINANCE_MANAGE', 'ANALYTICS', 'PURCHASING_VIEW',
        'PRICING_MANAGE', 'FINANCE_KPI', 'SALES_KPI', 'TEAM_PASSWORD_RESET',
        'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'CHANGE_LOG_VIEW',
    },
}

_CURRENT_USER = None


# =============================================================================
# PASSWORD HASHING & VERIFICATION
# =============================================================================

def hash_password(password):
    """
    Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt.

    Args:
        password (str): Plaintext password to hash.

    Returns:
        str: Encoded hash formatted as `'<salt_hex>:<digest_hex>'`.
    """
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string.")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password, stored_hash):
    """
    Verify a plaintext password against a stored `'<salt_hex>:<digest_hex>'` hash.

    Uses `hmac.compare_digest` for constant-time comparison. Returns False on
    malformed hashes or mismatched passwords.
    """
    if not isinstance(password, str) or not isinstance(stored_hash, str) or ':' not in stored_hash:
        return False
    try:
        salt_hex, digest_hex = stored_hash.split(':', 1)
        salt = bytes.fromhex(salt_hex)
        expected_digest = bytes.fromhex(digest_hex)
    except ValueError:
        return False

    actual_digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)
    return hmac.compare_digest(actual_digest, expected_digest)


# =============================================================================
# SESSION CONTEXT & PERMISSION CHECKS
# =============================================================================

def get_current_user():
    """Return the currently authenticated user dict, or None if no session is active."""
    return _CURRENT_USER


def get_current_username():
    """Return the active user's username for attribution, falling back to `'system'`."""
    if _CURRENT_USER and _CURRENT_USER.get('username'):
        return _CURRENT_USER['username']
    return DEFAULT_ACTOR


def set_current_user(user):
    """Set the active authenticated session user dictionary."""
    global _CURRENT_USER
    _CURRENT_USER = dict(user) if user else None


def clear_current_user():
    """Clear the active user session (log out)."""
    global _CURRENT_USER
    _CURRENT_USER = None


def has_permission(permission, user=None):
    """
    Evaluate whether a user possesses the requested permission key.

    Fails closed (`False`) when no user is authenticated. Users with role
    `'ADMIN'` (or wildcard `'*'` permission) are granted unrestricted access.

    Args:
        permission (str): Permission identifier (e.g., `'ANALYTICS'`, `'USER_MANAGE'`).
        user (dict | None): Explicit user dict; defaults to active session user.

    Returns:
        bool: True if authorized, False otherwise.
    """
    actor = user if user is not None else _CURRENT_USER
    if not actor:
        return False
    role = str(actor.get('role', '')).upper()
    perms = ROLE_PERMISSIONS.get(role, set())
    return role == 'ADMIN' or '*' in perms or permission in perms


def get_managed_roles(role):
    """Return the set of subordinate staff roles managed by `role`."""
    return set(MANAGER_MANAGED_ROLES.get(str(role or '').upper(), set()))


def get_user_by_username(username):
    """Return a single sanitized user dict by case-insensitive username, or None."""
    uname = (username or '').strip()
    if not uname:
        return None
    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        return _sanitize_user_row(row) if row else None
    except sqlite3.Error:
        return None
    finally:
        connection.close()


def can_reset_password_for(actor_user, target_user):
    """Return True if `actor_user` may reset `target_user`'s password."""
    if not actor_user or not target_user:
        return False
    actor_role = str(actor_user.get('role', '')).upper()
    if actor_role == 'ADMIN':
        return True
    if str(actor_user.get('username', '')).lower() == str(target_user.get('username', '')).lower():
        return True
    return str(target_user.get('role', '')).upper() in get_managed_roles(actor_role)


def list_visible_users_for(actor_user, search=None, role_filter=None, status_filter=None):
    """
    Return sanitized user accounts visible to `actor_user` with optional filters.

    - `ADMIN`: sees all accounts.
    - Department Managers: see self + accounts in their managed subordinate role(s).
    - Staff: see only their own account.
    """
    if not actor_user:
        return []
    actor_role = str(actor_user.get('role', '')).upper()
    actor_name = str(actor_user.get('username', '')).lower()
    managed = get_managed_roles(actor_role)

    users = list_users(include_inactive=True)
    if actor_role == 'ADMIN':
        scoped = users
    elif managed:
        scoped = [
            u for u in users
            if u['username'].lower() == actor_name or u['role'].upper() in managed
        ]
    else:
        scoped = [u for u in users if u['username'].lower() == actor_name]

    if role_filter and str(role_filter).strip().upper() not in ('', 'ALL'):
        rf = str(role_filter).strip().upper()
        scoped = [u for u in scoped if u['role'].upper() == rf]

    if status_filter is not None and str(status_filter).strip().lower() not in ('', 'all'):
        sf = str(status_filter).strip().lower()
        if sf in ('active', '1', 'true'):
            scoped = [u for u in scoped if u['is_active'] == 1]
        elif sf in ('inactive', '0', 'false'):
            scoped = [u for u in scoped if u['is_active'] == 0]

    if search and str(search).strip():
        term = str(search).strip().lower()
        scoped = [
            u for u in scoped
            if term in str(u['user_id']).lower()
            or term in u['username'].lower()
            or term in u['full_name'].lower()
            or term in u['role'].lower()
        ]
    return scoped


def change_own_password(username, current_password, new_password):
    """Verify `current_password` before updating `username`'s password."""
    if not isinstance(new_password, str) or len(new_password) < 4:
        return {'ok': False, 'message': 'New password must be at least 4 characters.'}
    verified = authenticate_user(username, current_password)
    if not verified:
        return {'ok': False, 'message': 'Current password is incorrect.'}
    if not change_password(username, new_password):
        return {'ok': False, 'message': 'Failed to update password.'}
    return {'ok': True, 'message': 'Your password has been updated.'}


# =============================================================================
# PURE USER MANAGEMENT SERVICE LAYER (ZERO CLI I/O, NO PASSWORD HASH LEAKS)
# =============================================================================

def _sanitize_user_row(row):
    """Convert a SQLite row into a public user dict omitting `password_hash`."""
    keys = row.keys()
    return {
        'user_id': int(row['user_id']),
        'username': row['username'],
        'full_name': row['full_name'],
        'role': row['role'],
        'is_active': int(row['is_active']),
        'created_at': row['created_at'],
        'theme_preference': (
            row['theme_preference'] if 'theme_preference' in keys and row['theme_preference'] else 'light'
        ),
        'color_vision_mode': (
            row['color_vision_mode'] if 'color_vision_mode' in keys and row['color_vision_mode'] else 'default'
        ),
    }


def update_user_display_preferences(username, theme_preference=None, color_vision_mode=None):
    """
    Persist per-user UI theme and color-vision accessibility preferences.

    Returns:
        dict: `{'ok': bool, 'message': str, 'user': dict}` on success, or
        `{'ok': False, 'message': str}` on validation/database error.
    """
    uname = (username or '').strip()
    if not uname:
        return {'ok': False, 'message': 'Username is required.'}

    updates = []
    params = []

    if theme_preference is not None:
        theme = str(theme_preference).strip().lower()
        if theme not in VALID_THEMES:
            return {
                'ok': False,
                'message': f"Invalid theme '{theme}'. Choose from: {', '.join(VALID_THEMES)}.",
            }
        updates.append('theme_preference = ?')
        params.append(theme)

    if color_vision_mode is not None:
        mode = str(color_vision_mode).strip().lower()
        if mode not in VALID_COLOR_VISION_MODES:
            return {
                'ok': False,
                'message': f"Invalid color vision mode '{mode}'. Choose from: {', '.join(VALID_COLOR_VISION_MODES)}.",
            }
        updates.append('color_vision_mode = ?')
        params.append(mode)

    if not updates:
        return {'ok': False, 'message': 'Provide at least one preference to update.'}

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        if not row:
            return {'ok': False, 'message': f"User '{uname}' not found."}

        params.append(row['user_id'])
        cursor.execute(f"UPDATE users SET {', '.join(updates)} WHERE user_id = ?", params)
        connection.commit()

        cursor.execute("SELECT * FROM users WHERE user_id = ?", (row['user_id'],))
        updated_user = _sanitize_user_row(cursor.fetchone())
        if _CURRENT_USER and _CURRENT_USER.get('user_id') == updated_user['user_id']:
            _CURRENT_USER['theme_preference'] = updated_user['theme_preference']
            _CURRENT_USER['color_vision_mode'] = updated_user['color_vision_mode']
        return {'ok': True, 'message': 'Display preferences saved.', 'user': updated_user}
    except sqlite3.Error as exc:
        connection.rollback()
        return {'ok': False, 'message': f"Database error saving preferences: {exc}"}
    finally:
        connection.close()


def _count_active_admins(cursor, exclude_username=None):
    """Count active `ADMIN` accounts, optionally excluding a specific username."""
    if exclude_username:
        cursor.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'ADMIN' AND is_active = 1 AND LOWER(username) != LOWER(?)",
            (exclude_username,),
        )
    else:
        cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'ADMIN' AND is_active = 1")
    return int(cursor.fetchone()[0])


def ensure_default_admin(connection=None):
    """
    Seed the default bootstrap `ADMIN` account when the `users` table is empty.

    Never overwrites or recreates accounts once at least one user exists, so
    password updates, role changes, or renamed Admin accounts persist safely.

    Args:
        connection (sqlite3.Connection | None): Optional existing DB connection.

    Returns:
        bool: True if the default Admin account was seeded, False otherwise.
    """
    owns_conn = connection is None
    conn = connection or database.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM users")
        if cursor.fetchone()[0] > 0:
            return False

        pw_hash = hash_password(DEFAULT_ADMIN_PASSWORD)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
            INSERT INTO users (username, full_name, role, password_hash, is_active, created_at)
            VALUES (?, ?, 'ADMIN', ?, 1, ?)
        """, (DEFAULT_ADMIN_USERNAME, 'System Administrator', pw_hash, created_at))
        conn.commit()
        return True
    except sqlite3.Error:
        if owns_conn:
            conn.rollback()
        return False
    finally:
        if owns_conn:
            conn.close()


def create_user(username, full_name, role, password, performed_by=None):
    """
    Validate and create a new WMS user account with a salted PBKDF2 password hash.

    Returns:
        dict | None: Sanitized user dict (without `password_hash`) or None on error.
    """
    uname = (username or '').strip()
    fname = (full_name or '').strip()
    role_up = (role or '').strip().upper()
    if not uname or not fname:
        return None
    if role_up not in VALID_ROLES:
        return None
    if not isinstance(password, str) or len(password) < 4:
        return None

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        if cursor.fetchone():
            return None

        pw_hash = hash_password(password)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
            INSERT INTO users (username, full_name, role, password_hash, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
        """, (uname, fname, role_up, pw_hash, created_at))
        new_id = cursor.lastrowid
        import auditing
        auditing.log_audit_event(
            cursor, 'USER', uname, 'USER_CREATE',
            changes={
                'username': {'old': None, 'new': uname},
                'full_name': {'old': None, 'new': fname},
                'role': {'old': None, 'new': role_up},
            },
            actor=performed_by,
        )
        connection.commit()

        cursor.execute("SELECT * FROM users WHERE user_id = ?", (new_id,))
        return _sanitize_user_row(cursor.fetchone())
    except sqlite3.Error:
        connection.rollback()
        return None
    finally:
        connection.close()


def authenticate_user(username, password):
    """
    Authenticate an active user by username and password (case-insensitive username).

    Returns:
        dict | None: Sanitized user dict on success, or None if invalid/inactive.
    """
    uname = (username or '').strip()
    if not uname or not isinstance(password, str):
        return None

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        if not row or not row['is_active']:
            return None
        if not verify_password(password, row['password_hash']):
            return None
        return _sanitize_user_row(row)
    except sqlite3.Error:
        return None
    finally:
        connection.close()


def list_users(include_inactive=True):
    """Return all user accounts (or active only) ordered by `user_id` without hashes."""
    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        if include_inactive:
            cursor.execute("SELECT * FROM users ORDER BY user_id ASC")
        else:
            cursor.execute("SELECT * FROM users WHERE is_active = 1 ORDER BY user_id ASC")
        return [_sanitize_user_row(row) for row in cursor.fetchall()]
    except sqlite3.Error:
        return []
    finally:
        connection.close()


def update_user_role(username, new_role, performed_by=None):
    """
    Change a user's RBAC role while preventing demotion of the last active `ADMIN`.

    Returns:
        bool: True if updated, False on validation error, missing user, or safeguard block.
    """
    uname = (username or '').strip()
    role_up = (new_role or '').strip().upper()
    if not uname or role_up not in VALID_ROLES:
        return False

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        if not row:
            return False

        if row['role'] == 'ADMIN' and row['is_active'] == 1 and role_up != 'ADMIN':
            if _count_active_admins(cursor, exclude_username=row['username']) == 0:
                return False

        old_role = row['role']
        cursor.execute("UPDATE users SET role = ? WHERE user_id = ?", (role_up, row['user_id']))
        if old_role != role_up:
            import auditing
            auditing.log_audit_event(
                cursor, 'USER', row['username'], 'USER_ROLE_CHANGE',
                changes={'role': {'old': old_role, 'new': role_up}},
                actor=performed_by,
            )
        connection.commit()

        # Keep active session role synchronized if user edited their own account
        if _CURRENT_USER and _CURRENT_USER.get('user_id') == row['user_id']:
            _CURRENT_USER['role'] = role_up
        return True
    except sqlite3.Error:
        connection.rollback()
        return False
    finally:
        connection.close()


def set_user_active(username, is_active, performed_by=None):
    """
    Activate or deactivate a user account while safeguarding the last active `ADMIN`.

    Returns:
        bool: True if updated, False on missing user or last-admin safeguard block.
    """
    uname = (username or '').strip()
    flag = 1 if is_active else 0
    if not uname:
        return False

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        if not row:
            return False

        if flag == 0 and row['role'] == 'ADMIN' and row['is_active'] == 1:
            if _count_active_admins(cursor, exclude_username=row['username']) == 0:
                return False

        old_flag = int(row['is_active'])
        cursor.execute("UPDATE users SET is_active = ? WHERE user_id = ?", (flag, row['user_id']))
        if old_flag != flag:
            import auditing
            auditing.log_audit_event(
                cursor, 'USER', row['username'], 'USER_STATUS_CHANGE',
                changes={'is_active': {'old': old_flag, 'new': flag}},
                actor=performed_by,
            )
        connection.commit()
        return True
    except sqlite3.Error:
        connection.rollback()
        return False
    finally:
        connection.close()


def change_password(username, new_password, performed_by=None):
    """
    Update a user's password hash (minimum 4 characters).

    Returns:
        bool: True if updated, False if validation fails or user does not exist.
    """
    uname = (username or '').strip()
    if not uname or not isinstance(new_password, str) or len(new_password) < 4:
        return False

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT user_id, username FROM users WHERE LOWER(username) = LOWER(?)", (uname,))
        row = cursor.fetchone()
        if not row:
            return False

        pw_hash = hash_password(new_password)
        cursor.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (pw_hash, row['user_id']))
        import auditing
        auditing.log_audit_event(
            cursor, 'USER', row['username'], 'USER_PASSWORD_CHANGE',
            changes={'password': {'old': '[REDACTED]', 'new': '[UPDATED]'}},
            actor=performed_by,
        )
        connection.commit()
        return True
    except sqlite3.Error:
        connection.rollback()
        return False
    finally:
        connection.close()


# =============================================================================
# CLI PRESENTATION LAYER
# =============================================================================

def login_prompt(max_attempts=3):
    """
    Interactively authenticate a user via username and masked password prompt.

    Sets the active session user on success. Returns None if cancelled (`'q'` or
    blank username) or if `max_attempts` consecutive failures occur.
    """
    print("\n===== WMS Operator Login =====")
    print("Default bootstrap Admin: username 'admin' (change password in User Management).")
    print("Enter 'q' to exit.")

    for attempt in range(1, max_attempts + 1):
        username = input("\nUsername: ").strip()
        if not username or username.lower() == 'q':
            print("Login cancelled.")
            return None

        password = getpass.getpass("Password: ")
        user = authenticate_user(username, password)
        if user:
            set_current_user(user)
            print(f"\n[SUCCESS] Welcome, {user['full_name']} ({user['username']}) [{user['role']}].")
            return user

        remaining = max_attempts - attempt
        if remaining > 0:
            print(f"[!] Invalid credentials or inactive account. {remaining} attempt(s) remaining.")
        else:
            print("[!] Maximum login attempts reached. Access denied.")
    return None


def display_users():
    """Render a formatted directory table of all WMS user accounts."""
    users = list_users(include_inactive=True)
    print("\n--- WMS User Accounts ---")
    if not users:
        print("No user accounts found.")
        return

    print(f"{'ID':<4} | {'Username':<18} | {'Full Name':<24} | {'Role':<18} | {'Status':<8} | {'Created'}")
    print("-" * 98)
    for u in users:
        status = "ACTIVE" if u['is_active'] else "INACTIVE"
        print(
            f"{u['user_id']:<4} | {u['username'][:18]:<18} | {u['full_name'][:24]:<24} | "
            f"{u['role']:<18} | {status:<8} | {u['created_at']}"
        )


def user_management_menu():
    """Admin-only interactive submenu for managing users, roles, and passwords."""
    if not has_permission('USER_MANAGE'):
        print("[!] Access denied: ADMIN role required to manage users and roles.")
        return

    while True:
        print("\n --- User & Role Management (ADMIN) ---")
        print("01: List All Users")
        print("02: Create New User")
        print("03: Update User Role")
        print("04: Change User Password")
        print("05: Activate / Deactivate User")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                display_users()
            case '02':
                uname = input("Username: ").strip()
                fname = input("Full Name: ").strip()
                print(f"Available Roles: {', '.join(VALID_ROLES)}")
                role = input("Role: ").strip().upper()
                pw = getpass.getpass("Initial Password (min 4 chars): ")
                user = create_user(uname, fname, role, pw)
                if user:
                    print(f"[SUCCESS] Created user '{user['username']}' with role '{user['role']}'.")
                else:
                    print("[!] Could not create user. Check username uniqueness, role, and password length (>= 4).")
            case '03':
                uname = input("Username to update: ").strip()
                print(f"Available Roles: {', '.join(VALID_ROLES)}")
                new_role = input("New Role: ").strip().upper()
                if update_user_role(uname, new_role):
                    print(f"[SUCCESS] Updated role for '{uname}' to '{new_role}'.")
                else:
                    print("[!] Role update failed (invalid user/role or cannot demote last active ADMIN).")
            case '04':
                uname = input("Username for password change: ").strip()
                new_pw = getpass.getpass("New Password (min 4 chars): ")
                if change_password(uname, new_pw):
                    print(f"[SUCCESS] Password updated for '{uname}'.")
                else:
                    print("[!] Password update failed (user not found or password < 4 chars).")
            case '05':
                uname = input("Username to toggle status: ").strip()
                action = input("Enter 'a' to Activate or 'd' to Deactivate: ").strip().lower()
                if action not in ('a', 'd'):
                    print("[!] Invalid choice. Enter 'a' or 'd'.")
                    continue
                target_active = (action == 'a')
                if set_user_active(uname, target_active):
                    state = "activated" if target_active else "deactivated"
                    print(f"[SUCCESS] User '{uname}' {state}.")
                else:
                    print("[!] Status update failed (user not found or cannot deactivate last active ADMIN).")
            case '99':
                break
            case _:
                print("Invalid selection.")
