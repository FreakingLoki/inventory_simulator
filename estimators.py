"""
Pluggable Category Estimator Strategy Registry.

Decouples category-specific job-site material calculations from the quoting
engine (`quotes.py`) using a Strategy + Registry pattern. Each estimator
separates interactive CLI measurement collection (`prompt_specs()`) from pure,
UI-agnostic estimation math (`estimate(specs, hero_qty=None)`), allowing new
product categories (e.g., Ceiling Tiles, Metal Roofing, Decking) to plug in
without modifying `quotes.py`.
"""

from abc import ABC, abstractmethod
import math

# --- Industry-Standard Material Coverage & Estimation Constants ---
SIDING_FACTORS = {
    "stick_length": 12.5,         # Standard linear feet per piece of trim/channel
    "window_j_ft": 13.0,          # Average linear feet of J-Channel per window opening
    "window_finish_ft": 3.0,      # Average linear feet of Finish Trim per window
    "door_j_ft": 16.5,            # Average linear feet of J-Channel per door opening
    "gable_pitch_mult": 1.25,     # Pitch multiplier converting gable base width to slope length
    "sqft_per_square": 100.0,     # 1 "Square" of siding covers 100 sq ft
    "corner_post_length": 10.0,   # Standard length (ft) of a corner post
    "avg_wall_height": 9.0,       # Assumed average wall height (ft) for corner post counts
}

ROOFING_FACTORS = {
    "bundle_per_square": 3.0,     # Standard 3 bundles of shingles per 100 sq ft square
    "ridge_cap_coverage": 30.0,   # Linear feet covered per bundle of ridge cap
    "starter_coverage": 100.0,    # Linear feet covered per roll/bundle of shingle starter
    "ice_water_sqft": 200.0,      # Square feet covered per roll of Ice & Water Shield
    "ice_water_width_ft": 3.0,    # Width (ft) of a single course of Ice & Water Shield
    "underlayment_sqft": 1000.0,  # Square feet covered per roll of synthetic underlayment
    "sqft_per_square": 100.0,     # 1 "Square" of roofing covers 100 sq ft
}

SHEETROCK_FACTORS = {
    "sqft_per_panel": 32.0,       # Standard 4x8 drywall sheet covers 32 sq ft
    "tape_coverage": 50.0,        # Sq ft of wall coverage per roll of mesh tape
    "screws_sqft_per_pound": 150, # Sq ft covered per box/pound of drywall screws
    "mud_sqft_per_pail": 600,     # Sq ft covered per bucket/pail of joint compound
}

INSULATION_FACTORS = {
    "sqft_per_bag": 50.0,         # Sq ft covered per bag of batt/loose insulation
    "sqft_per_board": 32.0,       # Sq ft covered per rigid foamboard sheet
    "sqft_per_roll": 100.0,       # Sq ft covered per roll of poly barrier or fabric backing
    "sqft_per_wire_box": 200,     # Sq ft supported per box of insulation support wires
}


class BaseEstimator(ABC):
    """
    Abstract base strategy for category-specific site-measurement estimators.

    Subclasses define `category_name`, default `factors`, interactive CLI input
    collection (`prompt_specs`), and pure material calculation (`estimate`).
    """

    category_name = ""
    factors = {}

    @abstractmethod
    def prompt_specs(self):
        """Collect job-site dimensions from the CLI and return a specs dictionary."""

    @abstractmethod
    def estimate(self, specs, hero_qty=None):
        """
        Compute required hero quantity and normalized per-hero accessory multipliers.

        Args:
            specs (dict): Job-site measurement dictionary.
            hero_qty (float | None): Optional pre-determined hero quantity.

        Returns:
            tuple[float, dict[str, float]]: `(final_hero_qty, accessory_multipliers)`.
        """


