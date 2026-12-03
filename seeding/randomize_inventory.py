"""
Legacy CSV Inventory Randomizer Utility.

Simulates realistic warehouse stock levels, incoming shipments, and future
restock dates in `products.csv` using truckload rules (`delivery_rules.csv`)
and hero-to-accessory ratios (`requirements.csv`). Used prior to SQLite
migration to generate realistic starting data.
"""

# ----- IMPORTS SECTION -----
import os
import random
import math
import pandas as pd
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
    products_df = pd.read_csv(PRODUCTS_CSV)
    reqs_df = pd.read_csv(REQUIREMENTS_CSV)
    rules_df = pd.read_csv(DELIVERY_RULES_CSV)

    # Build a fast lookup dictionary: {category: {'unit_per_truck': ..., 'min_stock': ...}}
    rules_lookup = rules_df.set_index('category').to_dict('index')

    # Iterate over every product row to assign simulated stock and incoming shipments
    for index, row in products_df.iterrows():
        category = row['category']
        sub_category = row['sub_category']

        # ----- Handle Hero Products -----
        if sub_category == "Hero":
            rule = rules_lookup.get(category)
            if rule:
                # Set on-hand inventory between min_stock and a full truckload
                products_df.at[index, 'inventory'] = random.randint(rule['min_stock'], rule['unit_per_truck'])

                # 50% chance of an incoming replenishment shipment
                if random.choice([True, False]):
                    products_df.at[index, 'incoming'] = random.randint(rule['min_stock'], rule['unit_per_truck'] // 2)
                    # Use dates 5-10 years out so simulated restock dates do not expire quickly
                    days_out = random.randint(1825, 3650)
                    products_df.at[index, 'restock_date'] = (datetime.now() + timedelta(days=days_out)).strftime(
                        '%m/%d/%Y')
                else:
                    # No incoming shipment scheduled for this product
                    products_df.at[index, 'incoming'] = 0
                    products_df.at[index, 'restock_date'] = "0/00/0000"

        # ----- Handle Accessories -----
        else:
            # Locate the parent Hero product for this same brand to anchor accessory stock
            brand_hero = products_df[(products_df['brand'] == row['brand']) &
                                     (products_df['sub_category'] == 'Hero')].iloc[0]

            # Look up the standard accessory-to-hero quantity multiplier
            match_req = reqs_df[(reqs_df['category'] == category) &
                                (reqs_df['required_accessory'] == sub_category)]

            if not match_req.empty:
                mult = match_req.iloc[0]['quantity_multiplier']

                # Scale accessory on-hand stock from hero stock with +/-15% variance
                ideal_stock = brand_hero['inventory'] * mult
                variance = random.uniform(0.85, 1.15)
                products_df.at[index, 'inventory'] = int(ideal_stock * variance)

                # Tie accessory incoming shipments to the parent Hero's delivery schedule
                if brand_hero['incoming'] > 0:
                    acc_incoming = math.ceil(brand_hero['incoming'] * mult * random.uniform(0.9, 1.1))
                    products_df.at[index, 'incoming'] = acc_incoming
                    products_df.at[index, 'restock_date'] = brand_hero['restock_date']
                else:
                    products_df.at[index, 'incoming'] = 0
                    products_df.at[index, 'restock_date'] = "0/00/0000"

    # Persist the randomized inventory figures back to data/products.csv
    products_df.to_csv(PRODUCTS_CSV, index=False)
    print(f"Success! {len(products_df)} inventory levels randomized.")


# ----- EXECUTION BLOCK -----

if __name__ == "__main__":
    print(f"Beginning inventory randomization...")
    randomize_inventory()
