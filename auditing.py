"""
Inventory Audit Ledger & Cycle Count Books Module.

Provides immutable stock movement auditing (`inventory_transactions`) and
persistent multi-SKU Cycle Count Books (`cycle_count_books`, `cycle_count_items`):
    - Transactional ledger helper (`log_inventory_transaction`) called atomically
      inside PO receiving, order shipping, cycle counts, and catalog additions.
    - Strategy-based Cycle Count Book generation (`RANDOM`, `ZONE`, `ABC` velocity)
      sorted geographically by primary warehouse bin (`warehouse_locations`), with
      blind-count protection enabled by default.
    - Resumable physical count execution (`execute_cycle_count_book`) updating
      on-hand stock, logging `BOOK_COUNT` ledger adjustments, and capturing landed
      variance cost snapshots.
    - Variance/shrinkage summaries, transaction ledger reporting, and the
      interactive Auditing CLI submenu (`auditing_menu`).
"""

import json
import math
import random
import sqlite3
from datetime import datetime
import auth
import database

VALID_AUDIT_ENTITY_TYPES = ('INVENTORY', 'PRICING', 'PRODUCT', 'CUSTOMER', 'USER')


def _sanitize_audit_changes(changes):
    """Redact any password or secret values before persisting change diffs to `audit_logs`."""
    if not isinstance(changes, dict):
        return {}
    safe = {}
    for key, val in changes.items():
        k_str = str(key)
        if 'password' in k_str.lower() or 'secret' in k_str.lower():
            safe[k_str] = {'old': '[REDACTED]', 'new': '[UPDATED]'}
        elif isinstance(val, dict) and ('old' in val or 'new' in val):
            safe[k_str] = {'old': val.get('old'), 'new': val.get('new')}
        else:
            safe[k_str] = {'old': None, 'new': val}
    return safe


def log_audit_event(
    cursor,
    entity_type,
    entity_id,
    action,
    changes=None,
    reason=None,
    actor=None,
    actor_role=None,
):
    """
    Append an immutable database change record to `audit_logs`.

    Must run on the caller's open `cursor` so audit logging commits or rolls
    back atomically alongside the underlying mutation.
    """
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    resolved_actor = (actor or auth.get_current_username() or 'system').strip()
    active_user = auth.get_current_user()
    if actor_role is not None:
        resolved_role = str(actor_role).upper()
    elif active_user and str(active_user.get('username', '')).lower() == resolved_actor.lower():
        resolved_role = str(active_user.get('role', '')).upper()
    else:
        resolved_role = None

    reason_clean = str(reason).strip() if reason is not None and str(reason).strip() else None
    safe_changes = _sanitize_audit_changes(changes)
    cursor.execute("""
        INSERT INTO audit_logs (
            created_at, actor, actor_role, entity_type, entity_id,
            action, reason, changes_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        created_at,
        resolved_actor,
        resolved_role,
        str(entity_type).upper(),
        str(entity_id),
        str(action).upper(),
        reason_clean,
        json.dumps(safe_changes),
    ))


def get_audit_logs(
    entity_type=None,
    actor=None,
    entity_id=None,
    action=None,
    search=None,
    limit=150,
):
    """Query `audit_logs` newest-first with optional filters and parsed `changes` dicts."""
    try:
        safe_limit = max(1, min(500, int(limit or 150)))
    except (TypeError, ValueError):
        safe_limit = 150

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        clauses = []
        params = []

        if entity_type and str(entity_type).strip().upper() != 'ALL':
            clauses.append("UPPER(entity_type) = ?")
            params.append(str(entity_type).strip().upper())
        if actor and str(actor).strip():
            clauses.append("LOWER(actor) = LOWER(?)")
            params.append(str(actor).strip())
        if entity_id is not None and str(entity_id).strip():
            clauses.append("entity_id = ?")
            params.append(str(entity_id).strip())
        if action and str(action).strip():
            clauses.append("UPPER(action) = ?")
            params.append(str(action).strip().upper())
        if search and str(search).strip():
            like = f"%{str(search).strip().lower()}%"
            clauses.append(
                "(LOWER(actor) LIKE ? OR LOWER(entity_id) LIKE ? OR LOWER(action) LIKE ? "
                "OR LOWER(COALESCE(reason, '')) LIKE ? OR LOWER(changes_json) LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(safe_limit)
        cursor.execute(
            f"SELECT * FROM audit_logs {where_sql} ORDER BY log_id DESC LIMIT ?",
            tuple(params),
        )
        rows = []
        for r in cursor.fetchall():
            item = dict(r)
            try:
                item['changes'] = json.loads(item.get('changes_json') or '{}')
            except (TypeError, ValueError):
                item['changes'] = {}
            rows.append(item)
        return rows
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def _geo_sort_key(row):
    """
    Build a deterministic warehouse walking-order sort key for a SKU row.

    Places slotted products first (`0`) ordered by `building -> floor -> room ->
    aisle -> numeric rack -> level -> product_id`, and unslotted products (`1`)
    last ordered by `product_id`.
    """
    barcode = row['bin_barcode']
    if not barcode:
        return (1, '', '', '', '', (1, ''), '', row['product_id'])

    rack_raw = row['rack'] or ''
    if rack_raw.isdigit():
        rack_key = (0, int(rack_raw))
    else:
        rack_key = (1, rack_raw)

    return (
        0,
        row['building'] or '',
        row['floor'] or '',
        row['room'] or '',
        row['aisle'] or '',
        rack_key,
        row['level'] or '',
        row['product_id'],
    )


def log_inventory_transaction(
    cursor,
    product_id,
    transaction_type,
    quantity_delta,
    quantity_before,
    quantity_after,
    reference_id=None,
    notes=None,
    performed_by=None,
):
    """
    Append an immutable stock movement record to `inventory_transactions`.

    Must be invoked using the caller's active `cursor` so ledger logging
    commits or rolls back atomically alongside the underlying stock mutation.

    Args:
        cursor (sqlite3.Cursor): Active database cursor inside a transaction.
        product_id (int | str): Catalog ID of the affected SKU.
        transaction_type (str): Movement category (e.g., `'PO_RECEIVE'`,
                                `'ORDER_SHIP'`, `'CYCLE_COUNT'`, `'BOOK_COUNT'`,
                                `'INITIAL_STOCK'`).
        quantity_delta (int): Signed unit change (`quantity_after - quantity_before`).
        quantity_before (int): Physical on-hand count prior to the change.
        quantity_after (int): Physical on-hand count after the change.
        reference_id (str | None): Document tag (`'PO-5001'`, `'INV-1001'`, `'BOOK-1'`, etc.).
        notes (str | None): Human-readable context for the audit entry.
        performed_by (str | None): Operator username; defaults to active session user.
    """
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    actor = performed_by if performed_by else auth.get_current_username()
    cursor.execute("""
        INSERT INTO inventory_transactions (
            product_id, transaction_type, quantity_delta,
            quantity_before, quantity_after, reference_id, notes, created_at, performed_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        int(product_id),
        str(transaction_type).upper(),
        int(quantity_delta),
        int(quantity_before),
        int(quantity_after),
        reference_id,
        notes,
        created_at,
        actor,
    ))


