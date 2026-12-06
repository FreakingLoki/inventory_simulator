"""
Legacy Catalog & Rulebook Seeder Utility.

Generates the initial flat `products.csv` catalog and `requirements.csv`
accessory multiplier rulebook using category-specific generator classes
(`SidingCategory`, `RoofingCategory`, `SheetrockCategory`, `InsulationCategory`).
Products are assigned structured ID blocks by category and brand tier.
"""

# ----- IMPORTS SECTION -----

import csv
import os

# Resolve project data directory relative to this script so it works from any working directory
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')
PRODUCTS_CSV = os.path.join(DATA_DIR, 'products.csv')
REQUIREMENTS_CSV = os.path.join(DATA_DIR, 'requirements.csv')

# Default units-per-pallet multipliers keyed by (category, sub_category) with category fallbacks
DEFAULT_UNITS_PER_PALLET = {
    ("Siding", "Hero"): 12,
    ("Roofing", "Hero"): 36,
    ("Roofing", "Ridge Cap"): 40,
    ("Sheetrock", "Hero"): 30,
    ("Sheetrock", "Mud"): 36,
    ("Insulation", "Hero"): 24,
}
CATEGORY_DEFAULT_PALLET_UNITS = {
    "Siding": 50,
    "Roofing": 20,
    "Sheetrock": 60,
    "Insulation": 40,
}


def get_default_units_per_pallet(category, sub_category):
    """
    Resolve a realistic default `units_per_pallet` count for a category/sub-category.

    Args:
        category (str): Top-level product category.
        sub_category (str): Product sub-category or accessory type.

    Returns:
        int: Units per pallet used for warehouse bin capacity calculations.
    """
    return DEFAULT_UNITS_PER_PALLET.get(
        (category, sub_category),
        CATEGORY_DEFAULT_PALLET_UNITS.get(category, 25),
    )


# ----- CLASS DEFINITIONS -----

class BaseCategory:
    """
    Base blueprint for all building-product category generators.

    Manages brand-level pricing markup, sequential ID allocation within a
    category/brand ID block, and standardized product record formatting.
    """

    def __init__(self, brand_name, markup, start_id):
        """
        Initialize a category generator for a specific brand tier.

        Args:
            brand_name (str): Display name of the manufacturer/brand.
            markup (float): Pricing multiplier applied to base product prices.
            start_id (int): Starting numeric ID offset for this brand/category block.
        """
        self.brand_name = brand_name
        self.markup = markup
        # start_id separates catalog ID blocks logically by category and brand tier
        self.current_id = start_id
        self.products = []

    def get_next_id(self):
        """
        Increment and return the next sequential product ID in this block.

        ID block conventions:
            - Siding:     100000+
            - Roofing:    200000+
            - Sheetrock:  300000+
            - Insulation: 400000+

        Returns:
            int: Next unique product ID.
        """
        self.current_id += 1
        return self.current_id

    def add_product(self, category, sub_category, name, sub_type, unit, base_price, inventory=50, units_per_pallet=None):
        """
        Format and append a single product dictionary to `self.products`.

        Applies the brand's `markup` to `base_price`, derives realistic wholesale
        `base_cost` (60% of selling price) and `avg_freight_cost` (6% of selling
        price), assigns a realistic `units_per_pallet` multiplier, and initializes
        default values for incoming stock and restock date.

        Args:
            category (str): Top-level category (e.g., 'Siding').
            sub_category (str): Role or accessory type (e.g., 'Hero', 'J-Channel').
            name (str): Descriptive product name.
            sub_type (str): Color, R-Value, thickness, or 'Universal' modifier.
            unit (str): Unit of measure (e.g., 'Square', 'Bundle', 'PC', 'Bag').
            base_price (float): Base price before brand markup.
            inventory (int): Default starting on-hand count (defaults to 50).
            units_per_pallet (int | None): Optional pallet multiplier override.
        """
        unit_price = round(base_price * self.markup, 2)
        wholesale_cost = round(unit_price * 0.60, 2)
        freight_cost = round(unit_price * 0.06, 2)
        pallet_units = units_per_pallet if units_per_pallet is not None else get_default_units_per_pallet(category, sub_category)

        self.products.append({
            "id": self.get_next_id(),
            "brand": self.brand_name,
            "category": category,
            "sub_category": sub_category,
            "name": name,
            "sub_type": sub_type,
            "unit": unit,
            "price": unit_price,
            "base_cost": wholesale_cost,
            "avg_freight_cost": freight_cost,
            "units_per_pallet": pallet_units,
            "inventory": inventory,
            "incoming": 0,
            "restock_date": "0/00/0000"
        })


