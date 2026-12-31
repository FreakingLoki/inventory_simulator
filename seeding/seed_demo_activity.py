"""
Idempotent Rich Demo Activity Seeder for Testing & Portfolio Demonstrations.

Populates realistic multi-period operational activity spanning prior year
through today (`daily`, `weekly`, `monthly`, `quarterly`, `fiscal_year`, `yoy`):
  - Demo role accounts across all 8 non-admin roles (password: `demo1234`)
  - 15+ customers and 25+ payments across 2025 and 2026
  - 40+ historical `SHIPPED` orders + 8 open `ALLOCATED` fulfillment orders
  - 10+ vendor Purchase Orders (`RECEIVED`, `PARTIAL`, `OPEN`, `CANCELLED`)
    with active incoming quantities to demonstrate warehouse capacity projection
  - 5 Cycle Count Books (3 completed across periods + 2 open Blind/Visible)
    and matching `inventory_transactions` ledger rows.

Usage:
    python seeding/seed_demo_activity.py
"""

import os
import random
import sys
from datetime import datetime, timedelta

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import auth
import database

DEMO_USERS = [
    ('sales_mgr', 'Morgan Vance', 'SALES_MANAGER', 'demo1234'),
    ('sales_rep', 'Sam Rivera', 'SALES', 'demo1234'),
    ('cs_mgr', 'Elena Rostova', 'CUSTOMER_SERVICE_MANAGER', 'demo1234'),
    ('cs_rep', 'Marcus Bell', 'CUSTOMER_SERVICE', 'demo1234'),
    ('wh_mgr', 'Dana Brooks', 'FULFILLMENT_MANAGER', 'demo1234'),
    ('picker1', 'Taylor Nguyen', 'SELECTOR', 'demo1234'),
    ('inv_mgr', 'Jordan Ellis', 'INVENTORY_MANAGER', 'demo1234'),
    ('inv_staff', 'Casey Morales', 'INVENTORY_CONTROL', 'demo1234'),
    ('fin_mgr', 'Avery Patel', 'FINANCE_MANAGER', 'demo1234'),
    ('fin_staff', 'Riley Chen', 'FINANCE', 'demo1234'),
]

DEMO_CUSTOMERS = [
    ('Keystone Framing LLC', 35000.0, 18400.0),
    ('Harborview Roofing', 25000.0, 21500.0),   # High risk (>=80%)
    ('Blue Ridge Exteriors', 40000.0, 12300.0),
    ('Summit Drywall Co', 20000.0, 17800.0),    # High risk (>=80%)
    ('Cedar Creek Builders', 30000.0, 4200.0),
    ('Tri-County Supply', 50000.0, 0.0),        # Current / Paid
    ('Northstar Remodeling', 18000.0, 9600.0),
    ('Pinehurst Homes', 22000.0, 19800.0),      # High risk (>=80%)
    ('Oakridge Contractors', 28000.0, 6400.0),
    ('Metro Commercial Interiors', 45000.0, 21000.0),
    ('Valley Insulation Pros', 15000.0, 0.0),
    ('Crestline Renovations', 12000.0, 3100.0),
    ('Riverbend Construction', 32000.0, 14500.0),
    ('Heartland Siding Co', 26000.0, 8900.0),
    ('Clearview Building Group', 24000.0, 11200.0),
]


def _iso_days_ago(days, ref=None):
    base = ref or datetime.now()
    return (base - timedelta(days=days)).strftime('%Y-%m-%d')