def get_inventory_transactions(product_id=None, transaction_type=None, limit=50):
    """
    Query historical stock movements from the `inventory_transactions` ledger.

    Args:
        product_id (int | str | None): Optional SKU filter.
        transaction_type (str | None): Optional movement type filter.
        limit (int): Maximum number of newest-first rows to return (default 50).

    Returns:
        list[dict]: Transaction rows enriched with product/brand labels.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        clauses = []
        params = []
        if product_id is not None and str(product_id).strip() != "":
            clauses.append("t.product_id = ?")
            params.append(int(product_id))
        if transaction_type is not None and str(transaction_type).strip() != "":
            clauses.append("UPPER(t.transaction_type) = UPPER(?)")
            params.append(str(transaction_type).strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, int(limit or 50))
        params.append(safe_limit)

        cursor.execute(f"""
            SELECT
                t.transaction_id,
                t.product_id,
                b.brand_name,
                p.product_name,
                p.sub_type,
                t.transaction_type,
                t.quantity_delta,
                t.quantity_before,
                t.quantity_after,
                t.reference_id,
                t.notes,
                t.created_at,
                COALESCE(t.performed_by, 'system') AS performed_by
            FROM inventory_transactions t
            JOIN products p ON t.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            {where_sql}
            ORDER BY t.transaction_id DESC
            LIMIT ?
        """, tuple(params))
        return [dict(row) for row in cursor.fetchall()]
    except (sqlite3.Error, ValueError) as e:
        print(f"Error loading transaction ledger: {e}")
        return []
    finally:
        if connection:
            connection.close()


def display_transaction_ledger(product_id=None, transaction_type=None, limit=50):
    """Print a formatted inventory transaction audit ledger."""
    rows = get_inventory_transactions(
        product_id=product_id,
        transaction_type=transaction_type,
        limit=limit,
    )
    print("\n--- Inventory Transaction Audit Ledger ---")
    if not rows:
        print("No matching inventory transactions recorded.")
        return

    print(
        f"{'Txn #':<6} | {'Timestamp':<19} | {'Type':<13} | {'SKU':<7} | "
        f"{'Product':<24} | {'Delta':>6} | {'Before->After':<13} | {'Ref':<11} | {'By':<10} | {'Notes'}"
    )
    print("-" * 142)
    for row in rows:
        prod_label = f"{row['product_name']} ({row['sub_type']})"[:24]
        delta_str = f"{row['quantity_delta']:+d}"
        flow_str = f"{row['quantity_before']}->{row['quantity_after']}"
        ref_str = (row['reference_id'] or "-")[:11]
        by_str = (row.get('performed_by') or "system")[:10]
        notes_str = row['notes'] or ""
        print(
            f"{row['transaction_id']:<6} | {row['created_at']:<19} | {row['transaction_type']:<13} | "
            f"{row['product_id']:<7} | {prod_label:<24} | {delta_str:>6} | "
            f"{flow_str:<13} | {ref_str:<11} | {by_str:<10} | {notes_str}"
        )


def create_cycle_count_book(
    strategy,
    book_name=None,
    count=10,
    building=None,
    aisle=None,
    abc_class='A',
    blind_mode=True,
    created_by=None,
):
    """
    Generate and persist a multi-SKU Cycle Count Book using the chosen audit strategy.

    Strategies supported:
        - `'RANDOM'`: Selects up to `count` random SKUs from the catalog.
        - `'ZONE'`: Selects all slotted SKUs matching `building` and/or `aisle`.
        - `'ABC'`: Ranks SKUs by non-cancelled historical sales revenue, assigns
          Pareto tiers (`A` top 20%, `B` next 30%, `C` bottom 50%), and selects
          up to `count` items from `abc_class` (or `'ALL'`).

    All selected SKUs are ordered geographically by primary pick bin so warehouse
    counters can walk aisles in sequence.

    Args:
        strategy (str): `'RANDOM'`, `'ZONE'`, or `'ABC'`.
        book_name (str | None): Optional display title; auto-generated when omitted.
        count (int): Maximum SKU count for `'RANDOM'` and `'ABC'` strategies.
        building (str | None): Optional building filter for `'ZONE'`.
        aisle (str | None): Optional aisle filter for `'ZONE'`.
        abc_class (str): Target Pareto tier (`'A'`, `'B'`, `'C'`, or `'ALL'`).
        blind_mode (bool): When True (default), hides system on-hand counts until counted.

    Returns:
        int | None: Newly created `book_id`, or None if validation fails or no SKUs match.
    """
    strat = (strategy or '').strip().upper()
    if strat not in ('RANDOM', 'ZONE', 'ABC'):
        print("[!] Invalid strategy. Choose RANDOM, ZONE, or ABC.")
        return None

    if strat in ('RANDOM', 'ABC'):
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            print("[!] Sample count must be a positive whole number.")
            return None

    abc_target = (abc_class or 'A').strip().upper()
    if strat == 'ABC' and abc_target not in ('A', 'B', 'C', 'ALL'):
        print("[!] Invalid ABC class. Choose A, B, C, or ALL.")
        return None

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        # Fetch all active SKUs alongside their primary pick bin (or first assigned bin)
        cursor.execute("""
            SELECT
                p.product_id,
                p.product_name,
                p.sub_type,
                wl.barcode AS bin_barcode,
                wl.building,
                wl.floor,
                wl.room,
                wl.aisle,
                wl.rack,
                wl.level
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
            LEFT JOIN product_locations pl ON p.product_id = pl.product_id
                AND pl.location_id = (
                    SELECT pl2.location_id FROM product_locations pl2
                    WHERE pl2.product_id = p.product_id
                    ORDER BY pl2.is_primary_pick DESC, pl2.location_id ASC
                    LIMIT 1
                )
            LEFT JOIN warehouse_locations wl ON pl.location_id = wl.location_id
            ORDER BY p.product_id ASC
        """)
        candidates = [dict(row) for row in cursor.fetchall()]

        if not candidates:
            print("[!] No products found in inventory to build a cycle count book.")
            return None

        selected = []
        scope_filter = ""

        if strat == 'RANDOM':
            sample_size = min(count, len(candidates))
            selected = random.sample(candidates, sample_size)
            scope_filter = f"Sample {sample_size}"

        elif strat == 'ZONE':
            bldg_clean = building.strip() if building and building.strip() else None
            aisle_clean = aisle.strip() if aisle and aisle.strip() else None
            for row in candidates:
                if not row['bin_barcode']:
                    continue
                if bldg_clean and (row['building'] or '').upper() != bldg_clean.upper():
                    continue
                if aisle_clean and (row['aisle'] or '').upper() != aisle_clean.upper():
                    continue
                selected.append(row)

            if not selected:
                print("[!] No slotted products match the specified building/aisle filter.")
                return None

            parts = []
            if bldg_clean:
                parts.append(f"Bldg {bldg_clean.upper()}")
            if aisle_clean:
                parts.append(f"Aisle {aisle_clean.upper()}")
            scope_filter = ", ".join(parts) if parts else "All Slotted Bins"

        elif strat == 'ABC':
            # Rank all SKUs by non-cancelled lifetime revenue descending
            cursor.execute("""
                SELECT
                    oi.product_id,
                    COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS revenue,
                    COALESCE(SUM(oi.quantity), 0.0) AS units_sold
                FROM order_items oi
                JOIN orders o ON oi.invoice_number = o.invoice_number
                WHERE o.order_status != 'CANCELLED'
                GROUP BY oi.product_id
            """)
            sales_map = {
                row['product_id']: (float(row['revenue']), float(row['units_sold']))
                for row in cursor.fetchall()
            }

            ranked = sorted(
                candidates,
                key=lambda r: (
                    -sales_map.get(r['product_id'], (0.0, 0.0))[0],
                    -sales_map.get(r['product_id'], (0.0, 0.0))[1],
                    r['product_id'],
                ),
            )
            total_n = len(ranked)
            a_end = max(1, math.ceil(total_n * 0.20))
            b_end = max(a_end, min(total_n, a_end + round(total_n * 0.30)))

            tier_slices = {
                'A': ranked[:a_end],
                'B': ranked[a_end:b_end],
                'C': ranked[b_end:],
                'ALL': ranked,
            }
            pool = tier_slices[abc_target]
            if not pool:
                print(f"[!] No SKUs qualified for ABC Class '{abc_target}'.")
                return None

            selected = pool[:count]
            scope_filter = f"Class {abc_target} (Top {len(selected)})"

        # Sort chosen SKUs in geographic walking order
        selected.sort(key=_geo_sort_key)

        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        today_tag = created_at.split()[0]
        resolved_name = (
            book_name.strip()
            if book_name and book_name.strip()
            else f"{strat} Audit - {scope_filter} ({today_tag})"
        )

        actor = created_by if created_by else auth.get_current_username()
        cursor.execute("""
            INSERT INTO cycle_count_books (
                book_name, strategy, scope_filter, blind_mode, status, created_at, created_by
            )
            VALUES (?, ?, ?, ?, 'OPEN', ?, ?)
        """, (resolved_name, strat, scope_filter, 1 if blind_mode else 0, created_at, actor))
        book_id = cursor.lastrowid

        for item in selected:
            cursor.execute("""
                INSERT INTO cycle_count_items (book_id, product_id, bin_barcode)
                VALUES (?, ?, ?)
            """, (book_id, item['product_id'], item['bin_barcode']))

        connection.commit()
        mode_label = "BLIND" if blind_mode else "VISIBLE"
        print(
            f"[SUCCESS] Cycle Count Book #{book_id} created: '{resolved_name}' "
            f"({len(selected)} SKU(s), Mode: {mode_label})."
        )
        return book_id
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Book creation cancelled.\n{e}")
        return None
    finally:
        if connection:
            connection.close()


def generate_book_interactive():
    """Interactively prompt strategy parameters and generate a Cycle Count Book."""
    print("\n--- Generate Cycle Count Book ---")
    print("Select Audit Strategy:")
    print("  01: Random Sample")
    print("  02: Zone / Aisle Sweep (Geographical)")
    print("  03: ABC Velocity Tier")

    strat_choice = input("Enter Strategy Selection: ").strip()
    count = 10
    building = None
    aisle = None
    abc_class = 'A'

    if strat_choice == '01':
        strategy = 'RANDOM'
        raw_count = input("Enter number of SKUs to audit [Default 10]: ").strip()
        if raw_count:
            try:
                count = int(raw_count)
                if count <= 0:
                    print("[!] Count must be a positive number.")
                    return None
            except ValueError:
                print("[!] Invalid count. Must be a whole number.")
                return None
    elif strat_choice == '02':
        strategy = 'ZONE'
        building = input("Enter Building code filter (or Enter for all): ").strip() or None
        aisle = input("Enter Aisle filter (or Enter for all): ").strip() or None
    elif strat_choice == '03':
        strategy = 'ABC'
        abc_class = (input("Enter ABC Class (A, B, C, ALL) [Default A]: ").strip() or 'A').upper()
        if abc_class not in ('A', 'B', 'C', 'ALL'):
            print("[!] Invalid ABC class.")
            return None
        raw_count = input("Max SKUs to include [Default 15]: ").strip()
        if raw_count:
            try:
                count = int(raw_count)
                if count <= 0:
                    print("[!] Count must be a positive number.")
                    return None
            except ValueError:
                print("[!] Invalid count. Must be a whole number.")
                return None
        else:
            count = 15
    else:
        print("[!] Invalid strategy selection.")
        return None

    blind_raw = input("Enable Blind Count mode (hide system on-hand)? (y/n) [Default y]: ").strip().lower()
    if blind_raw in ('', 'y', 'yes'):
        blind_mode = True
    elif blind_raw in ('n', 'no'):
        blind_mode = False
    else:
        print("[!] Invalid blind mode choice.")
        return None

    book_name = input("Enter optional Book Name (or Enter for auto-name): ").strip() or None

    return create_cycle_count_book(
        strategy=strategy,
        book_name=book_name,
        count=count,
        building=building,
        aisle=aisle,
        abc_class=abc_class,
        blind_mode=blind_mode,
    )


def get_cycle_count_books(status_filter='OPEN'):
    """
    Query persisted Cycle Count Book headers with line completion counts.

    Args:
        status_filter (str): `'OPEN'`, `'COMPLETED'`, `'CANCELLED'`, or `'ALL'`.

    Returns:
        list[dict]: Book summary dictionaries newest first.
    """
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        upper_filter = (status_filter or 'OPEN').upper()
        where_sql = ""
        params = ()
        if upper_filter != 'ALL':
            where_sql = "WHERE b.status = ?"
            params = (upper_filter,)

        cursor.execute(f"""
            SELECT
                b.book_id,
                b.book_name,
                b.strategy,
                b.scope_filter,
                b.blind_mode,
                b.status,
                b.created_at,
                b.completed_at,
                COUNT(ci.book_item_id) AS total_items,
                SUM(CASE WHEN ci.counted_qty IS NOT NULL THEN 1 ELSE 0 END) AS counted_items,
                COALESCE(SUM(CASE WHEN ci.variance = 0 THEN 1 ELSE 0 END), 0) AS exact_matches
            FROM cycle_count_books b
            LEFT JOIN cycle_count_items ci ON b.book_id = ci.book_id
            {where_sql}
            GROUP BY b.book_id
            ORDER BY b.book_id DESC
        """, params)
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return []
    finally:
        if connection:
            connection.close()


def display_cycle_count_books(status_filter='OPEN'):
    """Print a formatted table of Cycle Count Books for the requested status."""
    books = get_cycle_count_books(status_filter=status_filter)
    label = (status_filter or 'OPEN').upper()
    print(f"\n--- Cycle Count Books ({label}) ---")
    if not books:
        print(f"No {label.lower()} cycle count books found.")
        return

    print(
        f"{'Book #':<7} | {'Title':<32} | {'Strategy':<8} | {'Mode':<7} | "
        f"{'Progress':<10} | {'Status':<9} | {'Created'}"
    )
    print("-" * 102)
    for b in books:
        mode = "BLIND" if b['blind_mode'] else "VISIBLE"
        progress = f"{b['counted_items'] or 0}/{b['total_items']}"
        print(
            f"{b['book_id']:<7} | {b['book_name'][:32]:<32} | {b['strategy']:<8} | "
            f"{mode:<7} | {progress:<10} | {b['status']:<9} | {b['created_at']}"
        )


def get_book_details(book_id):
    """
    Fetch the header dictionary and line items list for a single Cycle Count Book.

    Args:
        book_id (int | str): Target Cycle Count Book ID.

    Returns:
        tuple[dict | None, list[dict]]: `(header, lines)` or `(None, [])` if missing.
    """
    try:
        target_id = int(book_id)
    except (TypeError, ValueError):
        return None, []

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM cycle_count_books WHERE book_id = ?", (target_id,))
        header = cursor.fetchone()
        if not header:
            return None, []

        cursor.execute("""
            SELECT
                ci.book_item_id,
                ci.book_id,
                ci.product_id,
                b.brand_name,
                p.product_name,
                p.sub_type,
                p.unit,
                ci.bin_barcode,
                ci.expected_qty,
                ci.counted_qty,
                ci.variance,
                ci.unit_landed_cost,
                ci.counted_at,
                i.quantity_on_hand AS live_on_hand,
                ROUND(p.base_cost + p.avg_freight_cost, 2) AS live_landed_cost
            FROM cycle_count_items ci
            JOIN products p ON ci.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE ci.book_id = ?
            ORDER BY ci.book_item_id ASC
        """, (target_id,))
        lines = [dict(row) for row in cursor.fetchall()]
        return dict(header), lines
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
        return None, []
    finally:
        if connection:
            connection.close()


def display_book_details(book_id):
    """
    Render a Cycle Count Book sheet while respecting Blind Count visibility rules.

    Uncounted lines on an `OPEN` blind book display `[BLIND]` for expected stock
    so floor operators cannot bias their physical count. Counted lines and
    completed/visible books display variance quantities, accuracy %, and dollar impact.
    """
    header, lines = get_book_details(book_id)
    if not header:
        print(f"[!] Cycle Count Book #{book_id} not found.")
        return

    mode_str = "BLIND" if header['blind_mode'] else "VISIBLE"
    print("\n============================================================================================")
    print(f" CYCLE COUNT BOOK #{header['book_id']}: {header['book_name']}")
    print(
        f" Strategy: {header['strategy']} ({header['scope_filter']}) | Mode: {mode_str} | "
        f"Status: {header['status']}"
    )
    print("============================================================================================")
    print(
        f"{'Bin Barcode':<22} | {'SKU':<7} | {'Product':<28} | "
        f"{'Expect':>7} | {'Count':>7} | {'Var':>6} | {'Var $'}"
    )
    print("-" * 92)

    counted_lines = 0
    exact_matches = 0
    net_var_dollars = 0.0

    for line in lines:
        barcode = line['bin_barcode'] or "[UNSLOTTED]"
        desc = f"{line['product_name']} ({line['sub_type']})"[:28]

        if line['counted_qty'] is not None:
            counted_lines += 1
            if line['variance'] == 0:
                exact_matches += 1
            var_dollars = (line['variance'] or 0) * float(line['unit_landed_cost'] or 0.0)
            net_var_dollars += var_dollars
            exp_str = str(line['expected_qty'])
            cnt_str = str(line['counted_qty'])
            var_str = f"{line['variance']:+d}"
            var_dol_str = f"${var_dollars:+,.2f}"
        else:
            hide_expected = (header['status'] == 'OPEN' and header['blind_mode'] == 1)
            exp_str = "[BLIND]" if hide_expected else str(line['live_on_hand'])
            cnt_str = "-"
            var_str = "-"
            var_dol_str = "-"

        print(
            f"{barcode:<22} | {line['product_id']:<7} | {desc:<28} | "
            f"{exp_str:>7} | {cnt_str:>7} | {var_str:>6} | {var_dol_str}"
        )

    print("-" * 92)
    print(f" Progress: {counted_lines}/{len(lines)} SKU(s) counted.")
    if counted_lines > 0:
        accuracy = (exact_matches / counted_lines) * 100.0
        print(f" Count Accuracy: {accuracy:.1f}% ({exact_matches}/{counted_lines} exact) | Net Variance: ${net_var_dollars:+,.2f}")
    print("============================================================================================\n")


def execute_cycle_count_book(book_id=None):
    """
    Walk through an OPEN Cycle Count Book line-by-line and reconcile physical variances.

    Supports pausing mid-book (`'q'`) or skipping individual items (`Enter`) so
    multi-aisle audits can be resumed safely. Each recorded count snapshots the
    live on-hand count and landed unit cost, adjusts `inventory_status` if a
    discrepancy exists, warns when physical stock drops below active allocations,
    and writes a `BOOK_COUNT` entry to `inventory_transactions`.

    Args:
        book_id (int | str | None): Optional Book ID; lists open books and prompts if None.

    Returns:
        bool: True if at least one SKU count was recorded, False otherwise.
    """
    if book_id is None:
        display_cycle_count_books('OPEN')
        book_id = input("\nEnter Book # to execute: ").strip()

    try:
        target_id = int(book_id)
    except (TypeError, ValueError):
        print("[!] Invalid Book #. Must be a whole number.")
        return False

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM cycle_count_books WHERE book_id = ?", (target_id,))
        book = cursor.fetchone()
        if not book:
            print(f"[!] Cycle Count Book #{target_id} not found.")
            return False

        if book['status'] != 'OPEN':
            print(f"[!] Cycle Count Book #{target_id} is '{book['status']}' and cannot be counted.")
            return False

        cursor.execute("""
            SELECT
                ci.book_item_id,
                ci.product_id,
                ci.bin_barcode,
                p.product_name,
                p.sub_type,
                p.unit
            FROM cycle_count_items ci
            JOIN products p ON ci.product_id = p.product_id
            WHERE ci.book_id = ? AND ci.counted_qty IS NULL
            ORDER BY ci.book_item_id ASC
        """, (target_id,))
        pending_lines = cursor.fetchall()

        if not pending_lines:
            print(f"[-] Cycle Count Book #{target_id} has no remaining uncounted items.")
            return False

        mode_label = "BLIND COUNT" if book['blind_mode'] else "VISIBLE COUNT"
        print(f"\n--- Executing Book #{target_id}: {book['book_name']} ({mode_label}) ---")

        recorded_this_run = 0
        exact_this_run = 0
        net_var_dollars_run = 0.0

        for line in pending_lines:
            # Query live stock at count time so concurrent shipping/receiving is respected
            cursor.execute("""
                SELECT i.quantity_on_hand, i.quantity_allocated,
                       p.base_cost, p.avg_freight_cost
                FROM inventory_status i
                JOIN products p ON i.product_id = p.product_id
                WHERE i.product_id = ?
            """, (line['product_id'],))
            live = cursor.fetchone()
            live_on_hand = int(live['quantity_on_hand'] or 0)
            live_allocated = int(live['quantity_allocated'] or 0)
            landed_cost = round(float(live['base_cost'] or 0.0) + float(live['avg_freight_cost'] or 0.0), 2)

            bin_tag = line['bin_barcode'] or "[UNSLOTTED]"
            print(f"\nBin: {bin_tag} | SKU #{line['product_id']}: {line['product_name']} ({line['sub_type']}) [{line['unit']}]")
            if not book['blind_mode']:
                print(f"  System On-Hand: {live_on_hand} ({live_allocated} allocated)")

            while True:
                raw_input = input("  Enter physical count (Enter to skip, 'q' to pause): ").strip()
                if raw_input.lower() == 'q':
                    break
                if raw_input == '':
                    raw_qty = None
                    break
                try:
                    raw_qty = int(raw_input)
                except ValueError:
                    print("  [!] Invalid input. Enter a whole number, blank to skip, or 'q' to pause.")
                    continue
                if raw_qty < 0:
                    print("  [!] Physical count cannot be negative.")
                    continue
                break

            if raw_input.lower() == 'q':
                print("[-] Pausing Cycle Count Book. Recorded counts so far have been preserved.")
                break
            if raw_qty is None:
                continue

            variance = raw_qty - live_on_hand
            counted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute("""
                UPDATE cycle_count_items
                SET expected_qty = ?,
                    counted_qty = ?,
                    variance = ?,
                    unit_landed_cost = ?,
                    counted_at = ?
                WHERE book_item_id = ?
            """, (live_on_hand, raw_qty, variance, landed_cost, counted_at, line['book_item_id']))

            if raw_qty < live_allocated:
                print(
                    f"  [!] WARNING: Physical count ({raw_qty}) is below allocated stock ({live_allocated}). "
                    "Review open orders in Fulfillment."
                )

            if variance != 0:
                cursor.execute(
                    "UPDATE inventory_status SET quantity_on_hand = ? WHERE product_id = ?",
                    (raw_qty, line['product_id']),
                )
                log_inventory_transaction(
                    cursor,
                    line['product_id'],
                    'BOOK_COUNT',
                    variance,
                    live_on_hand,
                    raw_qty,
                    reference_id=f"BOOK-{target_id}",
                    notes=f"Cycle count book '{book['book_name']}'",
                )
                log_audit_event(
                    cursor,
                    'INVENTORY',
                    line['product_id'],
                    'BOOK_STOCK_ADJUST',
                    changes={
                        'quantity_on_hand': {'old': live_on_hand, 'new': raw_qty},
                        'delta': {'old': 0, 'new': variance},
                    },
                    reason=f"Cycle count book '{book['book_name']}' (#{target_id})",
                )
                print(f"  [ADJUSTED] Variance: {variance:+d} units (${variance * landed_cost:+,.2f}).")
            else:
                exact_this_run += 1
                print("  [MATCH] Physical count matches system stock.")

            recorded_this_run += 1
            net_var_dollars_run += variance * landed_cost

        if recorded_this_run == 0:
            connection.rollback()
            print("[-] No item counts were recorded.")
            return False

        # Transition book to COMPLETED when zero uncounted items remain
        cursor.execute(
            "SELECT COUNT(*) FROM cycle_count_items WHERE book_id = ? AND counted_qty IS NULL",
            (target_id,),
        )
        remaining_count = cursor.fetchone()[0]
        if remaining_count == 0:
            completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                "UPDATE cycle_count_books SET status = 'COMPLETED', completed_at = ? WHERE book_id = ?",
                (completed_at, target_id),
            )
            status_msg = "COMPLETED"
        else:
            status_msg = f"OPEN ({remaining_count} remaining)"

        connection.commit()
        accuracy = (exact_this_run / recorded_this_run) * 100.0
        print(
            f"\n[SUCCESS] Recorded {recorded_this_run} count(s) on Book #{target_id} ({status_msg}). "
            f"Session Accuracy: {accuracy:.1f}% | Net Variance: ${net_var_dollars_run:+,.2f}"
        )
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error: Cycle count rolled back.\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def cancel_cycle_count_book(book_id):
    """
    Cancel an uncounted (`OPEN`) Cycle Count Book cleanly.

    Blocks cancellation once any item has been physically counted so historical
    audit trails remain intact.

    Args:
        book_id (int | str): Target Cycle Count Book ID.

    Returns:
        bool: True if cancelled cleanly, False otherwise.
    """
    try:
        target_id = int(book_id)
    except (TypeError, ValueError):
        print("[!] Invalid Book #. Must be a whole number.")
        return False

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("SELECT book_id, status FROM cycle_count_books WHERE book_id = ?", (target_id,))
        book = cursor.fetchone()
        if not book:
            print(f"[!] Cycle Count Book #{target_id} not found.")
            return False

        if book['status'] != 'OPEN':
            print(f"[!] Cannot cancel Book #{target_id}: current status is '{book['status']}'.")
            return False

        cursor.execute(
            "SELECT COUNT(*) FROM cycle_count_items WHERE book_id = ? AND counted_qty IS NOT NULL",
            (target_id,),
        )
        if cursor.fetchone()[0] > 0:
            print(f"[!] Cannot cancel Book #{target_id}: physical counts have already been recorded.")
            return False

        cursor.execute("UPDATE cycle_count_books SET status = 'CANCELLED' WHERE book_id = ?", (target_id,))
        connection.commit()
        print(f"[SUCCESS] Cycle Count Book #{target_id} has been CANCELLED.")
        return True
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        print(f"Database Error:\n{e}")
        return False
    finally:
        if connection:
            connection.close()


def display_audit_summary():
    """Print overall cycle count accuracy %, shrinkage/surplus $, and ledger activity."""
    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END) AS open_books,
                SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed_books
            FROM cycle_count_books
        """)
        book_stats = cursor.fetchone()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_counted,
                COALESCE(SUM(CASE WHEN variance = 0 THEN 1 ELSE 0 END), 0) AS exact_matches,
                COALESCE(SUM(CASE WHEN variance > 0 THEN variance ELSE 0 END), 0) AS surplus_units,
                COALESCE(SUM(CASE WHEN variance > 0 THEN variance * COALESCE(unit_landed_cost, 0.0) ELSE 0.0 END), 0.0) AS surplus_dollars,
                COALESCE(SUM(CASE WHEN variance < 0 THEN ABS(variance) ELSE 0 END), 0) AS shrink_units,
                COALESCE(SUM(CASE WHEN variance < 0 THEN ABS(variance) * COALESCE(unit_landed_cost, 0.0) ELSE 0.0 END), 0.0) AS shrink_dollars
            FROM cycle_count_items
            WHERE counted_qty IS NOT NULL
        """)
        item_stats = cursor.fetchone()

        cursor.execute("""
            SELECT transaction_type, COUNT(*) AS txn_count, COALESCE(SUM(quantity_delta), 0) AS net_units
            FROM inventory_transactions
            GROUP BY transaction_type
            ORDER BY transaction_type ASC
        """)
        ledger_stats = cursor.fetchall()

        total_counted = item_stats['total_counted'] or 0
        exact_matches = item_stats['exact_matches'] or 0
        accuracy = (exact_matches / total_counted * 100.0) if total_counted > 0 else 0.0
        net_dollars = float(item_stats['surplus_dollars']) - float(item_stats['shrink_dollars'])

        print("\n============================================================")
        print(" INVENTORY AUDIT & SHRINKAGE SUMMARY")
        print("============================================================")
        print(
            f" Cycle Count Books : {book_stats['open_books'] or 0} OPEN | "
            f"{book_stats['completed_books'] or 0} COMPLETED"
        )
        print(f" Total SKUs Audited: {total_counted} ({exact_matches} exact matches)")
        print(f" Overall Accuracy  : {accuracy:.1f}%")
        print(
            f" Surplus           : +{item_stats['surplus_units']} units "
            f"(${item_stats['surplus_dollars']:,.2f})"
        )
        print(
            f" Shrinkage         : -{item_stats['shrink_units']} units "
            f"(-${item_stats['shrink_dollars']:,.2f})"
        )
        print(f" Net Variance ($)  : ${net_dollars:+,.2f}")
        print("------------------------------------------------------------")
        print(" Transaction Ledger Breakdown:")
        if not ledger_stats:
            print("   No transactions recorded yet.")
        else:
            for row in ledger_stats:
                print(
                    f"   {row['transaction_type']:<15}: {row['txn_count']:>4} event(s) "
                    f"(Net Delta: {row['net_units']:+d} units)"
                )
        print("============================================================\n")
    except sqlite3.Error as e:
        print(f"Database Error:\n{e}")
    finally:
        if connection:
            connection.close()


def auditing_menu():
    """
    Display and handle the interactive Inventory Auditing & Cycle Count Books submenu.

    Loops until `'99'` is entered to return to Inventory Management.
    """
    while True:
        print("\n --- Inventory Auditing & Cycle Count Books ---")
        print("01: Generate Cycle Count Book (Random / Zone / ABC)")
        print("02: View Open Cycle Count Books")
        print("03: View All Cycle Count Books")
        print("04: View Cycle Count Book Details")
        print("05: Execute Cycle Count Book")
        print("06: Cancel Open Cycle Count Book")
        print("07: View Inventory Transaction Ledger")
        print("08: View Item Transaction History")
        print("09: Audit & Shrinkage Summary")
        print("99: Return to Inventory Management")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                generate_book_interactive()
            case '02':
                display_cycle_count_books('OPEN')
            case '03':
                display_cycle_count_books('ALL')
            case '04':
                book_num = input("Enter Book #: ").strip()
                display_book_details(book_num)
            case '05':
                execute_cycle_count_book()
            case '06':
                book_num = input("Enter Book # to cancel: ").strip()
                confirm = input(f"Confirm cancellation of Book #{book_num}? (y/n): ").strip().lower()
                if confirm == 'y':
                    cancel_cycle_count_book(book_num)
                else:
                    print("Cancellation aborted.")
            case '07':
                prod_filter = input("Filter by Product ID (or Enter for all): ").strip() or None
                type_filter = input("Filter by Type (PO_RECEIVE, ORDER_SHIP, CYCLE_COUNT, BOOK_COUNT, INITIAL_STOCK or Enter for all): ").strip() or None
                display_transaction_ledger(product_id=prod_filter, transaction_type=type_filter)
            case '08':
                prod_id = input("Enter Product ID: ").strip()
                if prod_id:
                    display_transaction_ledger(product_id=prod_id)
                else:
                    print("[!] Product ID is required.")
            case '09':
                display_audit_summary()
            case '99':
                break
            case _:
                print("Invalid selection.")


# =============================================================================
# PURE JSON-SERIALIZABLE SERVICE LAYER (ZERO CLI I/O)
# =============================================================================

def get_audit_summary_data(start_date=None, end_date=None, period=None, as_of_date=None):
    """Return period-scoped JSON-serializable cycle count accuracy, shrinkage, and ledger metrics."""
    import analytics

    prior_start = prior_end = None
    if period and str(period).strip().lower() != 'all':
        start_date, end_date, prior_start, prior_end = analytics.resolve_period_window(period, as_of_date=as_of_date)

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END), 0) AS open_books,
                COALESCE(SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END), 0) AS completed_books,
                COALESCE(SUM(CASE WHEN status = 'CANCELLED' THEN 1 ELSE 0 END), 0) AS cancelled_books
            FROM cycle_count_books
        """)
        book_stats = dict(cursor.fetchone())

        item_clauses = ["counted_qty IS NOT NULL"]
        item_params = []
        if start_date:
            item_clauses.append("substr(counted_at, 1, 10) >= ?")
            item_params.append(start_date)
        if end_date:
            item_clauses.append("substr(counted_at, 1, 10) <= ?")
            item_params.append(end_date)

        cursor.execute(f"""
            SELECT
                COUNT(*) AS total_counted,
                COALESCE(SUM(CASE WHEN variance = 0 THEN 1 ELSE 0 END), 0) AS exact_matches,
                COALESCE(SUM(CASE WHEN variance > 0 THEN variance ELSE 0 END), 0) AS surplus_units,
                COALESCE(SUM(CASE WHEN variance > 0 THEN variance * COALESCE(unit_landed_cost, 0.0) ELSE 0.0 END), 0.0) AS surplus_dollars,
                COALESCE(SUM(CASE WHEN variance < 0 THEN ABS(variance) ELSE 0 END), 0) AS shrink_units,
                COALESCE(SUM(CASE WHEN variance < 0 THEN ABS(variance) * COALESCE(unit_landed_cost, 0.0) ELSE 0.0 END), 0.0) AS shrink_dollars
            FROM cycle_count_items
            WHERE {' AND '.join(item_clauses)}
        """, tuple(item_params))
        item_stats = dict(cursor.fetchone())

        txn_clauses = []
        txn_params = []
        if start_date:
            txn_clauses.append("substr(created_at, 1, 10) >= ?")
            txn_params.append(start_date)
        if end_date:
            txn_clauses.append("substr(created_at, 1, 10) <= ?")
            txn_params.append(end_date)
        txn_where = f"WHERE {' AND '.join(txn_clauses)}" if txn_clauses else ""

        cursor.execute(f"""
            SELECT transaction_type, COUNT(*) AS txn_count, COALESCE(SUM(quantity_delta), 0) AS net_units
            FROM inventory_transactions
            {txn_where}
            GROUP BY transaction_type
            ORDER BY transaction_type ASC
        """, tuple(txn_params))
        ledger_stats = [dict(r) for r in cursor.fetchall()]

        total_counted = int(item_stats['total_counted'] or 0)
        exact_matches = int(item_stats['exact_matches'] or 0)
        accuracy = round((exact_matches / total_counted) * 100.0, 1) if total_counted > 0 else 0.0
        surplus_dollars = round(float(item_stats['surplus_dollars'] or 0.0), 2)
        shrink_dollars = round(float(item_stats['shrink_dollars'] or 0.0), 2)

        open_books = int(book_stats['open_books'] or 0)
        completed_books = int(book_stats['completed_books'] or 0)
        cancelled_books = int(book_stats['cancelled_books'] or 0)

        result = {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'open_books': open_books,
            'completed_books': completed_books,
            'cancelled_books': cancelled_books,
            'total_books': open_books + completed_books + cancelled_books,
            'total_counted': total_counted,
            'exact_matches': exact_matches,
            'accuracy_pct': accuracy,
            'surplus_units': int(item_stats['surplus_units'] or 0),
            'surplus_dollars': surplus_dollars,
            'shrinkage_units': int(item_stats['shrink_units'] or 0),
            'shrinkage_dollars': shrink_dollars,
            'net_variance_dollars': round(surplus_dollars - shrink_dollars, 2),
            'ledger_breakdown': ledger_stats,
        }
        if prior_start and prior_end:
            cursor.execute("""
                SELECT
                    COUNT(*) AS p_counted,
                    COALESCE(SUM(CASE WHEN variance = 0 THEN 1 ELSE 0 END), 0) AS p_exact,
                    COALESCE(SUM(COALESCE(variance, 0) * COALESCE(unit_landed_cost, 0.0)), 0.0) AS p_net
                FROM cycle_count_items
                WHERE counted_qty IS NOT NULL
                  AND substr(counted_at, 1, 10) >= ? AND substr(counted_at, 1, 10) <= ?
            """, (prior_start, prior_end))
            pr = cursor.fetchone()
            p_counted = int(pr['p_counted'] or 0)
            p_acc = round((int(pr['p_exact'] or 0) / p_counted) * 100.0, 1) if p_counted > 0 else 0.0
            result['yoy_comparison'] = {
                'prior_start_date': prior_start,
                'prior_end_date': prior_end,
                'prior_total_counted': p_counted,
                'prior_accuracy_pct': p_acc,
                'accuracy_delta_pts': round(accuracy - p_acc, 1),
                'prior_net_variance_dollars': round(float(pr['p_net'] or 0.0), 2),
            }
        return result
    except sqlite3.Error:
        return {
            'period': (period or 'all').strip().lower(),
            'date_range': {'start_date': start_date, 'end_date': end_date},
            'open_books': 0, 'completed_books': 0, 'cancelled_books': 0, 'total_books': 0,
            'total_counted': 0, 'exact_matches': 0, 'accuracy_pct': 0.0,
            'surplus_units': 0, 'surplus_dollars': 0.0,
            'shrinkage_units': 0, 'shrinkage_dollars': 0.0,
            'net_variance_dollars': 0.0, 'ledger_breakdown': [],
        }
    finally:
        if connection:
            connection.close()