class SidingCategory(BaseCategory):
    """Generator for vinyl and stone-style siding panels and color-matched trim accessories."""

    def generate_siding(self):
        """
        Populate all siding hero profiles, standard color-matched accessories,
        and specialty stone-style siding panels with their dedicated accessories.
        """
        # Main vinyl siding panel profiles and their base prices per Square
        profiles = {
            "Double-4": 180.00,
            "Board and Batten": 210.00,
            "Dutchlap": 195.00,
            "Shake-Style": 280.00
        }
        # Standard color palette shared by vinyl panels and matching trim accessories
        standard_colors = ["Snow White", "Pebble", "Sandstone", "Midnight Blue", "Sage Green", "Honeycrisp", "Iron Grey",
                           "Sky Blue", "Coffee", "Olive", "Burgundy", "Sunset"]

        # 1. Generate "Hero" vinyl siding panels across all profiles and colors
        for profile, price in profiles.items():
            for color in standard_colors:
                self.add_product("Siding", "Hero", f"{profile} Siding", color, "Square", price)

        # 2. Generate color-matched siding trim & fastener accessories
        acc_types = {"J-Channel": 12.50, "Finish Trim": 15.00, "Starter Strip": 10.00, "Trim Nails (1lb)": 8.50,
                     "Outside Corner Post": 17.50, "Inside Corner Post": 16.50}
        for acc, price in acc_types.items():
            for color in standard_colors:
                self.add_product("Siding", acc, acc, color, "PC", price, inventory=100)

        # 3. Generate luxury stone-style siding panels (limited to 3 stone colors) and stone-specific trim
        stone_colors = ["Dark Grey", "Light Grey", "Sandy Tan"]
        for color in stone_colors:
            self.add_product("Siding", "Hero", "Luxury Stone-Style Siding", color, "Square", 450.00)
            # Stone-specific accessories
            self.add_product("Siding", "Stone Ledge", "Stone Ledge", color, "PC", 45.00)
            self.add_product("Siding", "Stone Corner", "Stone Corner", color, "PC", 65.00)


class RoofingCategory(BaseCategory):
    """Generator for asphalt/slate-style roofing shingles and roofing accessories."""

    def generate_roofing(self):
        """
        Populate roofing hero shingles (tiered by brand markup) along with
        color-matched Ridge Cap and Universal rolled underlayment/starter items.
        """
        # Every brand tier carries basic 3-Tab shingles
        styles = {"3-Tab": 90.00}

        # Mid-tier and Premium brands (markup >= 1.15) unlock higher-end shingle lines
        if self.markup >= 1.15:
            styles["Architectural"] = 125.00
            styles["Executive Slate-Style"] = 210.00

        colors = ["Onyx Black", "Estate Grey", "Weathered Wood", "Brick Red", "Forest Green", "Desert Tan"]

        # 1. Generate "Hero" shingle bundles (3 bundles = 1 roofing Square)
        for style, price in styles.items():
            for color in colors:
                self.add_product("Roofing", "Hero", f"{style} Shingles", color, "Bundle", price)

        # 2. Generate roofing accessories (color-matched Ridge Cap + Universal rolled goods)
        accessories = {
            # Ridge cap color-matches the primary shingle color
            "Ridge Cap": 45.00,
            # Named "Shingle Starter" to distinguish from vinyl siding's "Starter Strip"
            "Shingle Starter": 35.00,
            # Rolled waterproof/protective membranes
            "Ice and Water Shield": 85.00,
            "Synthetic Underlayment": 110.00
        }

        for acc, price in accessories.items():
            if acc == "Ridge Cap":
                for color in colors:
                    self.add_product("Roofing", acc, acc, color, "Bundle", price)
            else:
                # Universal items match any shingle color during quote accessory resolution
                self.add_product("Roofing", acc, acc, "Universal", "Roll", price)


