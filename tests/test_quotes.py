"""
Unit Tests for Precision Quoting & Accessory Calculations (`quotes.py`).

Covers quote display formatting (`display_quote`), site-specific material
estimation across all four product categories (`Siding`, `Roofing`, `Sheetrock`,
`Insulation`), all four Precision Quoting modes (`Standard`, `Site-Specific`,
`Custom`, `Skip`), available-to-promise (ATP) stock alerts, and error guards.
"""

import math
from unittest.mock import patch
import quotes


def _seed_siding_accessory(mock_db, prod_id=100002, sub_cat_id=2, sub_cat_name='J-Channel',
                           name='J-Channel', sub_type='Snow White', price=17.5,
                           on_hand=30, allocated=0, incoming=20, restock_date='2030-05-01'):
    """Seed a Siding accessory and `requirements` rulebook row in the mock database."""
    cursor = mock_db.cursor()
    cursor.executescript(f"""
        CREATE TABLE IF NOT EXISTS requirements (
            category TEXT,
            required_accessory TEXT,
            quantity_multiplier REAL
        );
        INSERT OR IGNORE INTO sub_categories (sub_category_id, category_id, sub_category_name)
        VALUES ({sub_cat_id}, 1, '{sub_cat_name}');
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price, base_cost, avg_freight_cost, units_per_pallet)
        VALUES ({prod_id}, 1, {sub_cat_id}, '{name}', '{sub_type}', 'PC', {price}, 8.0, 1.0, 50);
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_allocated, quantity_incoming, expected_restock_date)
        VALUES ({prod_id}, {on_hand}, {allocated}, {incoming}, '{restock_date}');
        INSERT OR IGNORE INTO requirements (category, required_accessory, quantity_multiplier)
        VALUES ('Siding', '{sub_cat_name}', 2.0);
    """)
    mock_db.commit()


# --- Display Tests ---

def test_display_quote_hero_only(capsys):
    """Verify `display_quote()` renders hero-only quote formatting cleanly."""
    hero = {'brand': 'Vertex Premium', 'name': 'Double-4 Siding', 'sub_type': 'Snow White', 'unit': 'Square', 'price': 252.0}
    quotes.display_quote(hero, 10, "None")
    output = capsys.readouterr().out

    assert "Main Item: Vertex Premium Double-4 Siding (Snow White)" in output
    assert "Quantity: 10 Square" in output
    assert "Subtotal: $2,520.00" in output
    assert "Grand Total:" in output
    assert "$2,520.00" in output
    assert "Suggested Add-Ons" not in output


def test_display_quote_with_accessories_and_warnings(capsys):
    """Verify `display_quote()` itemizes accessories (ceiling-rounded) and prints stock alerts."""
    hero = {'brand': 'Vertex Premium', 'name': 'Double-4 Siding', 'sub_type': 'Snow White', 'unit': 'Square', 'price': 252.0}
    accessories = [
        {'brand': 'Vertex Premium', 'name': 'J-Channel', 'price': 17.50, 'quantity_multiplier': 0.55},
    ]
    warnings = ["MAIN ITEM: Double-4 Siding - Need 10, only 5 available."]

    quotes.display_quote(hero, 5, accessories, warnings)
    output = capsys.readouterr().out

    # 5 * 0.55 = 2.75 -> ceil = 3 * $17.50 = $52.50; Grand Total = $1,260.00 + $52.50 = $1,312.50
    assert "Suggested Add-Ons" in output
    assert "qty:   3 | $     52.50" in output
    assert "1,260.00" in output
    assert "1,312.50" in output
    assert "STOCK ALERTS" in output
    assert "MAIN ITEM: Double-4 Siding" in output


# --- Site-Specific Math Tests ---

@patch('builtins.input', side_effect=['4', '2', '100', '20', '4', '2', '950'])
def test_calculate_site_specific_siding(mock_input):
    """Verify Siding site-specific estimation derives squares and all 5 trim multipliers."""
    hero_qty, mults = quotes.calculate_site_specific("Siding", None)

    assert hero_qty == 10  # ceil(950 / 100)
    # J-Channel: 4*13 + 2*16.5 + 20*1.25 = 52 + 33 + 25 = 110 ft -> ceil(110/12.5) = 9 -> 9/10 = 0.9
    assert mults['J-Channel'] == 0.9
    # Finish Trim: ceil((4*3 + 100) / 12.5) = ceil(8.96) = 9 -> 0.9
    assert mults['Finish Trim'] == 0.9
    # Corner Posts: 1 post per corner -> 4/10 and 2/10
    assert mults['Outside Corner Post'] == 0.4
    assert mults['Inside Corner Post'] == 0.2
    # Starter Strip: ceil(100 / 12.5) = 8 -> 0.8
    assert mults['Starter Strip'] == 0.8


