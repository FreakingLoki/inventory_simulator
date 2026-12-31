"""
Integration Tests for the FastAPI REST API & SPA Frontend (`web/`).

Exercises token authentication, RBAC role guards (`401`/`403`/`200`),
server-side blind count masking, CSV streaming exports, SPA delivery, and
end-to-end API workflows across all 10 WMS domains using `TestClient` against
the isolated in-memory `mock_db`.
"""

import time
from fastapi.testclient import TestClient
import auth
from web.app import app
from web import auth_tokens


def _auth_headers(client, username, password):
    resp = client.post('/api/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    token = resp.json()['access_token']
    return {'Authorization': f'Bearer {token}'}, resp.json()


def test_health_spa_and_token_auth_guards(mock_db):
    """Verify public health/SPA endpoints and strict 401 token validation."""
    auth.ensure_default_admin()
    client = TestClient(app)

    # Public endpoints
    health = client.get('/api/health')
    assert health.status_code == 200
    assert health.json()['status'] == 'ok'

    spa = client.get('/')
    assert spa.status_code == 200
    assert 'WMS Simulator' in spa.text

    # Unauthenticated & malformed tokens rejected with 401
    assert client.get('/api/auth/me').status_code == 401
    assert client.get('/api/auth/me', headers={'Authorization': 'Bearer badtoken'}).status_code == 401
    assert client.get('/api/auth/me', headers={'Authorization': 'Bearer a.b'}).status_code == 401

    # Expired token rejected
    admin = auth.authenticate_user('admin', auth.DEFAULT_ADMIN_PASSWORD)
    expired = auth_tokens.create_access_token(admin, ttl_seconds=-10)
    assert client.get('/api/auth/me', headers={'Authorization': f'Bearer {expired}'}).status_code == 401

    # Bad login returns 401
    assert client.post('/api/auth/login', json={'username': 'admin', 'password': 'wrong'}).status_code == 401

    # Valid login + /api/auth/me
    headers, login_data = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)
    assert login_data['user']['role'] == 'ADMIN'
    assert 'password_hash' not in login_data['user']
    me = client.get('/api/auth/me', headers=headers)
    assert me.status_code == 200
    assert me.json()['user']['username'] == 'admin'


def test_rbac_role_scoping_and_deactivated_token_invalidation(mock_db):
    """Verify SALES role stays scoped (403 on restricted APIs) and disabling invalidates live tokens."""
    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    # Admin creates a SALES account
    r = client.post('/api/users', headers=admin_hdr, json={
        'username': 'sales1', 'full_name': 'Sam Sales', 'role': 'SALES', 'password': 'password1'
    })
    assert r.status_code == 201
    sales_hdr, _ = _auth_headers(client, 'sales1', 'password1')

    # SALES can view catalog, see ONLY self in /api/users, and is blocked from analytics, purchasing, and user creation
    assert client.get('/api/catalog/products', headers=sales_hdr).status_code == 200
    assert client.get('/api/analytics/executive', headers=sales_hdr).status_code == 403
    assert client.get('/api/purchasing/pos', headers=sales_hdr).status_code == 403
    sales_users_resp = client.get('/api/users', headers=sales_hdr)
    assert sales_users_resp.status_code == 200
    assert [u['username'] for u in sales_users_resp.json()['users']] == ['sales1']
    assert client.post('/api/users', headers=sales_hdr, json={
        'username': 'x', 'full_name': 'X', 'role': 'SALES', 'password': 'password1'
    }).status_code == 403
    assert client.post('/api/catalog/brands', headers=sales_hdr, json={'brand_name': 'No'}).status_code == 403

    # Deactivating sales1 immediately invalidates their existing bearer token
    assert client.patch('/api/users/sales1/active', headers=admin_hdr, json={'is_active': False}).status_code == 200
    assert client.get('/api/auth/me', headers=sales_hdr).status_code == 401

    # Last active ADMIN cannot be demoted or disabled
    assert client.patch('/api/users/admin/role', headers=admin_hdr, json={'role': 'SALES'}).status_code == 400
    assert client.patch('/api/users/admin/active', headers=admin_hdr, json={'is_active': False}).status_code == 400