class SheetrockCategory(BaseCategory):
    """Generator for drywall/sheetrock panels and finishing accessories."""

    def generate_sheetrock(self):
        """
        Populate drywall board profiles (using spec/type as `sub_type`) along
        with matching screws, joint compound (mud), and universal fiberglass tape.
        """
        # 1. Generate drywall board Hero products
        # Structure: {Profile Name: (Base Price, Dimensions, Sub-Type Spec)}
        boards = {
            "Thin Profile": (14.50, "1/4-inch x 4x8", "Standard"),
            "Standard Profile": (16.00, "1/2-inch x 4x8", "Standard"),
            "Moisture Resistant": (21.00, "1/2-inch x 4x8", "Green"),
            "Fire Resistant": (24.00, "5/8-inch x 4x8", "Type X")
        }

        for sub, details in boards.items():
            price, size, sub_type = details
            self.add_product(
                category="Sheetrock",
                sub_category="Hero",
                name=f"{size} {sub}",
                sub_type=sub_type,
                unit="Sheet",
                base_price=price
            )

        # 2. Generate spec-matched and universal drywall accessories
        # Screws
        self.add_product("Sheetrock", "Screws", "1-1/4 inch Drywall Screws", "Standard", "Box", 12.00)
        self.add_product("Sheetrock", "Screws", "1-5/8 inch Drywall Screws", "Type X", "Box", 12.00)

        # Joint Compound (Mud)
        self.add_product("Sheetrock", "Mud", "All-Purpose Joint Compound", "Standard", "Bucket", 18.00)
        self.add_product("Sheetrock", "Mud", "Heavy Duty Taping Compound", "Standard", "Bucket",
                         22.00)  # Optional secondary
        self.add_product("Sheetrock", "Mud", "Moisture Resistant Mud", "Green", "Bucket", 28.00)

        # Tape (Universal across all board specs)
        self.add_product("Sheetrock", "Tape", "Fiberglass Mesh Tape", "Universal", "Roll", 7.50)


class InsulationCategory(BaseCategory):
    """Generator for thermal insulation products (keyed by R-Value) and installation accessories."""

    def generate_insulation(self):
        """
        Populate insulation Hero products across multiple R-Values along with
        Universal vapor barriers, backing fabric, and support wires.
        """
        # 1. Generate Hero insulation lines: {Material: (Base Price, Unit, [R-Values])}
        styles = {
            "Fiberglass Batt": (45.00, "Bag", ["R-13", "R-19", "R-30"]),
            "Woodfiber Batt": (65.00, "Bag", ["R-13", "R-21", "R-30"]),  # TimberHP style
            "Blowing Wool": (35.00, "Bag", ["R-38", "R-49", "R-60"]),
            "Rigid Foamboard": (32.00, "Sheet", ["R-5", "R-7.5", "R-10"])
        }

        for style, details in styles.items():
            price, unit, r_values = details
            for r in r_values:
                # Store R-Value in the flexible `sub_type` attribute
                self.add_product(
                    category="Insulation",
                    sub_category="Hero",
                    name=f"{style} Insulation",
                    sub_type=r,
                    unit=unit,
                    base_price=price
                )

        # 2. Generate Universal insulation accessories
        accessories = {
            "6-mil Poly Vapor Barrier": (95.00, "Roll"),
            "Insulation Fabric Backing": (120.00, "Roll"),
            "Insulation Support Wires": (15.00, "Box")
        }

        for acc, details in accessories.items():
            price, unit = details
            self.add_product("Insulation", acc, acc, "Universal", unit, price)


# ----- FUNCTION DEFINITIONS -----