@patch('builtins.input', side_effect=['30', '80', '60', '20', '1500'])
def test_calculate_site_specific_roofing(mock_input):
    """Verify Roofing site-specific estimation derives shingle bundles and underlayment multipliers."""
    hero_qty, mults = quotes.calculate_site_specific("Roofing", None)

    assert hero_qty == 45  # ceil((1500 / 100) * 3)
    assert mults['Ridge Cap'] == math.ceil(30 / 30.0) / 45
    assert mults['Shingle Starter'] == math.ceil((80 + 60) / 100.0) / 45
    # Ice & Water: 80*6 + 20*3 = 540 sqft -> ceil(540/200) = 3
    assert mults['Ice and Water Shield'] == 3 / 45
    # Remaining area: 1500 - 540 = 960 -> ceil(960/1000) = 1
    assert mults['Synthetic Underlayment'] == 1 / 45


@patch('builtins.input', side_effect=['0', '0', '0', '0', '0'])
def test_calculate_site_specific_roofing_zero_sqft_guard(mock_input, capsys):
    """Verify Roofing site-specific mode guards against 0 deck square footage."""
    hero_qty, mults = quotes.calculate_site_specific("Roofing", None)
    assert hero_qty == 0
    assert mults == {}
    assert "must be greater than zero" in capsys.readouterr().out


@patch('builtins.input', side_effect=['640'])
def test_calculate_site_specific_sheetrock(mock_input):
    """Verify Sheetrock site-specific estimation derives panels, screws, mud, and tape."""
    hero_qty, mults = quotes.calculate_site_specific("Sheetrock", None)

    assert hero_qty == 20  # ceil(640 / 32)
    assert mults['Screws'] == math.ceil(640 / 150) / 20
    assert mults['Mud'] == math.ceil(640 / 600) / 20
    assert mults['Tape'] == math.ceil(640 / 50) / 20


@patch('builtins.input', side_effect=['0'])
def test_calculate_site_specific_sheetrock_zero_guard(mock_input, capsys):
    """Verify Sheetrock site-specific mode guards against 0 square footage."""
    hero_qty, mults = quotes.calculate_site_specific("Sheetrock", None)
    assert hero_qty == 0
    assert mults == {}
    assert "must be greater than zero" in capsys.readouterr().out


@patch('builtins.input', side_effect=['500'])
def test_calculate_site_specific_insulation(mock_input):
    """Verify Insulation site-specific estimation derives bags and accessory multipliers."""
    hero_qty, mults = quotes.calculate_site_specific("Insulation", None)

    assert hero_qty == 10  # ceil(500 / 50)
    assert mults['6-mil Poly Vapor Barrier'] == 5 / 10
    assert mults['Insulation Fabric Backing'] == 5 / 10
    assert mults['Insulation Support Wires'] == 3 / 10


@patch('builtins.input', side_effect=['0'])
def test_calculate_site_specific_insulation_zero_guard(mock_input, capsys):
    """Verify Insulation site-specific mode guards against 0 square footage."""
    hero_qty, mults = quotes.calculate_site_specific("Insulation", None)
    assert hero_qty == 0
    assert mults == {}
    assert "must be greater than zero" in capsys.readouterr().out


@patch('builtins.input', side_effect=['0', '0', '0', '0', '0', '0', '0'])
def test_calculate_site_specific_zero_sqft_guard(mock_input, capsys):
    """Verify entering 0 wall square footage returns (0, {}) instead of raising ZeroDivisionError."""
    hero_qty, multipliers = quotes.calculate_site_specific("Siding", None)
    output = capsys.readouterr().out

    assert hero_qty == 0
    assert multipliers == {}
    assert "must be greater than zero" in output


# --- generate_quote() Mode & ATP Alert Tests ---

@patch('builtins.input', side_effect=['9'])
def test_generate_quote_invalid_mode_returns_none(mock_input, mock_db, capsys):
    """Verify selecting an out-of-range calculation mode returns None with an error message."""
    result = quotes.generate_quote(100001)
    output = capsys.readouterr().out

    assert result is None
    assert "Invalid calculation mode" in output