def test_end_to_end_api_workflows_and_blind_audit_masking(mock_db):
    """Exercise full REST CRUD across catalog, quotes, orders, fulfillment, customers, purchasing, warehouse, auditing, and analytics."""
    auth.ensure_default_admin()
    client = TestClient(app)
    hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    # 1. Catalog, Hierarchy & Kit Rules
    hier = client.get('/api/catalog/hierarchy', headers=hdr).json()
    assert len(hier['brands']) == 1
    b_id = client.post('/api/catalog/brands', headers=hdr, json={'brand_name': 'Apex API'}).json()['id']
    c_id = client.post('/api/catalog/categories', headers=hdr, json={'category_name': 'Roofing'}).json()['id']
    sc_id = client.post('/api/catalog/sub-categories', headers=hdr, json={'category_id': c_id, 'sub_category_name': 'Hero'}).json()['id']

    new_prod = client.post('/api/catalog/products', headers=hdr, json={
        'brand_id': b_id, 'sub_category_id': sc_id, 'product_name': 'API Shingle',
        'sub_type': 'Slate', 'unit': 'Bundle', 'unit_price': 45.0, 'base_cost': 25.0,
        'qty_on_hand': 10, 'units_per_pallet': 20,
    })
    assert new_prod.status_code == 201
    pid = new_prod.json()['product_id']
    assert client.get(f'/api/catalog/products/{pid}', headers=hdr).status_code == 200
    assert client.put(f'/api/catalog/products/{pid}', headers=hdr, json={'product_name': 'API Shingle Pro'}).status_code == 200
    assert client.patch(f'/api/catalog/products/{pid}/pricing', headers=hdr, json={'unit_price': 50.0, 'base_cost': 28.0}).status_code == 200

    assert client.post('/api/catalog/kit-rules', headers=hdr, json={
        'category': 'Roofing', 'required_accessory': 'Ridge Cap', 'quantity_multiplier': 0.25
    }).status_code == 200
    assert client.put('/api/catalog/matching-rules', headers=hdr, json={
        'category': 'Roofing', 'color_matching_type': 'Required'
    }).status_code == 200
    assert len(client.get('/api/catalog/kit-rules?category=Roofing', headers=hdr).json()['kit_rules']) == 1
    assert client.request('DELETE', '/api/catalog/kit-rules', headers=hdr, json={
        'category': 'Roofing', 'required_accessory': 'Ridge Cap'
    }).status_code == 200

    # 2. Warehouse Bins & Putaway
    bin_resp = client.post('/api/warehouse/locations', headers=hdr, json={
        'building': 'MAIN', 'floor': 'FL1', 'room': 'DRY', 'aisle': 'A', 'rack': '1', 'level': 'L1',
        'location_type': 'Pick', 'pallet_capacity': 2,
    })
    assert bin_resp.status_code == 201
    barcode = bin_resp.json()['barcode']
    assert client.put(f'/api/warehouse/locations/{barcode}', headers=hdr, json={'pallet_capacity': 3}).status_code == 200
    assert client.post('/api/warehouse/putaway', headers=hdr, json={
        'product_id': pid, 'barcode': barcode, 'is_primary_pick': True
    }).status_code == 200
    assert client.get(f'/api/warehouse/locations/{barcode}', headers=hdr).json()['assigned_products'][0]['max_unit_capacity'] == 60
    assert len(client.get('/api/warehouse/locations?filter_mode=occupied', headers=hdr).json()) == 1

    # 3. Customers & Quotes / Orders (including 409 push-date gate)
    cust = client.post('/api/customers', headers=hdr, json={'customer_name': 'API Builders', 'credit_limit': 50000.0})
    assert cust.status_code == 201
    acct = cust.json()['customer']['account_number']

    assert client.get('/api/quotes/estimators', headers=hdr).status_code == 200
    assert client.get('/api/quotes/products/100001/colors', headers=hdr).status_code == 200
    pkg = client.post('/api/quotes/package', headers=hdr, json={'product_id': 100001, 'mode': 4, 'hero_qty': 5})
    assert pkg.status_code == 200 and pkg.json()['total'] == 1260.0

    feas = client.post('/api/quotes/feasibility', headers=hdr, json={'items': [{'product_id': 100001, 'quantity': 100}]})
    assert feas.status_code == 200 and feas.json()['status'] == 'DELAY REQUIRED'

    blocked = client.post('/api/orders', headers=hdr, json={
        'items': [{'product_id': 100001, 'quantity': 100}], 'account_number': acct, 'allow_push_date': False
    })
    assert blocked.status_code == 409

    placed = client.post('/api/orders', headers=hdr, json={
        'items': [{'product_id': pid, 'quantity': 4}], 'account_number': acct
    })
    assert placed.status_code == 201
    inv_num = placed.json()['invoice_number']
    assert client.get(f'/api/orders/{inv_num}', headers=hdr).json()['header']['created_by'] == 'admin'

    # 4. Fulfillment (pick ticket, ship) + Cancel flow
    assert len(client.get('/api/fulfillment/open', headers=hdr).json()) == 1
    pt = client.get(f'/api/fulfillment/{inv_num}/pick-ticket', headers=hdr)
    assert pt.status_code == 200 and pt.json()['lines'][0]['barcode'] == barcode
    assert client.post(f'/api/fulfillment/{inv_num}/ship', headers=hdr).status_code == 200

    # Payment & Credit limit
    assert client.post(f'/api/customers/{acct}/payments', headers=hdr, json={'payment_amount': 50.0}).status_code == 200
    assert len(client.get(f'/api/customers/{acct}/payments', headers=hdr).json()) == 1
    assert client.patch(f'/api/customers/{acct}/credit-limit', headers=hdr, json={'credit_limit': 60000.0}).status_code == 200

    # 5. Purchasing & Logistics
    assert client.patch(f'/api/purchasing/reorder-point/{pid}', headers=hdr, json={'reorder_point': 30}).status_code == 200
    assert len(client.get('/api/purchasing/low-stock', headers=hdr).json()) == 1
    auto_po = client.post('/api/purchasing/auto-replenish', headers=hdr, json={'lead_days': 10})
    assert auto_po.status_code == 201
    po_num = auto_po.json()['po_numbers'][0]
    assert client.get(f'/api/purchasing/pos/{po_num}', headers=hdr).status_code == 200
    assert client.post(f'/api/purchasing/pos/{po_num}/receive', headers=hdr, json={
        'lines': [{'product_id': pid, 'quantity': 5}], 'freight_bill': 25.0
    }).status_code == 200
    assert client.get(f'/api/logistics/stock/{pid}', headers=hdr).json()['quantity_on_hand'] == 11
    # Mandatory reason required when stock count changes
    assert client.post(f'/api/logistics/cycle-count/{pid}', headers=hdr, json={'new_stock': 12}).status_code == 400
    assert client.post(f'/api/logistics/cycle-count/{pid}', headers=hdr, json={
        'new_stock': 12, 'reason': 'Floor recount adjustment',
    }).status_code == 200

    # 6. Auditing & Blind Count HTTP Masking (MUST NOT leak live_on_hand/expected_qty!)
    bk = client.post('/api/auditing/books', headers=hdr, json={'strategy': 'ZONE', 'building': 'MAIN', 'aisle': 'A', 'blind_mode': True})
    assert bk.status_code == 201
    book_id = bk.json()['book_id']
    blind_view = client.get(f'/api/auditing/books/{book_id}', headers=hdr).json()
    assert blind_view['lines'][0]['live_on_hand'] is None
    assert blind_view['lines'][0]['expected_qty'] is None

    submitted = client.post(f'/api/auditing/books/{book_id}/counts', headers=hdr, json={
        'counts': [{'product_id': pid, 'counted_qty': 12}]
    })
    assert submitted.status_code == 200 and submitted.json()['status'] == 'COMPLETED'
    assert client.get('/api/auditing/summary', headers=hdr).json()['completed_books'] == 1
    assert len(client.get('/api/auditing/transactions', headers=hdr).json()) >= 1

    # 7. Analytics & CSV streaming export
    assert client.get('/api/analytics/executive', headers=hdr).json()['total_revenue'] == 200.0
    assert len(client.get('/api/analytics/margins/category', headers=hdr).json()) == 1
    assert len(client.get('/api/analytics/monthly-trend', headers=hdr).json()) == 1
    assert client.get('/api/analytics/valuation', headers=hdr).status_code == 200
    assert client.get('/api/analytics/ar', headers=hdr).status_code == 200
    assert client.get('/api/analytics/purchasing-audit', headers=hdr).status_code == 200
    csv_resp = client.get('/api/analytics/export/margin_category', headers=hdr)
    assert csv_resp.status_code == 200
    assert 'text/csv' in csv_resp.headers['content-type']
    assert 'Roofing' in csv_resp.text
    assert client.get('/api/analytics/export/unknown', headers=hdr).status_code == 404

    # 8. Cleanup putaway & verify user password reset works
    assert client.request('DELETE', '/api/warehouse/putaway', headers=hdr, json={
        'product_id': pid, 'barcode': barcode
    }).status_code == 200
    assert client.delete(f'/api/warehouse/locations/{barcode}', headers=hdr).status_code == 200
    assert client.patch('/api/users/admin/password', headers=hdr, json={'new_password': 'newPassword99'}).status_code == 200
    assert auth.authenticate_user('admin', 'newPassword99') is not None