def write_requirements():
    """
    Write default hero-to-accessory quantity multipliers to `requirements.csv`.

    These multipliers power the Standard Estimate (Mode 1) in `quotes.py` and
    accessory stock scaling in `randomize_inventory.py`.
    """
    reqs = [
        # Siding
        {"category": "Siding", "required_accessory": "Starter Strip", "quantity_multiplier": 2.0},
        {"category": "Siding", "required_accessory": "J-Channel", "quantity_multiplier": 2.0},
        {"category": "Siding", "required_accessory": "Finish Trim", "quantity_multiplier": 1.0},
        {"category": "Siding", "required_accessory": "Trim Nails (1lb)", "quantity_multiplier": 0.66},
        {"category": "Siding", "required_accessory": "Outside Corner Post", "quantity_multiplier": 0.1},
        {"category": "Siding", "required_accessory": "Inside Corner Post", "quantity_multiplier": 0.1},

        # Roofing (Multipliers based on Bundles)
        {"category": "Roofing", "required_accessory": "Ridge Cap", "quantity_multiplier": 0.25},
        {"category": "Roofing", "required_accessory": "Shingle Starter", "quantity_multiplier": 0.20},
        {"category": "Roofing", "required_accessory": "Ice and Water Shield", "quantity_multiplier": 0.15},
        {"category": "Roofing", "required_accessory": "Synthetic Underlayment", "quantity_multiplier": 0.10},

        # Sheetrock
        {"category": "Sheetrock", "required_accessory": "Screws", "quantity_multiplier": 0.03},
        {"category": "Sheetrock", "required_accessory": "Mud", "quantity_multiplier": 0.33},
        {"category": "Sheetrock", "required_accessory": "Tape", "quantity_multiplier": 0.10},

        # Insulation
        {"category": "Insulation", "required_accessory": "6-mil Poly Vapor Barrier", "quantity_multiplier": 0.05},
        {"category": "Insulation", "required_accessory": "Insulation Fabric Backing", "quantity_multiplier": 0.05},
        {"category": "Insulation", "required_accessory": "Insulation Support Wires", "quantity_multiplier": 0.10}
    ]

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(REQUIREMENTS_CSV, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=["category", "required_accessory", "quantity_multiplier"])
        writer.writeheader()
        writer.writerows(reqs)


def seed_catalog():
    """
    Generate the full synthetic building-products catalog and requirements CSVs.

    Instantiates category generators across all configured brand tiers, writes
    the resulting catalog to `data/products.csv`, and writes the default quote
    accessory multipliers to `data/requirements.csv`.
    """
    all_data = []

    # Define brand tiers and their reserved catalog ID ranges per product category
    brands = [
        {"name": "Vertex Premium", "markup": 1.40, "s_id": 100000, "r_id": 200000},
        {"name": "Summit Mid-Tier", "markup": 1.15, "s_id": 130000, "r_id": 230000},
        {"name": "EcoShield Budget", "markup": 1.00, "s_id": 160000, "r_id": 260000}
    ]

    for b in brands:
        # All brands carry Siding and Roofing lines
        siding = SidingCategory(b['name'], b['markup'], b['s_id'])
        siding.generate_siding()
        all_data.extend(siding.products)

        roofing = RoofingCategory(b['name'], b['markup'], b['r_id'])
        roofing.generate_roofing()
        all_data.extend(roofing.products)

        # EcoShield Budget exclusively carries the Sheetrock and Insulation lines
        if b['name'] == "EcoShield Budget":
            # Sheetrock (300k range)
            drywall = SheetrockCategory(b['name'], b['markup'], 300000)
            drywall.generate_sheetrock()
            all_data.extend(drywall.products)

            # Insulation (400k range)
            insul = InsulationCategory(b['name'], b['markup'], 400000)
            insul.generate_insulation()
            all_data.extend(insul.products)

    # Export generated product catalog to data/products.csv
    if all_data:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PRODUCTS_CSV, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=all_data[0].keys())
            writer.writeheader()
            writer.writerows(all_data)
        print(f"Success! {len(all_data)} products generated using Class-Based logic.")

    # Export standard quote multipliers to data/requirements.csv
    write_requirements()


# ----- EXECUTION BLOCK -----

if __name__ == "__main__":
    seed_catalog()
