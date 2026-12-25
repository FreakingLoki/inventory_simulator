"""
Main Entry Point for the Portfolio: WMS Simulator.

Orchestrates the top-level interactive CLI loop and routes user selections
to the appropriate domain modules (quoting, catalog, inventory control, orders,
customers, warehouse facility management, order fulfillment/shipping,
purchasing & replenishment, and business analysis & KPI reporting).
"""

import analytics
import catalog
import customers
import database
import fulfillment
import inventory_control
import orders
import purchasing
import warehouse


def main_menu():
    """
    Display the primary CLI navigation menu and dispatch user selections.

    Runs in an infinite loop until the user selects '99' to exit, delegating
    each menu option to its corresponding domain module to maintain a strict
    Separation of Concerns.
    """
    while True:
        # Render the top-level application navigation options
        print(f"\n ----- Main Menu -----")
        print("01: Build Quote / New Order")
        print("02: List Hero Products")
        print("03: List All Products")
        print("04: View Order History")
        print("05: Manage Inventory")
        print("06: Manage Customers")
        print("07: Manage Facility Layout")
        print("08: Order Fulfillment & Shipping")
        print("09: Purchasing & Replenishment")
        print("10: Business Analysis & KPI Dashboard")
        print("99: Exit")

        choice = input("\nEnter Selection: ")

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
            case '99':
                print("Exiting...")
                break
            case _:
                print("Invalid choice, try again.")


if __name__ == "__main__":
    # Bootstrap the local SQLite database and rulebook tables on startup
    database.initialize_local_database()

    # Only launch the interactive menu if all required 3NF tables pass integrity checks
    if database.check_setup():
        main_menu()