def _seed_multi_vendor_and_expense_demo(cursor, ref):
    """Idempotently populate demo multi-supplier overrides and non-inventory Expense POs."""
    # 1. Link several catalog SKUs to alternate approved suppliers in product_vendors
    cursor.execute("SELECT COUNT(*) FROM product_vendors")
    if int(cursor.fetchone()[0]) == 0:
        cursor.execute("SELECT brand_id FROM brands ORDER BY brand_id ASC")
        all_brands = [int(r[0]) for r in cursor.fetchall()]
        cursor.execute("SELECT product_id, brand_id, base_cost FROM products ORDER BY product_id ASC LIMIT 12")
        skus = cursor.fetchall()
        if len(all_brands) >= 2 and skus:
            for idx, sku in enumerate(skus[:7]):
                pid = int(sku[0])
                primary_bid = int(sku[1])
                base_cost = float(sku[2] or 25.0)
                alt_bid = next((b for b in all_brands if b != primary_bid), None)
                if alt_bid is None:
                    continue
                is_pref = 1 if idx in (0, 2) else 0
                alt_cost = round(base_cost * (0.94 if is_pref else 1.04), 2)
                lead_days = 7 if is_pref else 18
                cursor.execute("""
                    INSERT OR IGNORE INTO product_vendors (
                        product_id, brand_id, vendor_sku, vendor_cost, lead_time_days, is_preferred, notes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    pid, alt_bid, f"ALT-{pid}-{alt_bid}", alt_cost, lead_days, is_pref,
                    'Negotiated alternate supply contract' if is_pref else 'Backup secondary supplier',
                ))

    # 2. Populate 5 realistic Non-Inventory / Expense POs (9001-9005)
    cursor.execute("SELECT COUNT(*) FROM expense_purchase_orders")
    if int(cursor.fetchone()[0]) == 0:
        epo_specs = [
            (
                9001, 'Uline Packaging Supply', 'Warehouse', 28, 22, 'RECEIVED', 'PAID', 68.50,
                'Quarterly pallet wrap and banding replenishment', 'inv_staff', 'inv_mgr', 21, 12,
                [
                    ('Packaging & Pallets', '80-Gauge Stretch Wrap Rolls (Case of 4)', 'CASE', 12, 54.00),
                    ('Packaging & Pallets', 'Heat-Treated 48x40 Wooden Pallets', 'EA', 40, 14.50),
                ],
            ),
            (
                9002, 'Zebra Print Solutions', 'Fulfillment', 14, 7, 'RECEIVED', 'OPEN_AP', 22.00,
                'RF scanner dock printer thermal labels', 'inv_staff', 'wh_mgr', 6, None,
                [
                    ('Warehouse Consumables', '4x6 Thermal Shipping Labels (Roll of 1000)', 'ROLL', 25, 16.80),
                ],
            ),
            (
                9003, 'Staples Business Advantage', 'Office & Admin', 5, -3, 'APPROVED', 'UNBILLED', 0.0,
                'Front desk toner and copy paper', 'fin_staff', 'fin_mgr', None, None,
                [
                    ('Office Supplies', 'Laser Printer Toner Cartridge (Black)', 'EA', 4, 89.00),
                    ('Office Supplies', '8.5x11 Copy Paper (Case)', 'CASE', 6, 42.00),
                ],
            ),
            (
                9004, 'Grainger Safety Supply', 'Warehouse', 1, -6, 'PENDING_APPROVAL', 'UNBILLED', 0.0,
                'Seasonal PPE restock awaiting manager approval', 'inv_staff', None, None, None,
                [
                    ('Safety & PPE', 'High-Vis Class 2 Safety Vests', 'EA', 20, 14.25),
                    ('Safety & PPE', 'Cut-Resistant Work Gloves (Box of 12)', 'BOX', 8, 38.50),
                ],
            ),
            (
                9005, 'Apex Dock Equipment', 'Facilities', 19, 10, 'REJECTED', 'UNBILLED', 0.0,
                'Deferred until Q1 facilities budget refresh', 'inv_staff', 'fin_mgr', None, None,
                [
                    ('Equipment & Maintenance', 'Forklift Battery Watering Kit', 'KIT', 2, 315.00),
                ],
            ),
        ]
        for (epo_num, vendor, dept, ord_ago, eta_ago, st, ap, ship_tax, notes,
             creator, reviewer, rec_ago, paid_ago, lines) in epo_specs:
            odate = _iso_days_ago(ord_ago, ref)
            eta = _iso_days_ago(eta_ago, ref)
            app_at = f"{odate} 15:00:00" if reviewer else None
            rec_date = _iso_days_ago(rec_ago, ref) if rec_ago is not None else None
            paid_date = _iso_days_ago(paid_ago, ref) if paid_ago is not None else None
            cursor.execute("""
                INSERT INTO expense_purchase_orders (
                    epo_number, vendor_name, department, order_date, expected_delivery_date,
                    status, ap_status, shipping_tax_cost, notes, created_by,
                    approved_by, approved_at, received_date, paid_date
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                epo_num, vendor, dept, odate, eta, st, ap, ship_tax, notes,
                creator, reviewer, app_at, rec_date, paid_date,
            ))
            for cat, desc, unit, qty, cost in lines:
                cursor.execute("""
                    INSERT INTO expense_po_items (
                        epo_number, expense_category, description, unit, quantity, unit_cost
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (epo_num, cat, desc, unit, qty, cost))


def _seed_crm_profiles_demo(cursor):
    """Idempotently backfill CRM contact details, addresses, tokenized vaults, and ship-to snapshots."""
    cursor.execute("SELECT account_number, customer_name FROM customers WHERE account_number != 0 ORDER BY account_number ASC")
    cust_rows = cursor.fetchall()
    if not cust_rows:
        return

    contacts = [
        ('David Kowalski', 'Net 30', 'Prefers morning flatbed drops before 9:30 AM.'),
        ('Hannah Morales', 'Net 15', 'Call site super 30 mins prior to arrival.'),
        ('Trevor Bennett', 'Net 30', 'Key account — tax-exempt certificate on file.'),
        ('Priya Nair', 'Net 60', 'High-volume seasonal contractor; credit review quarterly.'),
        ('Owen Gallagher', 'Net 30', 'Authorized buyers: Owen G. and Lisa P.'),
        ('Maya Lin', 'Due on Receipt', 'Always pays via ACH on invoice release.'),
        ('Caleb Brooks', 'Net 30', 'Yard access via North gate keypad.'),
        ('Rachel Foster', 'COD', 'Collect payment confirmation before dispatch.'),
    ]
    cities = [
        ('Columbus', 'OH', '43215'),
        ('Cleveland', 'OH', '44114'),
        ('Cincinnati', 'OH', '45202'),
        ('Pittsburgh', 'PA', '15222'),
        ('Indianapolis', 'IN', '46204'),
        ('Louisville', 'KY', '40202'),
    ]

    for idx, row in enumerate(cust_rows):
        acct = int(row[0])
        cname = str(row[1])
        contact, terms, notes = contacts[idx % len(contacts)]
        slug = ''.join(ch for ch in cname.lower() if ch.isalnum())[:16] or f'acct{acct}'
        phone = f"(614) 555-{1100 + (idx * 17) % 800:04d}"
        fax = f"(614) 555-{2100 + (idx * 13) % 800:04d}"
        email = f"ap@{slug}.example.com"
        cursor.execute("""
            UPDATE customers
            SET primary_contact_name = COALESCE(primary_contact_name, ?),
                phone = COALESCE(phone, ?),
                fax = COALESCE(fax, ?),
                email = COALESCE(email, ?),
                billing_terms = COALESCE(NULLIF(billing_terms, ''), ?),
                crm_notes = COALESCE(crm_notes, ?)
            WHERE account_number = ?
              AND primary_contact_name IS NULL
        """, (contact, phone, fax, email, terms, notes, acct))

    # Billing & Delivery addresses
    cursor.execute("SELECT COUNT(*) FROM customer_addresses")
    if int(cursor.fetchone()[0]) == 0:
        for idx, row in enumerate(cust_rows[:12]):
            acct = int(row[0])
            cname = str(row[1])
            contact, _, _ = contacts[idx % len(contacts)]
            city, st, zipc = cities[idx % len(cities)]
            cursor.execute("""
                INSERT INTO customer_addresses (
                    account_number, address_type, label, recipient_name, street_line1, street_line2,
                    city, state, postal_code, delivery_instructions, is_default
                )
                VALUES (?, 'BILLING', 'HQ Office', ?, ?, 'Suite 200', ?, ?, ?, NULL, 1)
            """, (acct, f"{cname} AP Dept", f"{100 + idx * 10} Commerce Blvd", city, st, zipc))
            cursor.execute("""
                INSERT INTO customer_addresses (
                    account_number, address_type, label, recipient_name, street_line1, street_line2,
                    city, state, postal_code, delivery_instructions, is_default
                )
                VALUES (?, 'DELIVERY', 'Main Lumber Yard', ?, ?, 'Dock Gate B', ?, ?, ?, ?, 1)
            """, (
                acct, contact, f"{450 + idx * 25} Industrial Pkwy", city, st, zipc,
                'Forklift available on site; call 30 mins before arrival.',
            ))
            if idx < 4:
                cursor.execute("""
                    INSERT INTO customer_addresses (
                        account_number, address_type, label, recipient_name, street_line1, street_line2,
                        city, state, postal_code, delivery_instructions, is_default
                    )
                    VALUES (?, 'DELIVERY', 'Job Site — Phase 2', ?, ?, NULL, ?, ?, ?, ?, 0)
                """, (
                    acct, contact, f"{820 + idx * 14} Oakwood Ridge Rd", city, st, zipc,
                    'No semi access after 4 PM; drop behind silt fence.',
                ))

    # Strictly tokenized payment method placeholders
    cursor.execute("SELECT COUNT(*) FROM customer_payment_methods")
    if int(cursor.fetchone()[0]) == 0:
        for idx, row in enumerate(cust_rows[:10]):
            acct = int(row[0])
            cname = str(row[1])
            card_brand = ['Visa', 'Mastercard', 'Amex'][idx % 3]
            last4 = f"{4100 + idx * 37:04d}"[-4:]
            cursor.execute("""
                INSERT OR IGNORE INTO customer_payment_methods (
                    account_number, method_type, provider_brand, masked_last4,
                    processor_token, exp_month, exp_year, billing_name, is_default, created_at
                )
                VALUES (?, 'CREDIT_CARD', ?, ?, ?, ?, ?, ?, 1, '2026-01-15 09:00:00')
            """, (
                acct, card_brand, last4, f"tok_cc_demo_{acct}_{last4}",
                ((idx % 12) + 1), 2028 + (idx % 3), cname,
            ))
            if idx % 2 == 0:
                ach4 = f"{8200 + idx * 29:04d}"[-4:]
                cursor.execute("""
                    INSERT OR IGNORE INTO customer_payment_methods (
                        account_number, method_type, provider_brand, masked_last4,
                        processor_token, exp_month, exp_year, billing_name, is_default, created_at
                    )
                    VALUES (?, 'ACH', 'Huntington ACH', ?, ?, NULL, NULL, ?, 0, '2026-02-01 10:30:00')
                """, (acct, ach4, f"tok_ach_demo_{acct}_{ach4}", cname))

    # Backfill ship_to_address on open ALLOCATED demo orders for pick-ticket realism
    cursor.execute("""
        SELECT o.invoice_number, ca.label, ca.street_line1, ca.street_line2,
               ca.city, ca.state, ca.postal_code, ca.delivery_instructions
        FROM orders o
        JOIN customer_addresses ca
          ON o.account_number = ca.account_number
         AND ca.address_type = 'DELIVERY'
         AND ca.is_default = 1
        WHERE o.order_status = 'ALLOCATED' AND o.ship_to_address IS NULL
    """)
    for inv, lbl, s1, s2, city, st, zipc, instr in cursor.fetchall():
        street = f"{s1}, {s2}" if s2 else s1
        snap = f"{lbl}: {street}, {city}, {st} {zipc}"
        if instr:
            snap = f"{snap} ({instr})"
        cursor.execute("UPDATE orders SET ship_to_address = ? WHERE invoice_number = ?", (snap, inv))

    # Backfill masked payment_method_summary on recent demo payments where NULL
    cursor.execute("""
        SELECT p.payment_id, pm.provider_brand, pm.masked_last4
        FROM payments p
        JOIN customer_payment_methods pm
          ON p.account_number = pm.account_number
         AND pm.is_default = 1
        WHERE p.payment_method_summary IS NULL
    """)
    for pid, brand, last4 in cursor.fetchall():
        cursor.execute(
            "UPDATE payments SET payment_method_summary = ? WHERE payment_id = ?",
            (f"{brand} •••• {last4}", pid),
        )


def _seed_audit_logs_demo(cursor, ref):
    """Idempotently populate realistic Change Audit Trail entries for management investigation."""
    import json

    cursor.execute("SELECT COUNT(*) FROM audit_logs")
    if int(cursor.fetchone()[0]) > 0:
        return

    demo_entries = [
        (
            f"{_iso_days_ago(1, ref)} 14:22:10", 'inv_staff', 'INVENTORY_CONTROL',
            'INVENTORY', '100001', 'STOCK_ADJUST',
            'Damaged / Broken: 3 panels cracked during forklift unload',
            {'quantity_on_hand': {'old': 90, 'new': 87}, 'delta': {'old': 0, 'new': -3}},
        ),
        (
            f"{_iso_days_ago(2, ref)} 10:15:04", 'sales_mgr', 'SALES_MANAGER',
            'PRICING', '100001', 'PRICE_UPDATE',
            'Q1 supplier raw material increase pass-through',
            {'unit_price': {'old': 245.0, 'new': 252.0}},
        ),
        (
            f"{_iso_days_ago(4, ref)} 16:40:28", 'inv_mgr', 'INVENTORY_MANAGER',
            'INVENTORY', '100001', 'ROP_UPDATE',
            'Raised safety buffer ahead of spring roofing/siding rush',
            {'reorder_point': {'old': 20, 'new': 35}},
        ),
        (
            f"{_iso_days_ago(5, ref)} 09:05:51", 'fin_mgr', 'FINANCE_MANAGER',
            'CUSTOMER', '1001', 'CREDIT_LIMIT_UPDATE',
            'Approved credit line increase after 12 months on-time payments',
            {'credit_limit': {'old': 25000.0, 'new': 35000.0}},
        ),
        (
            f"{_iso_days_ago(6, ref)} 13:18:33", 'cs_rep', 'CUSTOMER_SERVICE',
            'CUSTOMER', '1002', 'CUSTOMER_CRM_UPDATE',
            'Updated primary AP contact and billing terms',
            {'billing_terms': {'old': 'Net 30', 'new': 'Net 15'}},
        ),
        (
            f"{_iso_days_ago(8, ref)} 11:30:19", 'inv_mgr', 'INVENTORY_MANAGER',
            'PRICING', '100001', 'VENDOR_COST_UPDATE',
            'Negotiated alternate contract cost reduction',
            {'vendor_cost': {'old': 150.0, 'new': 141.0}, 'lead_time_days': {'old': 14, 'new': 7}},
        ),
        (
            f"{_iso_days_ago(11, ref)} 08:45:00", 'admin', 'ADMIN',
            'USER', 'cs_rep', 'USER_CREATE',
            'Onboarded new Customer Service associate',
            {'username': {'old': None, 'new': 'cs_rep'}, 'role': {'old': None, 'new': 'CUSTOMER_SERVICE'}},
        ),
        (
            f"{_iso_days_ago(14, ref)} 15:12:44", 'admin', 'ADMIN',
            'USER', 'sales_rep', 'USER_PASSWORD_CHANGE',
            'Scheduled quarterly operator password reset',
            {'password': {'old': '[REDACTED]', 'new': '[UPDATED]'}},
        ),
    ]
    for ts, actor, role, etype, eid, action, reason, changes in demo_entries:
        cursor.execute("""
            INSERT INTO audit_logs (
                created_at, actor, actor_role, entity_type, entity_id,
                action, reason, changes_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (ts, actor, role, etype, eid, action, reason, json.dumps(changes)))


def seed_demo_data(as_of_date=None):
    """Populate rich multi-period demo users, customers, orders, POs, and audits idempotently."""
    database.initialize_local_database()
    ref = datetime.strptime(as_of_date, '%Y-%m-%d') if as_of_date else datetime.now()
    rng = random.Random(20261227)

    # 1. Demo RBAC accounts
    users_added = 0
    for uname, fname, role, pw in DEMO_USERS:
        if not auth.get_user_by_username(uname):
            if auth.create_user(uname, fname, role, pw):
                users_added += 1

    conn = database.get_connection(row_factory=True)
    try:
        cursor = conn.cursor()

        # Marker check so re-running does not duplicate demo orders/POs/books
        cursor.execute("SELECT COUNT(*) FROM cycle_count_books WHERE book_name LIKE '[DEMO]%'")
        if cursor.fetchone()[0] > 0:
            _seed_multi_vendor_and_expense_demo(cursor, ref)
            _seed_crm_profiles_demo(cursor)
            _seed_audit_logs_demo(cursor, ref)
            conn.commit()
            print(f"Demo activity already present (added {users_added} new user(s)).")
            return {'already_seeded': True, 'users_added': users_added}

        # Ensure Guest #0 exists
        cursor.execute(
            "INSERT OR IGNORE INTO customers (account_number, customer_name, credit_limit, unpaid_balance) VALUES (0, 'GUEST', 0.0, 0.0)"
        )

        # 2. Customers
        acct_ids = []
        cursor.execute("SELECT MAX(account_number) FROM customers")
        next_acct = max(1001, int(cursor.fetchone()[0] or 1000) + 1)
        for name, limit, balance in DEMO_CUSTOMERS:
            cursor.execute("SELECT account_number FROM customers WHERE LOWER(customer_name) = LOWER(?)", (name,))
            found = cursor.fetchone()
            if found:
                acct_ids.append(int(found[0]))
            else:
                pay_date = _iso_days_ago(rng.choice([0, 3, 12, 24, 42, 75, 110]), ref) if balance < limit * 0.9 else None
                cursor.execute("""
                    INSERT INTO customers (account_number, customer_name, credit_limit, unpaid_balance, last_payment_date)
                    VALUES (?, ?, ?, ?, ?)
                """, (next_acct, name, limit, balance, pay_date))
                acct_ids.append(next_acct)
                next_acct += 1

        # Fetch catalog products for realistic orders & POs
        cursor.execute("""
            SELECT p.product_id, p.brand_id, p.unit_price, p.base_cost, p.avg_freight_cost,
                   i.quantity_on_hand, i.quantity_allocated
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
            ORDER BY p.product_id ASC
            LIMIT 60
        """)
        sample_prods = [dict(r) for r in cursor.fetchall()]
        if not sample_prods:
            conn.commit()
            return {'already_seeded': False, 'users_added': users_added}

        # 3. Payments spanning prior year (2025) through today
        payment_offsets = [0, 0, 2, 5, 9, 14, 21, 35, 48, 65, 92, 130, 175, 210, 260, 310, 365, 380, 410, 445, 490, 520, 560, 600, 640]
        for idx, days_ago in enumerate(payment_offsets):
            acct = acct_ids[idx % len(acct_ids)]
            amt = round(rng.uniform(450.0, 6800.0), 2)
            pdate = _iso_days_ago(days_ago, ref)
            actor = rng.choice(['fin_mgr', 'fin_staff', 'admin'])
            cursor.execute("""
                INSERT INTO payments (account_number, payment_amount, payment_date, recorded_by)
                VALUES (?, ?, ?, ?)
            """, (acct, amt, pdate, actor))

        # 4. Historical SHIPPED orders across 2025 & 2026 + 8 open ALLOCATED orders
        cursor.execute("SELECT MAX(invoice_number) FROM orders")
        next_inv = max(1001, int(cursor.fetchone()[0] or 1000) + 1)
        shipped_offsets = [
            0, 0, 1, 3, 5, 8, 11, 15, 20, 26, 33, 45, 58, 72, 85, 102, 120, 145, 170, 195, 225, 260, 295, 330,
            365, 368, 375, 390, 405, 425, 448, 470, 495, 525, 555, 585, 615, 640, 665, 690,
        ]
        for idx, days_ago in enumerate(shipped_offsets):
            odate = _iso_days_ago(days_ago, ref)
            ship_date = _iso_days_ago(max(0, days_ago - rng.choice([0, 1, 2, 3])), ref)
            acct = 0 if idx % 7 == 0 else acct_ids[idx % len(acct_ids)]
            actor = rng.choice(['sales_mgr', 'sales_rep', 'admin'])
            cursor.execute("""
                INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date, created_by)
                VALUES (?, ?, ?, 'SHIPPED', ?, ?)
            """, (next_inv, acct, odate, ship_date, actor))

            chosen = rng.sample(sample_prods, k=min(len(sample_prods), rng.choice([1, 2, 3])))
            for prod in chosen:
                qty = rng.randint(2, 18)
                price = float(prod['unit_price'] or 50.0)
                landed = round(float(prod['base_cost'] or 25.0) + float(prod['avg_freight_cost'] or 3.0), 2)
                cursor.execute("""
                    INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
                    VALUES (?, ?, ?, ?, ?)
                """, (next_inv, prod['product_id'], qty, price, landed))
            next_inv += 1

        # 8 Open ALLOCATED orders for Fulfillment (mix of READY TO SHIP and AWAITING STOCK)
        for idx in range(8):
            odate = _iso_days_ago(idx, ref) if idx < 5 else (ref + timedelta(days=idx)).strftime('%Y-%m-%d')
            acct = acct_ids[idx % len(acct_ids)]
            cursor.execute("""
                INSERT INTO orders (invoice_number, account_number, order_date, order_status, shipped_date, created_by)
                VALUES (?, ?, ?, 'ALLOCATED', NULL, ?)
            """, (next_inv, acct, odate, rng.choice(['sales_mgr', 'sales_rep'])))
            prod = sample_prods[idx % len(sample_prods)]
            on_hand = int(prod['quantity_on_hand'] or 0)
            # Make 5 ready-to-ship and 3 awaiting stock
            qty = max(1, min(6, on_hand)) if idx < 5 and on_hand > 0 else max(on_hand + 15, 25)
            price = float(prod['unit_price'] or 50.0)
            landed = round(float(prod['base_cost'] or 25.0) + float(prod['avg_freight_cost'] or 3.0), 2)
            cursor.execute("""
                INSERT INTO order_items (invoice_number, product_id, quantity, price_at_sale, cost_at_sale)
                VALUES (?, ?, ?, ?, ?)
            """, (next_inv, prod['product_id'], qty, price, landed))
            cursor.execute(
                "UPDATE inventory_status SET quantity_allocated = quantity_allocated + ? WHERE product_id = ?",
                (qty, prod['product_id']),
            )
            next_inv += 1

        # 5. Purchase Orders across statuses + active incoming load for capacity projection
        cursor.execute("SELECT DISTINCT brand_id FROM products ORDER BY brand_id ASC LIMIT 6")
        brand_ids = [int(r[0]) for r in cursor.fetchall()]
        cursor.execute("SELECT COALESCE(MAX(po_number), 5000) FROM purchase_orders")
        next_po = int(cursor.fetchone()[0]) + 1

        po_specs = [
            ('RECEIVED', 180, 165, 420.0),
            ('RECEIVED', 120, 108, 360.0),
            ('RECEIVED', 60, 48, 510.0),
            ('RECEIVED', 25, 14, 280.0),
            ('PARTIAL', 12, -4, 310.0),
            ('PARTIAL', 7, -9, 240.0),
            ('OPEN', 4, -12, 0.0),
            ('OPEN', 2, -16, 0.0),
            ('OPEN', 1, -20, 0.0),
            ('CANCELLED', 30, 10, 0.0),
        ]
        for idx, (status, ord_ago, eta_ago, freight) in enumerate(po_specs):
            bid = brand_ids[idx % len(brand_ids)]
            brand_skus = [p for p in sample_prods if p['brand_id'] == bid] or sample_prods[:3]
            odate = _iso_days_ago(ord_ago, ref)
            eta = _iso_days_ago(eta_ago, ref)
            rec_date = eta if status == 'RECEIVED' else None
            cursor.execute("""
                INSERT INTO purchase_orders (
                    po_number, brand_id, order_date, expected_delivery_date,
                    status, total_freight_cost, received_date, created_by
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (next_po, bid, odate, eta, status, freight, rec_date, rng.choice(['inv_mgr', 'inv_staff'])))

            for prod in brand_skus[:3]:
                q_ord = rng.randint(40, 160) if status in ('OPEN', 'PARTIAL') else rng.randint(25, 80)
                q_rec = q_ord if status == 'RECEIVED' else (q_ord // 2 if status == 'PARTIAL' else 0)
                cost = float(prod['base_cost'] or 25.0)
                cursor.execute("""
                    INSERT INTO po_items (po_number, product_id, quantity_ordered, quantity_received, unit_cost)
                    VALUES (?, ?, ?, ?, ?)
                """, (next_po, prod['product_id'], q_ord, q_rec, cost))
                if status in ('OPEN', 'PARTIAL'):
                    rem = q_ord - q_rec
                    cursor.execute(
                        "UPDATE inventory_status SET quantity_incoming = quantity_incoming + ?, expected_restock_date = COALESCE(expected_restock_date, ?) WHERE product_id = ?",
                        (rem, eta, prod['product_id']),
                    )
            next_po += 1

        # 6. Cycle Count Books (3 completed across prior yr / YTD / current month + 2 open) & ledger txns
        book_specs = [
            ('[DEMO] Prior-Year Annual Audit', 'ABC', 'Class A', 1, 'COMPLETED', 390, 8),
            ('[DEMO] Mid-Year Zone Sweep', 'ZONE', 'MAIN Aisle A', 1, 'COMPLETED', 150, 7),
            ('[DEMO] Monthly Accuracy Audit', 'RANDOM', 'Sample 6', 0, 'COMPLETED', 6, 6),
            ('[DEMO] Active Blind Cycle Count', 'ZONE', 'MAIN Aisle B', 1, 'OPEN', 1, 5),
            ('[DEMO] Active Visible Spot Check', 'RANDOM', 'Sample 4', 0, 'OPEN', 0, 4),
        ]
        for bname, strat, scope, blind, status, days_ago, n_items in book_specs:
            ts = f"{_iso_days_ago(days_ago, ref)} 09:30:00"
            done_ts = f"{_iso_days_ago(days_ago, ref)} 14:15:00" if status == 'COMPLETED' else None
            cursor.execute("""
                INSERT INTO cycle_count_books (
                    book_name, strategy, scope_filter, blind_mode, status,
                    created_at, completed_at, created_by
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (bname, strat, scope, blind, status, ts, done_ts, rng.choice(['inv_mgr', 'inv_staff'])))
            book_id = int(cursor.lastrowid)

            picks = rng.sample(sample_prods, k=min(n_items, len(sample_prods)))
            for p_idx, prod in enumerate(picks):
                if status == 'COMPLETED':
                    expected = int(prod['quantity_on_hand'] or 20)
                    var = rng.choice([-2, 3]) if (p_idx == 0 and 'Annual' not in bname) or (p_idx == 7) else 0
                    counted = max(0, expected + var)
                    landed = round(float(prod['base_cost'] or 20.0) + float(prod['avg_freight_cost'] or 2.0), 2)
                    cursor.execute("""
                        INSERT INTO cycle_count_items (
                            book_id, product_id, bin_barcode, expected_qty, counted_qty,
                            variance, unit_landed_cost, counted_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (book_id, prod['product_id'], None, expected, counted, var, landed, done_ts))
                    if var != 0:
                        cursor.execute("""
                            INSERT INTO inventory_transactions (
                                product_id, transaction_type, quantity_delta,
                                quantity_before, quantity_after, reference_id, notes, created_at, performed_by
                            )
                            VALUES (?, 'BOOK_COUNT', ?, ?, ?, ?, 'Demo historical cycle count', ?, ?)
                        """, (prod['product_id'], var, expected, counted, f'BOOK-{book_id}', done_ts, 'inv_staff'))
                else:
                    cursor.execute(
                        "INSERT INTO cycle_count_items (book_id, product_id, bin_barcode) VALUES (?, ?, NULL)",
                        (book_id, prod['product_id']),
                    )

        # Extra ledger activity spanning daily/weekly/monthly/quarterly/FY/YoY
        for idx, days_ago in enumerate([0, 1, 3, 10, 22, 55, 110, 200, 380, 460]):
            prod = sample_prods[idx % len(sample_prods)]
            ttype = rng.choice(['PO_RECEIVE', 'ORDER_SHIP', 'CYCLE_COUNT'])
            delta = rng.randint(5, 25) if ttype == 'PO_RECEIVE' else -rng.randint(1, 10)
            before = max(15, int(prod['quantity_on_hand'] or 20))
            after = max(0, before + delta)
            ts = f"{_iso_days_ago(days_ago, ref)} 11:00:00"
            cursor.execute("""
                INSERT INTO inventory_transactions (
                    product_id, transaction_type, quantity_delta,
                    quantity_before, quantity_after, reference_id, notes, created_at, performed_by
                )
                VALUES (?, ?, ?, ?, ?, ?, 'Demo historical movement', ?, ?)
            """, (prod['product_id'], ttype, delta, before, after, f'DEMO-{idx+1}', ts, rng.choice(['inv_staff', 'picker1', 'inv_mgr'])))

        _seed_multi_vendor_and_expense_demo(cursor, ref)
        _seed_crm_profiles_demo(cursor)
        _seed_audit_logs_demo(cursor, ref)
        conn.commit()
        print(
            f"[SUCCESS] Seeded demo activity: {users_added} new user(s), {len(acct_ids)} customers, "
            f"{len(shipped_offsets)} shipped orders, 8 open orders, {len(po_specs)} POs, and {len(book_specs)} audit books."
        )
        return {'already_seeded': False, 'users_added': users_added}
    finally:
        conn.close()


if __name__ == '__main__':
    seed_demo_data()