def test_generate_quote_product_not_found(mock_db, capsys):
    """Verify `generate_quote()` returns None when Product ID does not exist."""
    assert quotes.generate_quote(999999) is None
    assert "not found" in capsys.readouterr().out


@patch('builtins.input', side_effect=['4', '95'])
def test_generate_quote_mode4_skip_with_atp_warning(mock_input, mock_db):
    """Verify Mode 4 (Skip) quotes hero-only and flags ATP shortage including allocated stock."""
    cursor = mock_db.cursor()
    cursor.execute("UPDATE inventory_status SET quantity_allocated = 10 WHERE product_id = 100001")
    mock_db.commit()

    # 87 on hand - 10 allocated = 77 available; requesting 95 triggers warning with ETA
    result = quotes.generate_quote(100001)

    assert result is not None
    assert result['quantity'] == 95.0
    assert result['accessories'] == "None"
    assert len(result['warnings']) == 1
    assert "only 77 available (87 on hand, 10 allocated)" in result['warnings'][0]
    assert "62 arriving 2030-04-28" in result['warnings'][0]


@patch('builtins.input', side_effect=['1', '20'])
def test_generate_quote_mode1_standard_with_accessory_alert(mock_input, mock_db):
    """Verify Mode 1 (Standard) resolves category-matched accessories and ATP shortage warnings."""
    _seed_siding_accessory(mock_db, on_hand=30, allocated=5, incoming=20, restock_date='2030-05-01')

    # Hero: 20 <= 87 OK; J-Channel: 20 * 2.0 = 40 needed > 25 available (30 - 5) -> alert
    result = quotes.generate_quote(100001)

    assert result is not None
    assert result['quantity'] == 20.0
    assert len(result['accessories']) == 1
    assert result['accessories'][0]['sub_category'] == 'J-Channel'
    assert result['accessories'][0]['quantity_multiplier'] == 2.0
    assert len(result['warnings']) == 1
    assert "ACCESSORY: J-Channel - Need 40, only 25 available (30 on hand, 5 allocated)" in result['warnings'][0]
    assert "20 arriving 2030-05-01" in result['warnings'][0]


@patch('builtins.input', side_effect=['2', '4', '2', '100', '20', '4', '2', '950'])
def test_generate_quote_mode2_site_specific(mock_input, mock_db):
    """Verify Mode 2 (Site-Specific) derives hero qty and attaches positive-multiplier accessories."""
    _seed_siding_accessory(mock_db, on_hand=50, allocated=0, incoming=0)

    result = quotes.generate_quote(100001)

    assert result is not None
    assert result['quantity'] == 10
    assert len(result['accessories']) == 1
    assert result['accessories'][0]['quantity_multiplier'] == 0.9
    assert result['warnings'] == []


@patch('builtins.input', side_effect=['2', '0', '0', '0', '0', '0', '0', '0'])
def test_generate_quote_mode2_zero_sqft_returns_none(mock_input, mock_db):
    """Verify Mode 2 aborts cleanly when site specs yield 0 hero units."""
    assert quotes.generate_quote(100001) is None


@patch('builtins.input', side_effect=['3', '10', '25'])
def test_generate_quote_mode3_custom(mock_input, mock_db):
    """Verify Mode 3 (Custom) normalizes manual accessory counts into per-hero multipliers."""
    _seed_siding_accessory(mock_db, on_hand=50, allocated=0, incoming=0)

    result = quotes.generate_quote(100001)

    assert result is not None
    assert result['quantity'] == 10.0
    assert len(result['accessories']) == 1
    assert result['accessories'][0]['quantity_multiplier'] == 2.5  # 25 / 10


@patch('builtins.input', side_effect=['not-a-number'])
def test_generate_quote_invalid_numeric_input(mock_input, mock_db, capsys):
    """Verify non-numeric input during quote generation is caught cleanly and returns None."""
    assert quotes.generate_quote(100001) is None
    assert "Invalid input" in capsys.readouterr().out