def test_manager_rbac_department_kpis_passwords_uom_and_capacity(mock_db):
    """Verify manager hierarchy, department KPI isolation, password scoping, UOM rules, and >100% capacity warning."""
    import analytics
    import quotes
    import warehouse
    from seeding import seed_demo_activity

    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    # Create department managers & staff
    for uname, fname, role in [
        ('smgr', 'Sales Mgr', 'SALES_MANAGER'),
        ('srep', 'Sales Rep', 'SALES'),
        ('imgr', 'Inv Mgr', 'INVENTORY_MANAGER'),
        ('istaff', 'Inv Staff', 'INVENTORY_CONTROL'),
        ('fmgr', 'Fin Mgr', 'FINANCE_MANAGER'),
        ('wmgr', 'WH Mgr', 'FULFILLMENT_MANAGER'),
    ]:
        r = client.post('/api/users', headers=admin_hdr, json={
            'username': uname, 'full_name': fname, 'role': role, 'password': 'password1',
        })
        assert r.status_code == 201

    smgr_hdr, _ = _auth_headers(client, 'smgr', 'password1')
    imgr_hdr, _ = _auth_headers(client, 'imgr', 'password1')
    istaff_hdr, _ = _auth_headers(client, 'istaff', 'password1')
    fmgr_hdr, _ = _auth_headers(client, 'fmgr', 'password1')
    wmgr_hdr, _ = _auth_headers(client, 'wmgr', 'password1')
    srep_hdr, _ = _auth_headers(client, 'srep', 'password1')

    # Department KPI isolation
    assert client.get('/api/orders/kpis?period=yoy', headers=smgr_hdr).status_code == 200
    assert client.get('/api/auditing/summary?period=monthly', headers=smgr_hdr).status_code == 403
    assert client.get('/api/customers/kpis?period=quarterly', headers=smgr_hdr).status_code == 403
    assert client.get('/api/auditing/summary?period=weekly', headers=imgr_hdr).status_code == 200
    assert client.get('/api/warehouse/capacity', headers=imgr_hdr).status_code == 200
    assert client.get('/api/warehouse/capacity', headers=wmgr_hdr).status_code == 200
    assert client.get('/api/customers/kpis?period=daily', headers=imgr_hdr).status_code == 403
    assert client.get('/api/customers/kpis?period=fiscal_year', headers=fmgr_hdr).status_code == 200
    assert client.get('/api/analytics/executive?period=yoy', headers=fmgr_hdr).status_code == 200
    assert client.get('/api/auditing/summary', headers=istaff_hdr).status_code == 403

    # Pricing restricted to managers + ADMIN
    assert client.patch('/api/catalog/products/100001/pricing', headers=istaff_hdr, json={'unit_price': 999.0}).status_code == 403
    assert client.patch('/api/catalog/products/100001/pricing', headers=smgr_hdr, json={'unit_price': 260.0}).status_code == 200

    # Team visibility & password reset boundaries
    smgr_visible = {u['username'] for u in client.get('/api/users?role=ALL&status_filter=active', headers=smgr_hdr).json()['users']}
    assert smgr_visible == {'smgr', 'srep'}
    assert client.patch('/api/users/srep/password', headers=smgr_hdr, json={'new_password': 'resetPass1'}).status_code == 200
    assert client.patch('/api/users/istaff/password', headers=smgr_hdr, json={'new_password': 'hackPass1'}).status_code == 403

    # Self-service password change requires valid current password
    assert client.post('/api/auth/change-password', headers=srep_hdr, json={
        'current_password': 'wrong', 'new_password': 'selfPass1',
    }).status_code == 400
    srep_hdr2, _ = _auth_headers(client, 'srep', 'resetPass1')
    assert client.post('/api/auth/change-password', headers=srep_hdr2, json={
        'current_password': 'resetPass1', 'new_password': 'selfPass1',
    }).status_code == 200
    assert auth.authenticate_user('srep', 'selfPass1') is not None

    # All period resolvers
    for per in ('all', 'daily', 'weekly', 'monthly', 'quarterly', 'fiscal_year', 'yoy'):
        win = analytics.resolve_period_window(per, as_of_date='2026-12-27')
        assert len(win) == 4

    # Dynamic UOM rules (Carton-only items flag Piece disallowed)
    tile_opts = quotes.get_product_uom_options({
        'unit': 'Carton', 'category_name': 'Fasteners', 'units_per_pallet': 24, 'allowed_units': 'Carton',
    })
    assert next(o for o in tile_opts if o['unit'] == 'Carton')['allowed'] is True
    assert next(o for o in tile_opts if o['unit'] == 'Piece')['allowed'] is False

    # Mode 3 compatible accessories endpoint
    assert client.get('/api/quotes/products/100001/accessories', headers=smgr_hdr).status_code == 200

    # Warehouse capacity horizon filters ('day', 'week', 'month', 'all') + invalid guard + >100% overflow
    warehouse.create_location('MAIN', 'FL1', 'DRY', 'A', '1', 'L1', 'Pick', 2)
    warehouse.assign_product_to_location(100001, 'MAIN-FL1-DRY-A-1-L1', is_primary_pick=True)
    for hz in ('day', 'week', 'month', 'all'):
        hz_resp = client.get(f'/api/warehouse/capacity?horizon={hz}', headers=wmgr_hdr)
        assert hz_resp.status_code == 200
        assert hz_resp.json()['horizon'] == hz
    assert client.get('/api/warehouse/capacity?horizon=century', headers=wmgr_hdr).status_code == 400
    cap = client.get('/api/warehouse/capacity?horizon=all', headers=wmgr_hdr).json()
    assert cap['total_bins'] == 1
    assert cap['over_bin_capacity'] is True
    assert cap['projected_bin_occupancy_pct'] > 100
    assert len(client.get('/api/warehouse/locations?search=100001', headers=wmgr_hdr).json()) == 1

    # Demo activity seeder runs cleanly & idempotently against mock_db
    seed_res1 = seed_demo_activity.seed_demo_data(as_of_date='2026-12-27')
    assert seed_res1['already_seeded'] is False
    seed_res2 = seed_demo_activity.seed_demo_data(as_of_date='2026-12-27')
    assert seed_res2['already_seeded'] is True

    # Auditing summary includes total_books == open + completed + cancelled
    aud_sum = client.get('/api/auditing/summary?period=all', headers=imgr_hdr).json()
    assert aud_sum['total_books'] == aud_sum['open_books'] + aud_sum['completed_books'] + aud_sum['cancelled_books']
    assert aud_sum['total_books'] >= 5


