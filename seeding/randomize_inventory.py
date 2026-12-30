"""
Legacy CSV Inventory Randomizer Utility.

Simulates realistic warehouse stock levels, incoming shipments, and future
restock dates in `products.csv` using truckload rules (`delivery_rules.csv`)
and hero-to-accessory ratios (`requirements.csv`). Used prior to SQLite
migration to generate realistic starting data.
"""

# ----- IMPORTS SECTION -----
import csv
import os
import random
import math
from datetime import datetime, timedelta

# Resolve CSV paths inside data/ relative to the project root
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')
PRODUCTS_CSV = os.path.join(DATA_DIR, 'products.csv')
REQUIREMENTS_CSV = os.path.join(DATA_DIR, 'requirements.csv')
DELIVERY_RULES_CSV = os.path.join(DATA_DIR, 'delivery_rules.csv')


# ----- FUNCTIONS DEFINITIONS -----

def randomize_inventory():
    """
    Randomize on-hand and incoming stock levels in `data/products.csv`.

    Hero products are assigned stock between `min_stock` and a full truckload
    (`unit_per_truck`), with a 50% probability of an incoming shipment scheduled
    5–10 years in the future. Accessory stock and incoming shipments are then
    scaled proportionally to their parent brand's hero product using
    `data/requirements.csv` multipliers plus random variance.
    """
    with open(PRODUCTS_CSV, mode='r', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        products = list(reader)

    with open(REQUIREMENTS_CSV, mode='r', encoding='utf-8', newline='') as f:
        reqs_lookup = {
            (row['category'], row['required_accessory']): float(row['quantity_multiplier'])
            for row in csv.DictReader(f)
        }

    with open(DELIVERY_RULES_CSV, mode='r', encoding='utf-8', newline='') as f:
        rules_lookup = {
            row['category']: {
                'unit_per_truck': int(row['unit_per_truck']),
                'min_stock': int(row['min_stock']),
            }
            for row in csv.DictReader(f)
        }

    hero_by_brand = {}

    # Pass 1: Handle Hero Products
    for row in products:
        if row['sub_category'] == "Hero":
            rule = rules_lookup.get(row['category'])
            if rule:
                # Set on-hand inventory between min_stock and a full truckload
                row['inventory'] = str(random.randint(rule['min_stock'], rule['unit_per_truck']))

                # 50% chance of an incoming replenishment shipment
                if random.choice([True, False]):
                    row['incoming'] = str(random.randint(rule['min_stock'], rule['unit_per_truck'] // 2))
                    # Use dates 5-10 years out so simulated restock dates do not expire quickly
                    days_out = random.randint(1825, 3650)
                    row['restock_date'] = (datetime.now() + timedelta(days=days_out)).strftime(
                        '%m/%d/%Y')
                else:
                    # No incoming shipment scheduled for this product
                    row['incoming'] = '0'
                    row['restock_date'] = "0/00/0000"
            hero_by_brand[row['brand']] = row

    # Pass 2: Handle Accessories
    for row in products:
        if row['sub_category'] != "Hero":
            # Locate the parent Hero product for this same brand to anchor accessory stock
            brand_hero = hero_by_brand.get(row['brand'])
            # Look up the standard accessory-to-hero quantity multiplier
            mult = reqs_lookup.get((row['category'], row['sub_category']))

            if brand_hero is not None and mult is not None:
                # Scale accessory on-hand stock from hero stock with +/-15% variance
                ideal_stock = int(brand_hero['inventory']) * mult
                variance = random.uniform(0.85, 1.15)
                row['inventory'] = str(int(ideal_stock * variance))

                # Tie accessory incoming shipments to the parent Hero's delivery schedule
                hero_incoming = int(brand_hero['incoming'])
                if hero_incoming > 0:
                    acc_incoming = math.ceil(hero_incoming * mult * random.uniform(0.9, 1.1))
                    row['incoming'] = str(acc_incoming)
                    row['restock_date'] = brand_hero['restock_date']
                else:
                    row['incoming'] = '0'
                    row['restock_date'] = "0/00/0000"

    # Persist the randomized inventory figures back to data/products.csv
    with open(PRODUCTS_CSV, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(products)
    print(f"Success! {len(products)} inventory levels randomized.")


# ----- EXECUTION BLOCK -----

if __name__ == "__main__":
    print(f"Beginning inventory randomization...")
    randomize_inventory()
