import pytest
from unittest.mock import patch
import inventory

# --- Logistics Tests ---

@patch('builtins.input', side_effect=['100001', '32', '160'])
def test_receive_po_partial_delivery(mock_input, mock_db):
    """Test receiving a partial shipment updates inventory and calculates moving freight cost."""

    # 1. Execute the function (simulating the user typing the 3 inputs above)
    inventory.receive_po()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    # 3. Assert the expected logistics outcomes
    # Mock started with 87 on-hand. 87 + 32 received = 119
    assert on_hand == 119

    # Mock started with 62 incoming. 62 - 32 received = 30 remaining on backorder
    assert incoming == 30

    # 4. Assert the financial outcome
    # Freight bill of $160 / 32 units = $5.00 freight per unit.
    # Mock started with $15.00 avg freight. New moving average: (15 + 5) / 2 = 10
    assert avg_freight == 10.0

@patch('builtins.input', side_effect=['100001', '62', '310'])
def test_receive_po_full_delivery(mock_input, mock_db):
    """Test that a full delivery clears the incoming pipeline and expected restock date."""

    # 1. Execute the function
    inventory.receive_po()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming, restock_date = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    # 3. Assert the logistics outcomes
    # Mock started with 87 on-hand. 87 + 62 received = 149
    assert on_hand == 149

    # The pipeline should be completely cleared out
    assert incoming == 0
    assert restock_date is None

    # 4. Assert the financial outcome
    # Freight bill of $310 / 62 units = $5.00 freight per unit.
    # Mock started with $15.00 avg freight. New moving average: (15 + 5) / 2 = 10
    assert avg_freight == 10.0

@patch('builtins.input', side_effect=['100001', '105'])
def test_cycle_count_adjustment(mock_input, mock_db):
    """Test that a manual cycle count correctly overrides the system's on-hand inventory."""

    # 1. Execute the cycle count
    inventory.cycle_count()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    on_hand = cursor.fetchone()[0]

    # 3. Assert the count was overridden
    # Mock started with 87 on-hand. User entered a physical count of 105.
    assert on_hand == 105


# --- CRUD Tests ---

@patch('builtins.input', side_effect=['100001'])
def test_view_product(mock_input, mock_db, capsys):
    """Test the JOIN query that pulls product details, inventory status, and sales data."""

    # 1. Execute the function (mocking the user entering ID 100001)
    inventory.view_product()

    # 2. Capture the printed terminal output
    captured = capsys.readouterr()
    output = captured.out

    # 3. Assert the static catalog details correctly joined
    assert "ITEM PROFILE: #100001 | Vertex Premium" in output
    assert "Description : Double-4 Siding (Snow White)" in output
    assert "Hierarchy   : Siding > Hero" in output
    assert "Unit/Price  : Square / $252.00" in output

    # 4. Assert the active logistics data pulled correctly
    assert "On-Hand     : 87 Squares" in output
    assert "Incoming    : 62 (ETA: 2030-04-28)" in output

    # 5. Assert the historical sales data aggregated correctly (mock DB has 0 sales for this item)
    assert "Total Sold  : 0 Squares (Lifetime)" in output


@patch('builtins.input', side_effect=['100001', 'Premium Vinyl Siding', 'Midnight Blue', 'Box'])
def test_update_product(mock_input, mock_db):
    """Test modifying a product's details successfully."""

    # 1. Execute the function (simulating the 4 prompts)
    inventory.update_product()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT product_name, sub_type, unit FROM products WHERE product_id = 100001")
    name, sub_type, unit = cursor.fetchone()

    # 3. Assert the changes successfully saved to the catalog
    assert name == 'Premium Vinyl Siding'
    assert sub_type == 'Midnight Blue'
    assert unit == 'Box'


@patch('builtins.input', side_effect=['100001'])
def test_delete_product_safeguard(mock_input, mock_db, capsys):
    """Test that a product with existing sales history cannot be deleted."""

    # 1. Setup: Inject a historical sale for product 100001 into the mock database
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale) 
        VALUES (9999, 100001, 10, 252.0, 165.0)
    """)
    mock_db.commit()

    # 2. Execute the deletion attempt (simulating the user entering ID 100001)
    inventory.delete_product()

    # 3. Capture the terminal printout
    captured = capsys.readouterr()
    output = captured.out

    # 4. Assert the safeguard warning was printed
    assert "ERROR: Cannot delete" in output
    assert "historical invoice" in output

    # 5. Assert the product data was NOT dropped from the catalog
    cursor.execute("SELECT COUNT(*) FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1

    # 6. Assert the active inventory tracking was NOT dropped
    cursor.execute("SELECT COUNT(*) FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 1

@patch('builtins.input', side_effect=['Atlas Roofing'])
def test_add_brand_new(mock_input, mock_db):
    """Test adding a completely new brand to the database."""

    # 1. Execute the function
    new_id = inventory.add_brand()

    # 2. Query the updated database state
    cursor = mock_db.cursor()
    cursor.execute("SELECT brand_name FROM brands WHERE brand_id = ?", (new_id,))

    # 3. Assert the insertion and return value
    assert new_id is not None
    assert cursor.fetchone()[0] == 'Atlas Roofing'

@patch('builtins.input', side_effect=['Vertex Premium'])
def test_add_brand_existing(mock_input, mock_db, capsys):
    """Test that attempting to add an existing brand returns the existing ID and prevents duplicates."""

    # 1. Execute the function (Vertex Premium is ID 1 in our mock_db)
    existing_id = inventory.add_brand()

    # 2. Capture terminal output
    output = capsys.readouterr().out

    # 3. Assert the database was protected and the correct ID was returned
    assert existing_id == 1
    assert "already exists" in output


@patch('builtins.input', side_effect=['Vertex Premium'])
def test_remove_brand_safeguard(mock_input, mock_db, capsys):
    """Test that a brand with active products cannot be deleted."""
    inventory.remove_brand()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Brand'])
def test_remove_brand_success(mock_input, mock_db, capsys):
    """Test successfully deleting an empty brand."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO brands (brand_name) VALUES ('Empty Brand')")
    mock_db.commit()

    inventory.remove_brand()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Siding'])