def test_display_preferences_api_and_static_theme_assets(mock_db):
    """Verify PATCH /api/auth/preferences works for every role and static CSS/JS expose all modes."""
    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)
    assert client.post('/api/users', headers=admin_hdr, json={
        'username': 'theme_sales', 'full_name': 'Taylor Theme', 'role': 'SALES', 'password': 'password1',
    }).status_code == 201
    sales_hdr, _ = _auth_headers(client, 'theme_sales', 'password1')

    # Unauthenticated blocked
    assert client.patch('/api/auth/preferences', json={'theme_preference': 'dark'}).status_code == 401

    # Invalid theme / color vision rejected
    assert client.patch('/api/auth/preferences', headers=sales_hdr, json={'theme_preference': 'sepia'}).status_code == 400
    assert client.patch('/api/auth/preferences', headers=sales_hdr, json={'color_vision_mode': 'invalid'}).status_code == 400

    # Valid update works for non-admin SALES user and persists on /me and login
    upd = client.patch('/api/auth/preferences', headers=sales_hdr, json={
        'theme_preference': 'dark',
        'color_vision_mode': 'tritanopia',
    })
    assert upd.status_code == 200
    assert upd.json()['user']['theme_preference'] == 'dark'
    assert upd.json()['user']['color_vision_mode'] == 'tritanopia'

    me = client.get('/api/auth/me', headers=sales_hdr).json()
    assert me['user']['theme_preference'] == 'dark'
    assert me['user']['color_vision_mode'] == 'tritanopia'
    assert set(me['valid_themes']) == {'light', 'dark', 'high-contrast'}
    assert 'achromatopsia' in me['valid_color_vision_modes']

    _, relogin = _auth_headers(client, 'theme_sales', 'password1')
    assert relogin['user']['theme_preference'] == 'dark'
    assert relogin['user']['color_vision_mode'] == 'tritanopia'

    # Static assets contain all required themes, color vision modes, and API hook
    css = client.get('/static/styles.css').text
    for token in (
        'data-theme="dark"',
        'data-theme="high-contrast"',
        'deuteranopia',
        'protanopia',
        'tritanopia',
        'achromatopsia',
    ):
        assert token in css

    js = client.get('/static/app.js').text
    assert '/api/auth/preferences' in js