class SidingEstimator(BaseEstimator):
    """Site-specific material estimator for Siding panels and trim accessories."""

    category_name = "Siding"
    factors = SIDING_FACTORS

    def prompt_specs(self):
        print("\n--- Siding Site Details ---")
        return {
            'windows': int(input("Number of Windows: ") or 0),
            'doors': int(input("Number of Doors: ") or 0),
            'foundation_ft': float(input("Total Foundation Linear Feet: ") or 0),
            'gable_width': float(input("Total Width of Gable Bases (ft): ") or 0),
            'outside_corners': int(input("Number of Outside Corners: ") or 0),
            'inside_corners': int(input("Number of Inside Corners: ") or 0),
            'total_wall_sqft': float(input("Total Wall Square Footage: ") or 0),
        }

    def estimate(self, specs, hero_qty=None):
        f = self.factors
        final_hero_qty = hero_qty
        if final_hero_qty is None:
            final_hero_qty = math.ceil(specs.get('total_wall_sqft', 0) / f['sqft_per_square'])
        if final_hero_qty <= 0:
            print("[!] Total wall square footage must be greater than zero.")
            return 0, {}

        windows = specs.get('windows', 0)
        doors = specs.get('doors', 0)
        foundation_ft = specs.get('foundation_ft', 0)
        gable_width = specs.get('gable_width', 0)
        outside_corners = specs.get('outside_corners', 0)
        inside_corners = specs.get('inside_corners', 0)

        results = {}
        # J-Channel covers windows, doors, and sloped gable edges
        total_j_ft = (
            (windows * f['window_j_ft'])
            + (doors * f['door_j_ft'])
            + (gable_width * f['gable_pitch_mult'])
        )
        results['J-Channel'] = math.ceil(total_j_ft / f['stick_length']) / final_hero_qty

        # Finish Trim covers window sills/tops and top-of-wall perimeter
        results['Finish Trim'] = (
            math.ceil(((windows * f['window_finish_ft']) + foundation_ft) / f['stick_length'])
            / final_hero_qty
        )

        # Corner posts scale by wall height relative to standard post length
        posts = math.ceil(f['avg_wall_height'] / f['corner_post_length'])
        results['Outside Corner Post'] = (outside_corners * posts) / final_hero_qty
        results['Inside Corner Post'] = (inside_corners * posts) / final_hero_qty

        # Starter Strip runs along the foundation perimeter
        results['Starter Strip'] = math.ceil(foundation_ft / f['stick_length']) / final_hero_qty
        return final_hero_qty, results


class RoofingEstimator(BaseEstimator):
    """Site-specific material estimator for shingle Roofing packages."""

    category_name = "Roofing"
    factors = ROOFING_FACTORS

    def prompt_specs(self):
        print("\n--- Roofing Site Details ---")
        return {
            'ridges_ft': float(input("Total Linear Feet of Ridges: ") or 0),
            'eaves_ft': float(input("Total Linear Feet of Eaves: ") or 0),
            'rakes_ft': float(input("Total Linear Feet of Rakes: ") or 0),
            'valleys_ft': float(input("Total Linear Feet of Valleys: ") or 0),
            'total_sqft': float(input("Total Roof Square Footage (Deck Area): ") or 0),
        }

    def estimate(self, specs, hero_qty=None):
        f = self.factors
        total_sqft = specs.get('total_sqft', 0)
        final_hero_qty = hero_qty
        if final_hero_qty is None:
            final_hero_qty = math.ceil(
                (total_sqft / f['sqft_per_square']) * f['bundle_per_square']
            )
        if final_hero_qty <= 0:
            print("[!] Total roof square footage must be greater than zero.")
            return 0, {}

        ridges_ft = specs.get('ridges_ft', 0)
        eaves_ft = specs.get('eaves_ft', 0)
        rakes_ft = specs.get('rakes_ft', 0)
        valleys_ft = specs.get('valleys_ft', 0)

        results = {}
        results['Ridge Cap'] = math.ceil(ridges_ft / f['ridge_cap_coverage']) / final_hero_qty
        results['Shingle Starter'] = (
            math.ceil((eaves_ft + rakes_ft) / f['starter_coverage']) / final_hero_qty
        )

        # Ice & Water Shield: 2 courses (6 ft) along eaves plus 1 course (3 ft) in valleys
        total_ice_water_sqft = (eaves_ft * 6.0) + (valleys_ft * 3.0)
        results['Ice and Water Shield'] = (
            math.ceil(total_ice_water_sqft / f['ice_water_sqft']) / final_hero_qty
        )

        # Synthetic Underlayment covers the remaining roof deck not covered by Ice & Water
        remaining_area = max(0, total_sqft - total_ice_water_sqft)
        results['Synthetic Underlayment'] = (
            math.ceil(remaining_area / f['underlayment_sqft']) / final_hero_qty
        )
        return final_hero_qty, results