def test_remove_category_safeguard(mock_input, mock_db, capsys):
    """Test that a category with active sub-categories cannot be deleted."""
    inventory.remove_category()
    assert "Cannot delete" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Empty Category'])
def test_remove_category_success(mock_input, mock_db, capsys):
    """Test successfully deleting an empty category."""
    cursor = mock_db.cursor()
    cursor.execute("INSERT INTO categories (category_name) VALUES ('Empty Category')")
    mock_db.commit()

    inventory.remove_category()
    assert "has been removed" in capsys.readouterr().out


@patch('builtins.input', side_effect=['Roofing'])
def test_add_category_new(mock_input, mock_db):
    """Test adding a completely new category to the database."""
    new_id = inventory.add_category()

    cursor = mock_db.cursor()
    cursor.execute("SELECT category_name FROM categories WHERE category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'Roofing'


@patch('builtins.input', side_effect=['Siding'])
def test_add_category_existing(mock_input, mock_db, capsys):
    """Test that attempting to add an existing category prevents duplicates."""
    existing_id = inventory.add_category()
    output = capsys.readouterr().out

    # "Siding" is ID 1 in our conftest.py mock_db
    assert existing_id == 1
    assert "already exists" in output


# --- Sub-Category Tests ---

@patch('builtins.input', side_effect=['J-Channel'])
def test_add_sub_category_new(mock_input, mock_db):
    """Test adding a new sub-category to an existing parent category."""
    # We pass category_id 1 (Siding) into the function
    new_id = inventory.add_sub_category(1)

    cursor = mock_db.cursor()
    cursor.execute("SELECT sub_category_name FROM sub_categories WHERE sub_category_id = ?", (new_id,))

    assert new_id is not None
    assert cursor.fetchone()[0] == 'J-Channel'


@patch('builtins.input', side_effect=['Hero'])
def test_add_sub_category_existing(mock_input, mock_db, capsys):
    """Test that attempting to add an existing sub-category prevents duplicates."""
    # We pass category_id 1 (Siding) into the function, which already has a "Hero" sub-category
    existing_id = inventory.add_sub_category(1)
    output = capsys.readouterr().out

    # "Hero" is ID 1 in our conftest.py mock_db
    assert existing_id == 1
    assert "already exists" in output


@patch('builtins.input', side_effect=[
    'Vertex Premium',  # 1. Brand search
    'Siding',  # 2. Category search
    'Hero',  # 3. Sub-Category search
    'Single-7 Siding',  # 4. Product Name
    'Matte Black',  # 5. Sub-Type (Color/Style)
    'Square',  # 6. Unit of Measure
    '275.00',  # 7. Unit Price
    '50',  # 8. Initial Qty on Hand
    '20',  # 9. Incoming Qty
    '2030-05-15'  # 10. Expected Restock Date
])
def test_add_product_existing_hierarchy(mock_input, mock_db):
    """Test adding a product when the brand, category, and sub-category already exist."""

    # 1. Execute the master function
    inventory.add_product()

    # 2. Query the products catalog
    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT product_id, product_name, sub_type, unit_price FROM products WHERE product_name = 'Single-7 Siding'")
    product = cursor.fetchone()

    # 3. Assert the static catalog details saved correctly
    assert product is not None
    new_id = product[0]  # Should be 100002 based on your mock_db
    assert product[1] == 'Single-7 Siding'
    assert product[2] == 'Matte Black'
    assert product[3] == 275.0

    # 4. Query the logistics tracking table
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = ?",
        (new_id,))
    status = cursor.fetchone()

    # 5. Assert the active inventory data saved correctly
    assert status is not None
    assert status[0] == 50
    assert status[1] == 20
    assert status[2] == '2030-05-15'


@patch('builtins.input', side_effect=[
    'CertainTeed',  # 1. Brand search (fails)
    'CertainTeed',  # 2. add_brand() prompt triggered dynamically
    'Siding',  # 3. Category search (succeeds)
    'Hero',  # 4. Sub-Category search (succeeds)
    'Monogram',  # 5. Product Name
    'Pacific Blue',  # 6. Sub-Type
    'Square',  # 7. Unit of Measure
    '300.00',  # 8. Unit Price
    '100',  # 9. Initial Qty on Hand
    '0',  # 10. Incoming Qty
    ''  # 11. Expected Restock Date (Empty string for None)
])
def test_add_product_dynamic_brand(mock_input, mock_db):
    """Test adding a product that triggers the dynamic creation of a new brand."""

    # 1. Execute the master function
    inventory.add_product()

    cursor = mock_db.cursor()

    # 2. Assert the new brand was successfully created
    cursor.execute("SELECT brand_id FROM brands WHERE brand_name = 'CertainTeed'")
    brand_res = cursor.fetchone()
    assert brand_res is not None
    new_brand_id = brand_res[0]

    # 3. Assert the product was successfully created and linked to the new brand
    cursor.execute("SELECT product_name FROM products WHERE brand_id = ?", (new_brand_id,))
    assert cursor.fetchone()[0] == 'Monogram'