def test_multi_supplier_and_expense_po_api_rbac(mock_db):
    """Verify multi-supplier sourcing APIs and role-gated Expense PO approval/AP workflow."""
    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    for uname, role in (
        ('ic_staff', 'INVENTORY_CONTROL'),
        ('ic_mgr', 'INVENTORY_MANAGER'),
        ('fin_staff', 'FINANCE'),
        ('sales_rep', 'SALES'),
    ):
        assert client.post('/api/users', headers=admin_hdr, json={
            'username': uname, 'full_name': uname, 'role': role, 'password': 'password1',
        }).status_code == 201

    ic_hdr, _ = _auth_headers(client, 'ic_staff', 'password1')
    im_hdr, _ = _auth_headers(client, 'ic_mgr', 'password1')
    fin_hdr, _ = _auth_headers(client, 'fin_staff', 'password1')
    sales_hdr, _ = _auth_headers(client, 'sales_rep', 'password1')

    # Multi-supplier APIs
    alt_bid = client.post('/api/catalog/brands', headers=admin_hdr, json={'brand_name': 'Alt Supply Co'}).json()['id']
    assert client.get('/api/catalog/products/999999/vendors', headers=ic_hdr).status_code == 404
    assert client.post('/api/catalog/products/100001/vendors', headers=sales_hdr, json={
        'brand_id': alt_bid, 'vendor_cost': 140.0, 'lead_time_days': 7, 'is_preferred': True,
    }).status_code == 403
    assert client.post('/api/catalog/products/100001/vendors', headers=ic_hdr, json={
        'brand_id': alt_bid, 'vendor_cost': 140.0, 'lead_time_days': 7, 'vendor_sku': 'ALT-100001', 'is_preferred': True,
    }).status_code == 200
    v_list = client.get('/api/catalog/products/100001/vendors', headers=sales_hdr).json()
    assert v_list[0]['brand_id'] == alt_bid
    assert v_list[0]['is_preferred'] == 1
    assert any(p['product_id'] == 100001 for p in client.get(f'/api/purchasing/vendors/{alt_bid}/products', headers=ic_hdr).json())
    assert client.delete(f'/api/catalog/products/100001/vendors/{alt_bid}', headers=ic_hdr).status_code == 200

    # Expense PO RBAC lifecycle: Staff submits -> Manager approves -> Staff receives -> Finance pays
    assert client.get('/api/purchasing/expense-pos', headers=sales_hdr).status_code == 403
    assert client.get('/api/purchasing/expense-pos/9999', headers=ic_hdr).status_code == 404

    created = client.post('/api/purchasing/expense-pos', headers=ic_hdr, json={
        'vendor_name': 'Uline',
        'department': 'Warehouse',
        'expected_delivery_date': '2030-05-15',
        'auto_approve': True,  # Ignored for non-approver role!
        'items': [{'expense_category': 'Packaging & Pallets', 'description': 'Stretch Wrap', 'unit': 'CASE', 'quantity': 3, 'unit_cost': 40.0}],
    })
    assert created.status_code == 201
    epo_num = created.json()['epo_number']
    assert created.json()['status'] == 'PENDING_APPROVAL'

    # Staff cannot approve or pay AP
    assert client.post(f'/api/purchasing/expense-pos/{epo_num}/review', headers=ic_hdr, json={'decision': 'approve'}).status_code == 403
    assert client.post(f'/api/purchasing/expense-pos/{epo_num}/pay', headers=ic_hdr).status_code == 403

    # Manager approves -> Staff receives -> Finance pays
    assert client.post(f'/api/purchasing/expense-pos/{epo_num}/review', headers=im_hdr, json={'decision': 'approve'}).status_code == 200
    assert client.post(f'/api/purchasing/expense-pos/{epo_num}/receive', headers=ic_hdr, json={'shipping_tax_cost': 15.0}).status_code == 200
    assert client.get(f'/api/purchasing/expense-pos/{epo_num}', headers=fin_hdr).json()['header']['ap_status'] == 'OPEN_AP'
    assert client.post(f'/api/purchasing/expense-pos/{epo_num}/pay', headers=fin_hdr).status_code == 200
    assert client.get(f'/api/purchasing/expense-pos/{epo_num}', headers=fin_hdr).json()['header']['total_cost'] == 135.0

    # Cancel flow on a fresh EPO
    epo2 = client.post('/api/purchasing/expense-pos', headers=im_hdr, json={
        'vendor_name': 'Staples', 'department': 'Office & Admin', 'expected_delivery_date': '2030-05-20',
        'auto_approve': True,
        'items': [{'expense_category': 'Office Supplies', 'description': 'Paper', 'quantity': 2, 'unit_cost': 30.0}],
    })
    assert epo2.json()['status'] == 'APPROVED'
    assert client.post(f"/api/purchasing/expense-pos/{epo2.json()['epo_number']}/cancel", headers=im_hdr).status_code == 200


