"""
Inventory Control CLI Menu Orchestrator.

Provides the interactive Inventory Management submenu routing between catalog
CRUD operations (`catalog.py`), warehouse stock logistics (`logistics.py`),
and auditing / cycle count books (`auditing.py`).
"""

import auditing
import catalog
import logistics
import quotes


def inventory_management_menu():
    """
    Display and handle the interactive Inventory Management submenu.

    Loops until the user selects '99' to return to the Main Menu, providing
    access to product lookups, PO receiving, cycle counts, quick stock/ETA
    checks, pricing updates, and catalog CRUD.
    """
    while True:
        print(f"\n --- Inventory Management ---")
        print("01: View Product Details")
        print("02: Receive Incoming PO (Dock Delivery)")
        print("03: Cycle Count (Manual Adjustment)")
        print("04: Add New Product")
        print("05: Update Product Details")
        print("06: Delete Product")
        print("07: Remove Brand")
        print("08: Remove Category")
        print("09: Remove Sub-Category")
        print("10: Quick Stock & Restock ETA Check")
        print("11: Update Product Pricing & Cost")
        print("12: Inventory Auditing & Cycle Count Books")
        print("13: Manage Kit & Quoting Rules")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ")
        match choice:
            case '01':
                catalog.view_product()
            case '02':
                logistics.receive_po()
            case '03':
                logistics.cycle_count()
            case '04':
                catalog.add_product()
            case '05':
                catalog.update_product()
            case '06':
                catalog.delete_product()
            case '07':
                catalog.remove_brand()
            case '08':
                catalog.remove_category()
            case '09':
                catalog.remove_sub_category()
            case '10':
                logistics.check_stock_status()
            case '11':
                catalog.update_product_pricing()
            case '12':
                auditing.auditing_menu()
            case '13':
                quotes.manage_kit_rules_menu()
            case '99':
                break
            case _:
                print("Invalid selection.")