def test_generate_quote_optional_color_matching_contrasting_trim(mock_db, capsys):
    """Verify `rules` table enables contrasting trim selection when color_matching_type is 'Optional'."""
    cursor = mock_db.cursor()
    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS rules (
            category TEXT,
            color_matching_type TEXT
        );
        INSERT INTO rules (category, color_matching_type)
        VALUES ('Siding', 'Optional'), ('Roofing', 'Required');
    """)
    mock_db.commit()

    # Seed matching Snow White trim and contrasting Midnight Blue trim
    _seed_siding_accessory(mock_db, prod_id=100002, sub_cat_id=2, sub_cat_name='J-Channel',
                           name='J-Channel', sub_type='Snow White', on_hand=50, incoming=0)
    _seed_siding_accessory(mock_db, prod_id=100003, sub_cat_id=2, sub_cat_name='J-Channel',
                           name='J-Channel', sub_type='Midnight Blue', on_hand=50, incoming=0)

    # 1. Verify get_color_matching_rule returns 'Required' for Roofing and 'Optional' for Siding
    mock_db.row_factory = None
    import sqlite3
    conn = sqlite3.connect('wms_normalized.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    assert quotes.get_color_matching_rule(c, 'Siding') == 'Optional'
    assert quotes.get_color_matching_rule(c, 'Roofing') == 'Required'
    conn.close()

    # 2. Choosing contrasting trim ('n' -> option 1 = Midnight Blue) returns Midnight Blue J-Channel
    with patch('builtins.input', side_effect=['1', 'n', '1', '10']):
        result = quotes.generate_quote(100001)
    assert result is not None
    assert len(result['accessories']) == 1
    assert result['accessories'][0]['sub_type'] == 'Midnight Blue'

    # 3. Pressing Enter (default 'y') keeps hero-matched Snow White trim
    with patch('builtins.input', side_effect=['1', '', '10']):
        matched = quotes.generate_quote(100001)
    assert matched['accessories'][0]['sub_type'] == 'Snow White'


def test_kit_rules_crud_display_and_menu(mock_db, capsys):
    """Verify persistent SQLite Kit/BOM CRUD helpers, validation guards, display, and menu routing."""
    # Validation guards
    assert quotes.upsert_kit_rule('', 'J-Channel', 1.0) is False
    assert quotes.upsert_kit_rule('Ceiling Tiles', 'Grid Kit', 0) is False
    assert quotes.upsert_kit_rule('Ceiling Tiles', 'Grid Kit', 'bad') is False
    assert quotes.set_category_matching_rule('', 'Optional') is False
    assert quotes.set_category_matching_rule('Ceiling Tiles', 'InvalidPolicy') is False

    # Insert, update (case-insensitive), query, and display
    assert quotes.upsert_kit_rule('Ceiling Tiles', 'Grid Kit', 0.5) is True
    assert quotes.upsert_kit_rule('ceiling tiles', 'grid kit', 0.75) is True
    assert quotes.set_category_matching_rule('Ceiling Tiles', 'ignore') is True
    assert quotes.set_category_matching_rule('Ceiling Tiles', 'optional') is True

    kits, rules = quotes.get_category_kit_rules('ceiling tiles')
    assert len(kits) == 1
    assert kits[0]['quantity_multiplier'] == 0.75
    assert rules == {'Ceiling Tiles': 'Optional'}

    quotes.display_kit_rules()
    out = capsys.readouterr().out
    assert "Ceiling Tiles" in out
    assert "Grid Kit" in out
    assert "Registered" in out
    assert "None (BOM/Custom)" in out

    # Delete existing and missing rules
    assert quotes.delete_kit_rule('Ceiling Tiles', 'Grid Kit') is True
    assert quotes.delete_kit_rule('Ceiling Tiles', 'Grid Kit') is False

    # Interactive submenu flows (view, upsert, delete, matching rule, invalid, return)
    menu_inputs = [
        '01',
        '02', 'Decking', 'Hidden Fasteners', '2.5',
        '04', 'Decking', 'Ignore',
        '03', 'Decking', 'Hidden Fasteners',
        '03', 'Decking', 'Missing Item',
        'bad', '99',
    ]
    with patch('builtins.input', side_effect=menu_inputs):
        quotes.manage_kit_rules_menu()
    menu_out = capsys.readouterr().out
    assert "Kit rule saved" in menu_out
    assert "Matching policy for 'Decking' set to 'Ignore'" in menu_out
    assert "Removed kit rule" in menu_out
    assert "not found" in menu_out
    assert "Invalid selection" in menu_out


def test_cart_helpers_merge_warnings_and_display(mock_db, capsys):
    """Verify cart helpers fetch SKUs, merge duplicates, compute totals/ATP alerts, and display cleanly."""
    _seed_siding_accessory(mock_db, prod_id=100002, on_hand=15, allocated=5, incoming=10, restock_date='2030-05-01')

    cart = quotes.create_empty_cart()
    quotes.display_cart(cart)
    assert "Cart is empty" in capsys.readouterr().out

    hero = quotes.fetch_product_for_cart(100001)
    acc = quotes.fetch_product_for_cart(100002)
    assert quotes.fetch_product_for_cart(999999) is None

    # Invalid quantity guards
    assert quotes.add_line_to_cart(cart, hero, 0) is False
    assert quotes.add_line_to_cart(cart, hero, True) is False
    assert quotes.add_line_to_cart(cart, None, 2) is False

    # Add standalone accessory, then merge a package containing the same SKU
    assert quotes.add_line_to_cart(cart, acc, 5, package_label="Standalone") is True
    pkg = {
        'hero': hero,
        'quantity': 4,
        'accessories': [dict(acc, quantity_multiplier=2.0)],  # 8 units
    }
    assert quotes.add_package_to_cart(cart, pkg) == 2

    # #100002 merged: 5 + 8 = 13 > 10 available (15 - 5) -> ATP alert triggered!
    assert len(cart['items']) == 2
    merged_acc = next(i for i in cart['items'] if i['id'] == 100002)
    assert merged_acc['quantity'] == 13.0
    assert "Standalone" in merged_acc['package_label']
    assert "Double-4 Siding Package" in merged_acc['package_label']
    assert len(cart['warnings']) == 1
    assert "Need 13, only 10 available" in cart['warnings'][0]
    assert "10 arriving 2030-05-01" in cart['warnings'][0]

    # Total: 4 * 252.0 + 13 * 17.5 = 1008.0 + 227.5 = 1235.5
    assert quotes.calculate_cart_total(cart) == 1235.5

    quotes.display_cart(cart)
    out = capsys.readouterr().out
    assert "1,235.50" in out
    assert "STOCK ALERTS" in out


def test_quotes_extra_edge_branches(mock_db, capsys):
    """Verify empty filtered kit rules, non-numeric cart qty, and contrasting-color fallback."""
    # 1. Empty filtered display_kit_rules()
    quotes.display_kit_rules(category='NoSuchCategory')
    out = capsys.readouterr().out
    assert "No kit accessory ratio rules configured." in out
    assert "No category rules configured." in out

    # 2. Non-numeric add_line_to_cart() quantity
    cart = quotes.create_empty_cart()
    hero = quotes.fetch_product_for_cart(100001)
    assert quotes.add_line_to_cart(cart, hero, 'abc') is False
    assert "Quantity must be a positive number." in capsys.readouterr().out

    # 3. Contrasting-color selection fallback when user enters non-numeric choice
    cursor = mock_db.cursor()
    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS rules (
            category TEXT,
            color_matching_type TEXT
        );
        INSERT INTO rules (category, color_matching_type) VALUES ('Siding', 'Optional');
    """)
    mock_db.commit()
    _seed_siding_accessory(mock_db, prod_id=100002, sub_cat_id=2, sub_cat_name='J-Channel',
                           name='J-Channel', sub_type='Midnight Blue', on_hand=50, incoming=0)

    with patch('builtins.input', side_effect=['1', 'n', 'bad_choice', '10']):
        result = quotes.generate_quote(100001)
    assert result is not None
    assert "Defaulting to hero color (Snow White)" in capsys.readouterr().out


def test_quotes_db_error_rollbacks(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` triggers rollback and safe defaults across `quotes.py`."""
    import database

    def _run_with_failing(fn):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        res = fn()
        assert conn.closed is True
        return res, conn

    res, _ = _run_with_failing(lambda: quotes.generate_quote(100001))
    assert res is None

    res, _ = _run_with_failing(lambda: quotes.get_category_kit_rules())
    assert res == ([], {})

    res, c_up = _run_with_failing(lambda: quotes.upsert_kit_rule('Siding', 'J-Channel', 1.5))
    assert res is False
    assert c_up.rollback_calls == 1

    res, c_del = _run_with_failing(lambda: quotes.delete_kit_rule('Siding', 'J-Channel'))
    assert res is False
    assert c_del.rollback_calls == 1

    res, c_set = _run_with_failing(lambda: quotes.set_category_matching_rule('Siding', 'Optional'))
    assert res is False
    assert c_set.rollback_calls == 1

    res, _ = _run_with_failing(lambda: quotes.fetch_product_for_cart(100001))
    assert res is None

    assert "Database Error" in capsys.readouterr().out



