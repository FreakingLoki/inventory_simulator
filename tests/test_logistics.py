"""
Unit Tests for Warehouse Logistics & Stock Operations (`logistics.py`).

Covers dock receiving (`receive_po` partial/full deliveries & moving-average
freight cost), manual physical cycle-count reconciliation (including low-stock
allocation warnings), and quick stock/restock ETA lookups (`check_stock_status`).
"""

from unittest.mock import patch
import logistics
import purchasing


@patch('builtins.input', side_effect=['100001', '32', '160'])
def test_receive_po_partial_delivery(mock_input, mock_db):
    """Verify receiving a partial shipment updates on-hand/incoming counts and moving freight avg."""
    logistics.receive_po()

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    assert on_hand == 119
    assert incoming == 30
    assert avg_freight == 10.0


@patch('builtins.input', side_effect=['100001', '62', '310'])
def test_receive_po_full_delivery(mock_input, mock_db):
    """Verify a full delivery clears the incoming pipeline and resets `expected_restock_date`."""
    logistics.receive_po()

    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001")
    on_hand, incoming, restock_date = cursor.fetchone()

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    avg_freight = cursor.fetchone()[0]

    assert on_hand == 149
    assert incoming == 0
    assert restock_date is None
    assert avg_freight == 10.0


@patch('builtins.input', side_effect=['100001', '105'])
def test_cycle_count_adjustment(mock_input, mock_db):
    """Verify a manual cycle count overrides the system's recorded on-hand quantity."""
    logistics.cycle_count()

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    on_hand = cursor.fetchone()[0]

    assert on_hand == 105


@patch('builtins.input', side_effect=['100001', '0'])
def test_receive_po_zero_quantity_cancels_cleanly(mock_input, mock_db):
    """Verify receiving 0 units cancels before freight division and leaves stock/cost untouched."""
    logistics.receive_po()

    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand, quantity_incoming FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone() == (87, 62)

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 15.0


@patch('builtins.input', side_effect=['100001', '-5'])
def test_cycle_count_rejects_negative_stock(mock_input, mock_db, capsys):
    """Verify `cycle_count()` rejects negative physical counts without modifying inventory."""
    logistics.cycle_count()
    output = capsys.readouterr().out

    assert "cannot be negative" in output
    cursor = mock_db.cursor()
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 87


@patch('builtins.input', side_effect=['100001', '20'])
def test_cycle_count_warns_below_allocated(mock_input, mock_db, capsys):
    """Verify `cycle_count()` warns when physical stock drops below active soft allocations."""
    cursor = mock_db.cursor()
    cursor.execute("UPDATE inventory_status SET quantity_allocated = 30 WHERE product_id = 100001")
    mock_db.commit()

    logistics.cycle_count()
    output = capsys.readouterr().out

    assert "below currently allocated stock (30)" in output
    cursor.execute("SELECT quantity_on_hand FROM inventory_status WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 20


@patch('builtins.input', side_effect=['100001'])
def test_check_stock_status_displays_on_hand_and_eta(mock_input, mock_db, capsys):
    """Verify `check_stock_status()` uses `get_stock_level()`, `get_allocation_level()`, and `get_restock_info()`."""
    logistics.check_stock_status()
    output = capsys.readouterr().out

    assert "Product #100001 | On-Hand: 87 units" in output
    assert "Incoming Shipment: 62 units (ETA: 2030-04-28)" in output


def test_logistics_edge_paths(mock_db, capsys):
    """Verify error handling and edge cases across `logistics.py`."""
    cursor = mock_db.cursor()
    cursor.execute("""
        INSERT INTO products (product_id, brand_id, sub_category_id, product_name, sub_type, unit, unit_price)
        VALUES (100002, 1, 1, 'No Incoming Item', 'White', 'PC', 10.0)
    """)
    cursor.execute("""
        INSERT INTO inventory_status (product_id, quantity_on_hand, quantity_incoming, expected_restock_date)
        VALUES (100002, 10, 0, NULL)
    """)
    mock_db.commit()

    # receive_po: missing product, 0-incoming product, negative freight, non-numeric qty
    with patch('builtins.input', side_effect=[
        '999999',
        '100002',
        '100001', '10', '-50',
        '100001', 'abc',
    ]):
        for _ in range(4):
            logistics.receive_po()
    rec_out = capsys.readouterr().out
    assert "not found in inventory" in rec_out
    assert "No incoming stock expected" in rec_out
    assert "Freight cost cannot be negative" in rec_out
    assert "Must be a whole number" in rec_out

    # cycle_count: missing product, matching count, non-numeric count
    with patch('builtins.input', side_effect=['999999', '100001', '87', '100001', 'abc']):
        for _ in range(3):
            logistics.cycle_count()
    cc_out = capsys.readouterr().out
    assert "not found" in cc_out
    assert "Count matches system" in cc_out
    assert "Must be a whole number" in cc_out

    # check_stock_status: missing product and 0-incoming product
    with patch('builtins.input', side_effect=['999999', '100002']):
        logistics.check_stock_status()
        logistics.check_stock_status()
    stock_out = capsys.readouterr().out
    assert "not found in inventory" in stock_out
    assert "Incoming Shipment: None scheduled" in stock_out


def test_receive_po_updates_open_purchase_orders_fifo(mock_db):
    """Verify SKU receiving in `logistics.receive_po()` allocates receipts FIFO across open POs."""
    po1 = purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 20, 'unit_cost': 150.0}], '2030-05-01'
    )
    po2 = purchasing.create_purchase_order(
        1, [{'product_id': 100001, 'quantity_ordered': 30, 'unit_cost': 155.0}], '2030-05-20'
    )

    # Receive 35 units total with $175 freight ($5/unit): 20 closes PO1, 15 partially fills PO2
    with patch('builtins.input', side_effect=['100001', '35', '175']):
        logistics.receive_po()

    cursor = mock_db.cursor()
    cursor.execute(
        "SELECT quantity_on_hand, quantity_incoming, expected_restock_date FROM inventory_status WHERE product_id = 100001"
    )
    assert cursor.fetchone() == (122, 15, '2030-05-20')

    cursor.execute("SELECT avg_freight_cost FROM products WHERE product_id = 100001")
    assert cursor.fetchone()[0] == 10.0

    h1, l1 = purchasing.get_po_details(po1)
    h2, l2 = purchasing.get_po_details(po2)
    assert h1['status'] == 'RECEIVED'
    assert h1['total_freight_cost'] == 100.0
    assert l1[0]['quantity_received'] == 20
    assert h2['status'] == 'PARTIAL'
    assert h2['total_freight_cost'] == 75.0
    assert l2[0]['quantity_received'] == 15


def test_logistics_db_errors(monkeypatch, failing_db_factory, capsys):
    """Verify `sqlite3.Error` handling and connection cleanup across `logistics.py`."""
    import database

    def _run_with_failing(fn, inputs=()):
        conn = failing_db_factory()
        monkeypatch.setattr(database, 'get_connection', lambda row_factory=False: conn)
        with patch('builtins.input', side_effect=list(inputs)):
            res = fn()
        assert conn.closed is True
        return res

    assert _run_with_failing(lambda: logistics.get_stock_level(100001)) is None
    assert _run_with_failing(lambda: logistics.get_allocation_level(100001)) is None
    assert _run_with_failing(lambda: logistics.get_restock_info(100001)) is None
    _run_with_failing(logistics.receive_po, ['100001'])
    _run_with_failing(logistics.cycle_count, ['100001'])

    out = capsys.readouterr().out
    assert "Error:" in out
    assert "Database Error:" in out