class SheetrockEstimator(BaseEstimator):
    """Site-specific material estimator for Sheetrock panels, screws, mud, and tape."""

    category_name = "Sheetrock"
    factors = SHEETROCK_FACTORS

    def prompt_specs(self):
        print("\n--- Sheetrock Site Details ---")
        return {'total_sqft': float(input("Total Square Feet: ") or 0)}

    def estimate(self, specs, hero_qty=None):
        f = self.factors
        total_sqft = specs.get('total_sqft', 0)
        final_hero_qty = hero_qty
        if final_hero_qty is None:
            final_hero_qty = math.ceil(total_sqft / f['sqft_per_panel'])
        if final_hero_qty <= 0:
            print("[!] Total square footage must be greater than zero.")
            return 0, {}

        return final_hero_qty, {
            'Screws': math.ceil(total_sqft / f['screws_sqft_per_pound']) / final_hero_qty,
            'Mud': math.ceil(total_sqft / f['mud_sqft_per_pail']) / final_hero_qty,
            'Tape': math.ceil(total_sqft / f['tape_coverage']) / final_hero_qty,
        }


class InsulationEstimator(BaseEstimator):
    """Site-specific material estimator for Insulation bags, vapor barrier, and support wires."""

    category_name = "Insulation"
    factors = INSULATION_FACTORS

    def prompt_specs(self):
        print("\n--- Insulation Site Details ---")
        return {'total_sqft': float(input("Total Square Feet: ") or 0)}

    def estimate(self, specs, hero_qty=None):
        f = self.factors
        total_sqft = specs.get('total_sqft', 0)
        final_hero_qty = hero_qty
        if final_hero_qty is None:
            final_hero_qty = math.ceil(total_sqft / f['sqft_per_bag'])
        if final_hero_qty <= 0:
            print("[!] Total square footage must be greater than zero.")
            return 0, {}

        return final_hero_qty, {
            '6-mil Poly Vapor Barrier': math.ceil(total_sqft / f['sqft_per_roll']) / final_hero_qty,
            'Insulation Fabric Backing': math.ceil(total_sqft / f['sqft_per_roll']) / final_hero_qty,
            'Insulation Support Wires': math.ceil(total_sqft / f['sqft_per_wire_box']) / final_hero_qty,
        }


# --- Strategy Registry ---
ESTIMATOR_REGISTRY = {}


def register_estimator(estimator):
    """
    Register a `BaseEstimator` strategy instance for its category name.

    Args:
        estimator (BaseEstimator): Instantiated estimator strategy.

    Raises:
        TypeError: If `estimator` is not a `BaseEstimator` subclass instance.
        ValueError: If `estimator.category_name` is empty.
    """
    if not isinstance(estimator, BaseEstimator):
        raise TypeError("Estimator must be an instance of BaseEstimator.")
    name = (estimator.category_name or "").strip()
    if not name:
        raise ValueError("Estimator must define a non-empty category_name.")
    ESTIMATOR_REGISTRY[name.lower()] = estimator


def get_estimator(category):
    """Look up a registered estimator by category name (case-insensitive)."""
    if not category:
        return None
    return ESTIMATOR_REGISTRY.get(str(category).strip().lower())


def has_estimator(category):
    """Return True if a site-specific estimator is registered for `category`."""
    return get_estimator(category) is not None


def list_registered_estimators():
    """Return a sorted list of category display names with registered estimators."""
    return sorted(est.category_name for est in ESTIMATOR_REGISTRY.values())


# Register built-in building-product category estimators
for _builtin in (
    SidingEstimator(),
    RoofingEstimator(),
    SheetrockEstimator(),
    InsulationEstimator(),
):
    register_estimator(_builtin)