def test_customer_service_crm_api_rbac_and_ship_to_flow(mock_db):
    """Verify Customer Service roles, CRM/address/tokenized vault APIs, PCI rejection, and ship-to snapshots."""
    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    for uname, role in (
        ('csmgr', 'CUSTOMER_SERVICE_MANAGER'),
        ('csrep', 'CUSTOMER_SERVICE'),
        ('picker', 'SELECTOR'),
    ):
        assert client.post('/api/users', headers=admin_hdr, json={
            'username': uname, 'full_name': uname, 'role': role, 'password': 'password1',
        }).status_code == 201

    csmgr_hdr, _ = _auth_headers(client, 'csmgr', 'password1')
    csrep_hdr, _ = _auth_headers(client, 'csrep', 'password1')
    pick_hdr, _ = _auth_headers(client, 'picker', 'password1')

    # Manager team visibility isolated to CUSTOMER_SERVICE
    visible = {u['username'] for u in client.get('/api/users', headers=csmgr_hdr).json()['users']}
    assert visible == {'csmgr', 'csrep'}

    # Create customer with CRM fields via CS rep
    c_resp = client.post('/api/customers', headers=csrep_hdr, json={
        'customer_name': 'Harborview Builders',
        'credit_limit': 50000,
        'primary_contact_name': 'Dana Hart',
        'phone': '614-555-0123',
        'email': 'dana@harborview.example.com',
        'billing_terms': 'Net 30',
    })
    assert c_resp.status_code == 201
    acct = c_resp.json()['customer']['account_number']

    # Selector cannot view CRM payment vault or manage addresses
    assert client.get(f'/api/customers/{acct}/payment-methods', headers=pick_hdr).status_code == 403
    assert client.post(f'/api/customers/{acct}/addresses', headers=pick_hdr, json={
        'address_type': 'DELIVERY', 'label': 'Blocked', 'street_line1': '1 St',
        'city': 'Columbus', 'state': 'OH', 'postal_code': '43215',
    }).status_code == 403

    # Update CRM profile + add/update/delete address
    assert client.patch(f'/api/customers/{acct}/crm', headers=csrep_hdr, json={
        'fax': '614-555-0199', 'billing_terms': 'Net 15',
    }).status_code == 200
    addr1 = client.post(f'/api/customers/{acct}/addresses', headers=csrep_hdr, json={
        'address_type': 'DELIVERY', 'label': 'North Jobsite',
        'street_line1': '400 Ridge Rd', 'city': 'Columbus', 'state': 'OH',
        'postal_code': '43215', 'delivery_instructions': 'Call gate 30m prior',
    })
    assert addr1.status_code == 201
    addr_id = addr1.json()['address_id']
    assert client.put(f'/api/customers/{acct}/addresses/{addr_id}', headers=csrep_hdr, json={
        'label': 'North Jobsite Gate 2', 'is_default': True,
    }).status_code == 200

    # Tokenized payment vault: raw 16-digit PAN rejected with 400
    assert client.post(f'/api/customers/{acct}/payment-methods', headers=csrep_hdr, json={
        'method_type': 'CREDIT_CARD', 'provider_brand': 'Visa',
        'masked_last4': '4111222233334444', 'exp_month': 12, 'exp_year': 2029,
    }).status_code == 400

    pm = client.post(f'/api/customers/{acct}/payment-methods', headers=csrep_hdr, json={
        'method_type': 'CREDIT_CARD', 'provider_brand': 'Visa',
        'masked_last4': '4242', 'exp_month': 12, 'exp_year': 2029,
    })
    assert pm.status_code == 201
    mid = pm.json()['method_id']
    assert client.patch(f'/api/customers/{acct}/payment-methods/{mid}/default', headers=csrep_hdr).status_code == 200

    # 360° CRM profile returns full snapshot + missing 404 guards
    assert client.get('/api/customers/9999/crm', headers=csrep_hdr).status_code == 404
    assert client.get('/api/customers/9999/addresses', headers=csrep_hdr).status_code == 404
    assert client.get('/api/customers/9999/payment-methods', headers=csrep_hdr).status_code == 404
    crm = client.get(f'/api/customers/{acct}/crm', headers=csrep_hdr).json()
    assert crm['billing_terms'] == 'Net 15'
    assert len(crm['addresses']) == 1
    assert len(crm['payment_methods']) == 1

    # Place order with saved delivery address -> invoice & pick ticket carry ship_to_address
    ord_resp = client.post('/api/orders', headers=csrep_hdr, json={
        'account_number': acct,
        'ship_to_address_id': addr_id,
        'items': [{'product_id': 100001, 'quantity': 2}],
    })
    assert ord_resp.status_code == 201
    inv = ord_resp.json()['invoice_number']
    assert 'North Jobsite Gate 2' in client.get(f'/api/orders/{inv}', headers=csrep_hdr).json()['header']['ship_to_address']
    pick = client.get(f'/api/fulfillment/{inv}/pick-ticket', headers=pick_hdr).json()
    assert 'North Jobsite Gate 2' in pick['header']['ship_to_address']

    # Clean up address & token endpoints
    assert client.delete(f'/api/customers/{acct}/payment-methods/{mid}', headers=csrep_hdr).status_code == 200
    assert client.delete(f'/api/customers/{acct}/addresses/{addr_id}', headers=csrep_hdr).status_code == 200


