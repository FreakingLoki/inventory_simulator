"""
Main Entry Point for the Portfolio: WMS Simulator.

Orchestrates the top-level interactive CLI loop and routes user selections
to the appropriate domain modules (quoting, catalog, inventory control, orders,
customers, warehouse facility management, order fulfillment/shipping,
purchasing & replenishment, business analysis & KPI reporting, and RBAC user
management).
"""

import analytics
import auth
import catalog
import customers
import database
import fulfillment
import inventory_control
import orders
import purchasing
import warehouse


MENU_ITEMS = (
    ('01', 'Build Quote / New Order', ('QUOTE_ORDER',)),
    ('02', 'List Hero Products', ('CATALOG_VIEW',)),
    ('03', 'List All Products', ('CATALOG_VIEW',)),
    ('04', 'View Order History', ('ORDER_HISTORY',)),
    ('05', 'Manage Inventory', ('INVENTORY_MANAGE', 'WAREHOUSE_MANAGE', 'AUDITING')),
    ('06', 'Manage Customers', ('CUSTOMER_VIEW',)),
    ('07', 'Manage Facility Layout', ('WAREHOUSE_MANAGE',)),
    ('08', 'Order Fulfillment & Shipping', ('FULFILLMENT',)),
    ('09', 'Purchasing & Replenishment', ('PURCHASING',)),
    ('10', 'Business Analysis & KPI Dashboard', ('ANALYTICS',)),
    ('11', 'Manage Users & Roles', ('USER_MANAGE',)),
)


def _is_option_allowed(required_perms, user):
    """Return True if `user` holds at least one required permission (ADMIN passes all)."""
    return any(auth.has_permission(perm, user) for perm in required_perms)


def main_menu():
    """
    Display the role-scoped CLI navigation menu and dispatch user selections.

    Shows only the options permitted for the authenticated session user (`ADMIN`
    sees every module including User & Role Management), blocks unauthorized
    direct entry, and supports switching users (`90`) without restarting.
    """
    perm_lookup = {code: perms for code, _, perms in MENU_ITEMS}

    while True:
        user = auth.get_current_user()
        print(f"\n ----- Main Menu -----")
        if user:
            print(f" Logged in as: {user.get('full_name', user['username'])} ({user['username']}) [{user['role']}]")

        for code, label, req_perms in MENU_ITEMS:
            if _is_option_allowed(req_perms, user):
                print(f"{code}: {label}")
        print("90: Switch User / Log Out")
        print("99: Exit")

        choice = input("\nEnter Selection: ").strip()

        if choice in perm_lookup and not _is_option_allowed(perm_lookup[choice], user):
            role_label = user['role'] if user else 'UNAUTHENTICATED'
            print(f"[!] Access denied for role '{role_label}'.")
            continue

        # Route the user's selection to the appropriate domain module
        match choice:
            case '01':
                orders.start_quote_flow()
            case '02' | '03':
                # Share the same catalog display helper; filter to Hero items only for '02'
                catalog.display_inventory_list(only_heroes=(choice == '02'))
            case '04':
                orders.order_history_manager()
            case '05':
                inventory_control.inventory_management_menu()
            case '06':
                customers.customer_management_menu()
            case '07':
                warehouse.facility_management_menu()
            case '08':
                fulfillment.fulfillment_menu()
            case '09':
                purchasing.purchasing_menu()
            case '10':
                analytics.analytics_menu()
            case '11':
                auth.user_management_menu()
            case '90':
                auth.clear_current_user()
                if not auth.login_prompt():
                    print("Exiting...")
                    break
            case '99':
                print("Exiting...")
                break
            case _:
                print("Invalid choice, try again.")


if __name__ == "__main__":
    # Bootstrap the local SQLite database, rulebook tables, and default Admin account
    database.initialize_local_database()

    # Only launch the interactive menu if integrity checks and operator login succeed
    if database.check_setup() and auth.login_prompt():
        main_menu()