def record_book_counts(book_id, counts, performed_by=None):
    """
    Reconcile one or more physical SKU counts on an OPEN Cycle Count Book atomically.

    Args:
        book_id (int | str): Target Cycle Count Book ID.
        counts (list[dict]): `[{'product_id': int, 'counted_qty': int}, ...]`.
        performed_by (str | None): Explicit operator username for attribution.
    """
    try:
        target_id = int(book_id)
    except (TypeError, ValueError):
        return {'ok': False, 'message': 'Invalid Book ID.'}
    if not counts:
        return {'ok': False, 'message': 'At least one SKU count is required.'}

    connection = None
    try:
        connection = database.get_connection(row_factory=True)
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM cycle_count_books WHERE book_id = ?", (target_id,))
        book = cursor.fetchone()
        if not book:
            return {'ok': False, 'message': f"Cycle Count Book #{target_id} not found."}
        if book['status'] != 'OPEN':
            return {'ok': False, 'message': f"Book #{target_id} is '{book['status']}' and cannot be counted."}

        cursor.execute(
            "SELECT book_item_id, product_id FROM cycle_count_items WHERE book_id = ? AND counted_qty IS NULL",
            (target_id,),
        )
        pending_map = {int(r['product_id']): int(r['book_item_id']) for r in cursor.fetchall()}
        if not pending_map:
            return {'ok': False, 'message': f"Book #{target_id} has no remaining uncounted items."}

        recorded = 0
        exact = 0
        net_var_dollars = 0.0
        warnings = []

        for entry in counts:
            try:
                pid = int(entry['product_id'])
                raw_qty = entry['counted_qty']
                if isinstance(raw_qty, bool):
                    raise ValueError
                qty = int(raw_qty)
            except (KeyError, TypeError, ValueError):
                return {'ok': False, 'message': 'Invalid count entry specification.'}
            if qty < 0:
                return {'ok': False, 'message': f"Physical count for Product #{pid} cannot be negative."}
            if pid not in pending_map:
                return {'ok': False, 'message': f"Product #{pid} is not an uncounted item on Book #{target_id}."}

            cursor.execute("""
                SELECT i.quantity_on_hand, i.quantity_allocated, p.base_cost, p.avg_freight_cost
                FROM inventory_status i
                JOIN products p ON i.product_id = p.product_id
                WHERE i.product_id = ?
            """, (pid,))
            live = cursor.fetchone()
            live_on_hand = int(live['quantity_on_hand'] or 0)
            live_alloc = int(live['quantity_allocated'] or 0)
            landed_cost = round(float(live['base_cost'] or 0.0) + float(live['avg_freight_cost'] or 0.0), 2)
            variance = qty - live_on_hand
            counted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute("""
                UPDATE cycle_count_items
                SET expected_qty = ?, counted_qty = ?, variance = ?, unit_landed_cost = ?, counted_at = ?
                WHERE book_item_id = ?
            """, (live_on_hand, qty, variance, landed_cost, counted_at, pending_map[pid]))

            if qty < live_alloc:
                warnings.append(f"SKU #{pid} count ({qty}) is below allocated stock ({live_alloc}).")

            if variance != 0:
                cursor.execute(
                    "UPDATE inventory_status SET quantity_on_hand = ? WHERE product_id = ?",
                    (qty, pid),
                )
                log_inventory_transaction(
                    cursor, pid, 'BOOK_COUNT', variance, live_on_hand, qty,
                    reference_id=f"BOOK-{target_id}",
                    notes=f"Cycle count book '{book['book_name']}'",
                    performed_by=performed_by,
                )
                log_audit_event(
                    cursor,
                    'INVENTORY',
                    pid,
                    'BOOK_STOCK_ADJUST',
                    changes={
                        'quantity_on_hand': {'old': live_on_hand, 'new': qty},
                        'delta': {'old': 0, 'new': variance},
                    },
                    reason=f"Cycle count book '{book['book_name']}' (#{target_id})",
                    actor=performed_by,
                )
            else:
                exact += 1

            recorded += 1
            net_var_dollars += variance * landed_cost

        cursor.execute(
            "SELECT COUNT(*) FROM cycle_count_items WHERE book_id = ? AND counted_qty IS NULL",
            (target_id,),
        )
        remaining = int(cursor.fetchone()[0])
        new_status = 'OPEN'
        if remaining == 0:
            new_status = 'COMPLETED'
            completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                "UPDATE cycle_count_books SET status = 'COMPLETED', completed_at = ? WHERE book_id = ?",
                (completed_at, target_id),
            )

        connection.commit()
        return {
            'ok': True,
            'book_id': target_id,
            'status': new_status,
            'recorded_count': recorded,
            'exact_matches': exact,
            'remaining_items': remaining,
            'accuracy_pct': round((exact / recorded) * 100.0, 1) if recorded else 0.0,
            'net_variance_dollars': round(net_var_dollars, 2),
            'warnings': warnings,
            'message': f"Recorded {recorded} count(s) on Book #{target_id} (Status: {new_status}).",
        }
    except sqlite3.Error as e:
        if connection:
            connection.rollback()
        return {'ok': False, 'message': f"Database error: {e}"}
    finally:
        if connection:
            connection.close()