def test_change_audit_log_api_rbac_and_tooltip_assets(mock_db):
    """Verify manager-only /api/auditing/change-log, mandatory stock reason, and tooltip assets."""
    auth.ensure_default_admin()
    client = TestClient(app)
    admin_hdr, _ = _auth_headers(client, 'admin', auth.DEFAULT_ADMIN_PASSWORD)

    for uname, role in (
        ('ic_staff2', 'INVENTORY_CONTROL'),
        ('ic_mgr2', 'INVENTORY_MANAGER'),
        ('sales2', 'SALES'),
    ):
        assert client.post('/api/users', headers=admin_hdr, json={
            'username': uname, 'full_name': uname, 'role': role, 'password': 'password1',
        }).status_code == 201

    ic_hdr, _ = _auth_headers(client, 'ic_staff2', 'password1')
    im_hdr, _ = _auth_headers(client, 'ic_mgr2', 'password1')
    s_hdr, _ = _auth_headers(client, 'sales2', 'password1')

    # Staff cannot view management Change Audit Log
    assert client.get('/api/auditing/change-log', headers=ic_hdr).status_code == 403
    assert client.get('/api/auditing/change-log', headers=s_hdr).status_code == 403

    # Manual stock adjustment without reason fails with 400; with reason logs to audit_logs
    assert client.post('/api/logistics/cycle-count/100001', headers=ic_hdr, json={'new_stock': 80}).status_code == 400
    assert client.post('/api/logistics/cycle-count/100001', headers=ic_hdr, json={
        'new_stock': 80, 'reason': 'Damaged: 7 warped panels',
    }).status_code == 200

    # Pricing update with reason logs to audit_logs
    assert client.patch('/api/catalog/products/100001/pricing', headers=im_hdr, json={
        'unit_price': 265.0, 'reason': 'Supplier surcharge',
    }).status_code == 200

    log_resp = client.get('/api/auditing/change-log?entity_type=INVENTORY', headers=im_hdr)
    assert log_resp.status_code == 200
    inv_logs = log_resp.json()['items']
    assert any(l['actor'] == 'ic_staff2' and 'warped panels' in (l['reason'] or '') for l in inv_logs)

    price_logs = client.get('/api/auditing/change-log?entity_type=PRICING', headers=admin_hdr).json()['items']
    assert any(l['actor'] == 'ic_mgr2' and l['action'] == 'PRICE_UPDATE' for l in price_logs)

    # Static assets include floating tooltip engine & Pos / ROP explainer
    js = client.get('/static/app.js').text
    css = client.get('/static/styles.css').text
    assert 'initTooltips' in js
    assert 'data-tip=' in js
    assert 'Pos / ROP' in js
    assert '.wms-tooltip' in css
