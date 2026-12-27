"""
Business Analysis & KPI Dashboard Module.

Provides executive business intelligence across sales margins, landed COGS,
historical trends, inventory valuation, accounts receivable aging, vendor
purchasing freight spend, and physical audit accuracy.

Architecture (Web-App Ready):
    - **Service Layer:** Pure functions (`get_*`, `export_rows_to_csv`) accepting
      plain filter parameters and returning JSON-serializable `dict` / `list[dict]`
      payloads with zero `input()` or `print()` calls, ready to mount directly
      behind FastAPI/REST endpoints.
    - **CLI Presentation Layer:** Thin terminal formatting wrappers (`display_*`,
      `export_report_interactive`, `analytics_menu`) built on top of the service layer.
"""

import csv
import os
import sqlite3
from datetime import datetime, timedelta
import database

REPORTS_DIR = os.path.join(database.PROJECT_ROOT, 'reports')


# =============================================================================
# PURE SERVICE LAYER (JSON-SERIALIZABLE, ZERO CLI I/O)
# =============================================================================

def _validate_iso_date(date_text, field_name='date'):
    """Validate an optional ISO-8601 date string (`YYYY-MM-DD`)."""
    if date_text is None or str(date_text).strip() == '':
        return None
    cleaned = str(date_text).strip()
    try:
        datetime.strptime(cleaned, '%Y-%m-%d')
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name} '{cleaned}'. Use YYYY-MM-DD format.") from exc
    return cleaned


def _build_date_clause(column_expr, start_date=None, end_date=None):
    """Build SQL predicate fragments and params for optional inclusive date bounds."""
    start_clean = _validate_iso_date(start_date, 'start_date')
    end_clean = _validate_iso_date(end_date, 'end_date')
    clauses = []
    params = []
    if start_clean:
        clauses.append(f"{column_expr} >= ?")
        params.append(start_clean)
    if end_clean:
        clauses.append(f"{column_expr} <= ?")
        params.append(end_clean)
    return clauses, params


def _safe_pct(numerator, denominator):
    """Compute a percentage rounded to 1 decimal place, returning 0.0 when denominator <= 0."""
    if not denominator or denominator <= 0:
        return 0.0
    return round((float(numerator) / float(denominator)) * 100.0, 1)


def _pct_change(current, prior):
    """Compute percent change from `prior` to `current`, returning None when `prior <= 0`."""
    if prior is None or float(prior) <= 0:
        return None if not current else 100.0
    return round(((float(current) - float(prior)) / float(prior)) * 100.0, 1)


def resolve_period_window(period='all', as_of_date=None):
    """
    Resolve a named KPI reporting period into inclusive ISO date bounds.

    Supported periods: `'all'`, `'daily'`, `'weekly'`, `'monthly'`,
    `'quarterly'`, `'fiscal_year'`, and `'yoy'` (current YTD vs. prior-year YTD).

    Returns:
        tuple[str | None, str | None, str | None, str | None]:
            `(start_date, end_date, prior_start_date, prior_end_date)`.
    """
    key = (period or 'all').strip().lower()
    if key in ('', 'all'):
        return None, None, None, None

    if as_of_date:
        ref_str = _validate_iso_date(as_of_date, 'as_of_date')
        ref = datetime.strptime(ref_str, '%Y-%m-%d')
    else:
        ref = datetime.now()
    end_str = ref.strftime('%Y-%m-%d')

    if key == 'daily':
        return end_str, end_str, None, None
    if key == 'weekly':
        start = ref - timedelta(days=6)
        return start.strftime('%Y-%m-%d'), end_str, None, None
    if key == 'monthly':
        start = ref.replace(day=1)
        return start.strftime('%Y-%m-%d'), end_str, None, None
    if key == 'quarterly':
        q_month = ((ref.month - 1) // 3) * 3 + 1
        start = ref.replace(month=q_month, day=1)
        return start.strftime('%Y-%m-%d'), end_str, None, None
    if key == 'fiscal_year':
        start = ref.replace(month=1, day=1)
        return start.strftime('%Y-%m-%d'), end_str, None, None
    if key == 'yoy':
        start = ref.replace(month=1, day=1)
        prior_start = start.replace(year=start.year - 1)
        try:
            prior_end = ref.replace(year=ref.year - 1)
        except ValueError:
            prior_end = ref.replace(year=ref.year - 1, day=28)
        return (
            start.strftime('%Y-%m-%d'),
            end_str,
            prior_start.strftime('%Y-%m-%d'),
            prior_end.strftime('%Y-%m-%d'),
        )
    raise ValueError(
        f"Invalid period '{period}'. Choose all, daily, weekly, monthly, quarterly, fiscal_year, or yoy."
    )


def get_executive_kpis(start_date=None, end_date=None, period=None, as_of_date=None):
    """
    Compute cross-functional executive KPIs covering sales, stock, fulfillment, AR, POs, and audits.

    Args:
        start_date (str | None): Optional inclusive start date (`'YYYY-MM-DD'`) for order metrics.
        end_date (str | None): Optional inclusive end date (`'YYYY-MM-DD'`) for order metrics.
        period (str | None): Optional named window (`'daily'`, `'weekly'`, `'monthly'`, `'quarterly'`, `'fiscal_year'`, `'yoy'`).
        as_of_date (str | None): Optional anchor date (`'YYYY-MM-DD'`) when using `period`.

    Returns:
        dict: Flat JSON-serializable KPI snapshot across all WMS domains.
    """
    prior_start = prior_end = None
    if period and str(period).strip().lower() != 'all':
        start_date, end_date, prior_start, prior_end = resolve_period_window(period, as_of_date=as_of_date)

    date_clauses, date_params = _build_date_clause('o.order_date', start_date, end_date)
    order_where = f"WHERE {' AND '.join(date_clauses)}" if date_clauses else ""

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()

        # 1. Order counts by lifecycle status
        cursor.execute(f"""
            SELECT
                COUNT(*) AS all_orders,
                COALESCE(SUM(CASE WHEN o.order_status != 'CANCELLED' THEN 1 ELSE 0 END), 0) AS active_sales_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'SHIPPED' THEN 1 ELSE 0 END), 0) AS shipped_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'ALLOCATED' THEN 1 ELSE 0 END), 0) AS open_allocated_orders,
                COALESCE(SUM(CASE WHEN o.order_status = 'CANCELLED' THEN 1 ELSE 0 END), 0) AS cancelled_orders,
                AVG(
                    CASE WHEN o.order_status = 'SHIPPED' AND o.shipped_date IS NOT NULL
                    THEN julianday(o.shipped_date) - julianday(o.order_date)
                    END
                ) AS avg_days_to_ship
            FROM orders o
            {order_where}
        """, tuple(date_params))
        ord_stats = cursor.fetchone()

        # 2. Revenue, Landed COGS, Gross Profit (non-cancelled orders only)
        sales_clauses = ["o.order_status != 'CANCELLED'"] + date_clauses
        cursor.execute(f"""
            SELECT
                COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS total_revenue,
                COALESCE(SUM(oi.quantity * oi.cost_at_sale), 0.0) AS total_landed_cogs
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            WHERE {' AND '.join(sales_clauses)}
        """, tuple(date_params))
        fin_stats = cursor.fetchone()

        total_orders = int(ord_stats['active_sales_orders'] or 0)
        total_revenue = round(float(fin_stats['total_revenue'] or 0.0), 2)
        total_cogs = round(float(fin_stats['total_landed_cogs'] or 0.0), 2)
        gross_profit = round(total_revenue - total_cogs, 2)
        avg_order_value = round(total_revenue / total_orders, 2) if total_orders > 0 else 0.0
        avg_days = (
            round(float(ord_stats['avg_days_to_ship']), 1)
            if ord_stats['avg_days_to_ship'] is not None
            else None
        )

        # 3. Open allocated fulfillment readiness (current live warehouse floor)
        cursor.execute("""
            SELECT
                o.invoice_number,
                MIN(CASE WHEN i.quantity_on_hand >= oi.quantity THEN 1 ELSE 0 END) AS is_ready
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            JOIN inventory_status i ON oi.product_id = i.product_id
            WHERE o.order_status = 'ALLOCATED'
            GROUP BY o.invoice_number
        """)
        open_readiness = cursor.fetchall()
        ready_orders = sum(1 for r in open_readiness if r['is_ready'] == 1)
        awaiting_orders = len(open_readiness) - ready_orders
        fill_rate = 100.0 if not open_readiness else _safe_pct(ready_orders, len(open_readiness))

        # 4. Inventory valuation & health
        cursor.execute("""
            SELECT
                COUNT(*) AS total_skus,
                COALESCE(SUM(i.quantity_on_hand), 0) AS total_on_hand,
                COALESCE(SUM(i.quantity_allocated), 0) AS total_allocated,
                COALESCE(SUM(i.quantity_incoming), 0) AS total_incoming,
                COALESCE(SUM(i.quantity_on_hand * (COALESCE(p.base_cost, 0.0) + COALESCE(p.avg_freight_cost, 0.0))), 0.0) AS asset_value,
                COALESCE(SUM(CASE WHEN i.quantity_on_hand = 0 THEN 1 ELSE 0 END), 0) AS out_of_stock_skus,
                COALESCE(SUM(CASE WHEN (i.quantity_on_hand - i.quantity_allocated + i.quantity_incoming) < i.reorder_point THEN 1 ELSE 0 END), 0) AS low_stock_skus
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
        """)
        inv_stats = cursor.fetchone()

        # 5. Accounts Receivable & Credit Utilization (excluding Guest #0)
        cursor.execute("""
            SELECT
                COALESCE(SUM(unpaid_balance), 0.0) AS total_receivables,
                COALESCE(SUM(credit_limit), 0.0) AS total_credit_extended
            FROM customers
            WHERE account_number != 0
        """)
        ar_stats = cursor.fetchone()
        total_ar = round(float(ar_stats['total_receivables'] or 0.0), 2)
        total_credit = round(float(ar_stats['total_credit_extended'] or 0.0), 2)

        # 6. Purchasing spend & freight share (non-cancelled POs)
        cursor.execute("""
            SELECT
                COUNT(DISTINCT CASE WHEN po.status IN ('OPEN', 'PARTIAL') THEN po.po_number END) AS active_pos,
                COALESCE(SUM(po.total_freight_cost), 0.0) AS freight_spend
            FROM purchase_orders po
            WHERE po.status != 'CANCELLED'
        """)
        po_hdr = cursor.fetchone()
        cursor.execute("""
            SELECT COALESCE(SUM(pi.quantity_ordered * pi.unit_cost), 0.0) AS merch_spend
            FROM po_items pi
            JOIN purchase_orders po ON pi.po_number = po.po_number
            WHERE po.status != 'CANCELLED'
        """)
        po_merch = float(cursor.fetchone()['merch_spend'] or 0.0)
        po_freight = float(po_hdr['freight_spend'] or 0.0)

        # 7. Cycle Count accuracy & net variance dollars
        cursor.execute("""
            SELECT
                COUNT(*) AS total_audited,
                COALESCE(SUM(CASE WHEN variance = 0 THEN 1 ELSE 0 END), 0) AS exact_matches,
                COALESCE(SUM(COALESCE(variance, 0) * COALESCE(unit_landed_cost, 0.0)), 0.0) AS net_var_dollars
            FROM cycle_count_items
            WHERE counted_qty IS NOT NULL
        """)
        audit_stats = cursor.fetchone()

        result = {
            'date_range': {
                'start_date': _validate_iso_date(start_date, 'start_date'),
                'end_date': _validate_iso_date(end_date, 'end_date'),
            },
            'period': (period or 'all').strip().lower(),
            'total_orders': total_orders,
            'shipped_orders': int(ord_stats['shipped_orders'] or 0),
            'open_allocated_orders': int(ord_stats['open_allocated_orders'] or 0),
            'cancelled_orders': int(ord_stats['cancelled_orders'] or 0),
            'total_revenue': total_revenue,
            'total_landed_cogs': total_cogs,
            'gross_profit': gross_profit,
            'gross_margin_pct': _safe_pct(gross_profit, total_revenue),
            'average_order_value': avg_order_value,
            'total_skus': int(inv_stats['total_skus'] or 0),
            'total_units_on_hand': int(inv_stats['total_on_hand'] or 0),
            'total_units_allocated': int(inv_stats['total_allocated'] or 0),
            'total_units_incoming': int(inv_stats['total_incoming'] or 0),
            'inventory_asset_value': round(float(inv_stats['asset_value'] or 0.0), 2),
            'out_of_stock_skus': int(inv_stats['out_of_stock_skus'] or 0),
            'low_stock_skus': int(inv_stats['low_stock_skus'] or 0),
            'ready_to_ship_orders': ready_orders,
            'awaiting_stock_orders': awaiting_orders,
            'order_fill_rate_pct': fill_rate,
            'avg_days_to_ship': avg_days,
            'total_receivables': total_ar,
            'total_credit_extended': total_credit,
            'credit_utilization_pct': _safe_pct(total_ar, total_credit),
            'active_pos': int(po_hdr['active_pos'] or 0),
            'total_po_merchandise_spend': round(po_merch, 2),
            'total_po_freight_spend': round(po_freight, 2),
            'freight_pct_of_landed': _safe_pct(po_freight, po_merch + po_freight),
            'total_audited_skus': int(audit_stats['total_audited'] or 0),
            'cycle_count_accuracy_pct': _safe_pct(audit_stats['exact_matches'], audit_stats['total_audited']),
            'net_audit_variance_dollars': round(float(audit_stats['net_var_dollars'] or 0.0), 2),
        }
        if prior_start and prior_end:
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT o.invoice_number) AS prior_orders,
                    COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS prior_revenue,
                    COALESCE(SUM(oi.quantity * (oi.price_at_sale - oi.cost_at_sale)), 0.0) AS prior_profit
                FROM orders o
                JOIN order_items oi ON o.invoice_number = oi.invoice_number
                WHERE o.order_status != 'CANCELLED' AND o.order_date >= ? AND o.order_date <= ?
            """, (prior_start, prior_end))
            p_row = cursor.fetchone()
            p_orders = int(p_row['prior_orders'] or 0)
            p_rev = round(float(p_row['prior_revenue'] or 0.0), 2)
            p_prof = round(float(p_row['prior_profit'] or 0.0), 2)
            result['yoy_comparison'] = {
                'prior_start_date': prior_start,
                'prior_end_date': prior_end,
                'prior_orders': p_orders,
                'prior_revenue': p_rev,
                'prior_gross_profit': p_prof,
                'revenue_delta_pct': _pct_change(total_revenue, p_rev),
                'profit_delta_pct': _pct_change(gross_profit, p_prof),
                'orders_delta_pct': _pct_change(total_orders, p_orders),
            }
        return result
    finally:
        connection.close()


def get_gross_margin_breakdown(group_by='category', start_date=None, end_date=None, limit=None):
    """
    Aggregate revenue, landed COGS, gross profit, and margin % by business dimension.

    Excludes `'CANCELLED'` orders so financial totals reflect active/shipped revenue.

    Args:
        group_by (str): One of `'category'`, `'brand'`, `'sku'`, or `'customer'`.
        start_date (str | None): Optional inclusive start date (`'YYYY-MM-DD'`).
        end_date (str | None): Optional inclusive end date (`'YYYY-MM-DD'`).
        limit (int | None): Optional positive row cap.

    Returns:
        list[dict]: Sorted margin rows ordered by `gross_profit DESC, revenue DESC`.
    """
    dim = (group_by or '').strip().lower()
    group_specs = {
        'category': ("c.category_id", "c.category_name"),
        'brand': ("b.brand_id", "b.brand_name"),
        'sku': ("p.product_id", "b.brand_name || ' ' || p.product_name || ' (' || p.sub_type || ')'"),
        'customer': ("o.account_number", "COALESCE(cust.customer_name, 'GUEST')"),
    }
    if dim not in group_specs:
        raise ValueError(f"Invalid group_by '{group_by}'. Choose one of: category, brand, sku, customer.")

    key_expr, label_expr = group_specs[dim]
    date_clauses, date_params = _build_date_clause('o.order_date', start_date, end_date)
    clauses = ["o.order_status != 'CANCELLED'"] + date_clauses

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        sql = f"""
            SELECT
                {key_expr} AS group_key,
                {label_expr} AS label,
                COUNT(DISTINCT o.invoice_number) AS order_count,
                COALESCE(SUM(oi.quantity), 0.0) AS units_sold,
                COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS revenue,
                COALESCE(SUM(oi.quantity * oi.cost_at_sale), 0.0) AS landed_cogs
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            JOIN products p ON oi.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            LEFT JOIN customers cust ON o.account_number = cust.account_number
            WHERE {' AND '.join(clauses)}
            GROUP BY {key_expr}, {label_expr}
            ORDER BY (SUM(oi.quantity * oi.price_at_sale) - SUM(oi.quantity * oi.cost_at_sale)) DESC,
                     SUM(oi.quantity * oi.price_at_sale) DESC
        """
        cursor.execute(sql, tuple(date_params))
        rows = []
        for r in cursor.fetchall():
            revenue = round(float(r['revenue'] or 0.0), 2)
            cogs = round(float(r['landed_cogs'] or 0.0), 2)
            profit = round(revenue - cogs, 2)
            rows.append({
                'group_key': r['group_key'],
                'label': r['label'],
                'order_count': int(r['order_count'] or 0),
                'units_sold': round(float(r['units_sold'] or 0.0), 2),
                'revenue': revenue,
                'landed_cogs': cogs,
                'gross_profit': profit,
                'margin_pct': _safe_pct(profit, revenue),
            })
        if limit is not None and int(limit) > 0:
            rows = rows[:int(limit)]
        return rows
    finally:
        connection.close()


def get_monthly_sales_trend(start_date=None, end_date=None):
    """
    Compute chronological monthly rollups of revenue, landed COGS, profit, and order count.

    Args:
        start_date (str | None): Optional inclusive start date (`'YYYY-MM-DD'`).
        end_date (str | None): Optional inclusive end date (`'YYYY-MM-DD'`).

    Returns:
        list[dict]: Monthly trend dictionaries ordered ascending by `'YYYY-MM'`.
    """
    date_clauses, date_params = _build_date_clause('o.order_date', start_date, end_date)
    clauses = ["o.order_status != 'CANCELLED'", "o.order_date IS NOT NULL"] + date_clauses

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute(f"""
            SELECT
                substr(o.order_date, 1, 7) AS month,
                COUNT(DISTINCT o.invoice_number) AS order_count,
                COALESCE(SUM(oi.quantity), 0.0) AS units_sold,
                COALESCE(SUM(oi.quantity * oi.price_at_sale), 0.0) AS revenue,
                COALESCE(SUM(oi.quantity * oi.cost_at_sale), 0.0) AS landed_cogs
            FROM orders o
            JOIN order_items oi ON o.invoice_number = oi.invoice_number
            WHERE {' AND '.join(clauses)}
            GROUP BY substr(o.order_date, 1, 7)
            ORDER BY month ASC
        """, tuple(date_params))
        results = []
        for r in cursor.fetchall():
            revenue = round(float(r['revenue'] or 0.0), 2)
            cogs = round(float(r['landed_cogs'] or 0.0), 2)
            profit = round(revenue - cogs, 2)
            results.append({
                'month': r['month'],
                'order_count': int(r['order_count'] or 0),
                'units_sold': round(float(r['units_sold'] or 0.0), 2),
                'revenue': revenue,
                'landed_cogs': cogs,
                'gross_profit': profit,
                'margin_pct': _safe_pct(profit, revenue),
            })
        return results
    finally:
        connection.close()


def get_inventory_valuation_and_movers(top_n=10):
    """
    Analyze landed inventory asset value, top revenue movers, dead stock, and backorders.

    Args:
        top_n (int): Maximum rows to return for `top_movers` and `dead_stock` (default 10).

    Returns:
        dict: `{summary, by_category, top_movers, dead_stock, backorder_exposure}`.
    """
    cap = max(1, int(top_n or 10))
    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()

        # Valuation summary
        cursor.execute("""
            SELECT
                COUNT(*) AS total_skus,
                COALESCE(SUM(i.quantity_on_hand), 0) AS total_units_on_hand,
                COALESCE(SUM(i.quantity_on_hand * COALESCE(p.base_cost, 0.0)), 0.0) AS total_base_value,
                COALESCE(SUM(i.quantity_on_hand * COALESCE(p.avg_freight_cost, 0.0)), 0.0) AS total_freight_value
            FROM products p
            JOIN inventory_status i ON p.product_id = i.product_id
        """)
        s = cursor.fetchone()
        base_val = round(float(s['total_base_value'] or 0.0), 2)
        freight_val = round(float(s['total_freight_value'] or 0.0), 2)
        summary = {
            'total_skus': int(s['total_skus'] or 0),
            'total_units_on_hand': int(s['total_units_on_hand'] or 0),
            'total_base_value': base_val,
            'total_freight_value': freight_val,
            'total_landed_value': round(base_val + freight_val, 2),
        }

        # Asset valuation by category
        cursor.execute("""
            SELECT
                c.category_name AS category,
                COUNT(*) AS sku_count,
                COALESCE(SUM(i.quantity_on_hand), 0) AS units_on_hand,
                COALESCE(SUM(i.quantity_on_hand * (COALESCE(p.base_cost, 0.0) + COALESCE(p.avg_freight_cost, 0.0))), 0.0) AS landed_value
            FROM products p
            JOIN sub_categories sc ON p.sub_category_id = sc.sub_category_id
            JOIN categories c ON sc.category_id = c.category_id
            JOIN inventory_status i ON p.product_id = i.product_id
            GROUP BY c.category_id, c.category_name
            ORDER BY landed_value DESC
        """)
        by_category = [
            {
                'category': r['category'],
                'sku_count': int(r['sku_count']),
                'units_on_hand': int(r['units_on_hand']),
                'landed_value': round(float(r['landed_value'] or 0.0), 2),
            }
            for r in cursor.fetchall()
        ]

        # Top movers (non-cancelled sales > 0)
        cursor.execute("""
            SELECT
                p.product_id,
                b.brand_name AS brand,
                p.product_name,
                p.sub_type,
                SUM(oi.quantity) AS units_sold,
                SUM(oi.quantity * oi.price_at_sale) AS revenue,
                SUM(oi.quantity * (oi.price_at_sale - oi.cost_at_sale)) AS gross_profit,
                i.quantity_on_hand AS on_hand
            FROM order_items oi
            JOIN orders o ON oi.invoice_number = o.invoice_number
            JOIN products p ON oi.product_id = p.product_id
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE o.order_status != 'CANCELLED'
            GROUP BY p.product_id
            ORDER BY revenue DESC, units_sold DESC
            LIMIT ?
        """, (cap,))
        top_movers = [
            {
                'product_id': int(r['product_id']),
                'brand': r['brand'],
                'product_name': r['product_name'],
                'sub_type': r['sub_type'],
                'units_sold': round(float(r['units_sold'] or 0.0), 2),
                'revenue': round(float(r['revenue'] or 0.0), 2),
                'gross_profit': round(float(r['gross_profit'] or 0.0), 2),
                'on_hand': int(r['on_hand'] or 0),
            }
            for r in cursor.fetchall()
        ]

        # Dead stock (on hand > 0 with zero non-cancelled sales)
        cursor.execute("""
            SELECT
                p.product_id,
                b.brand_name AS brand,
                p.product_name,
                p.sub_type,
                i.quantity_on_hand AS on_hand,
                ROUND(i.quantity_on_hand * (COALESCE(p.base_cost, 0.0) + COALESCE(p.avg_freight_cost, 0.0)), 2) AS landed_value
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE i.quantity_on_hand > 0
              AND NOT EXISTS (
                  SELECT 1
                  FROM order_items oi
                  JOIN orders o ON oi.invoice_number = o.invoice_number
                  WHERE oi.product_id = p.product_id AND o.order_status != 'CANCELLED'
              )
            ORDER BY landed_value DESC, p.product_id ASC
            LIMIT ?
        """, (cap,))
        dead_stock = [
            {
                'product_id': int(r['product_id']),
                'brand': r['brand'],
                'product_name': r['product_name'],
                'sub_type': r['sub_type'],
                'on_hand': int(r['on_hand']),
                'landed_value': round(float(r['landed_value'] or 0.0), 2),
            }
            for r in cursor.fetchall()
        ]

        # Backorder exposure (allocated > on_hand)
        cursor.execute("""
            SELECT
                p.product_id,
                b.brand_name AS brand,
                p.product_name,
                p.sub_type,
                i.quantity_on_hand AS on_hand,
                i.quantity_allocated AS allocated,
                (i.quantity_allocated - i.quantity_on_hand) AS deficit,
                i.quantity_incoming AS incoming,
                i.expected_restock_date AS restock_date
            FROM products p
            JOIN brands b ON p.brand_id = b.brand_id
            JOIN inventory_status i ON p.product_id = i.product_id
            WHERE (i.quantity_on_hand - i.quantity_allocated) < 0
            ORDER BY deficit DESC, p.product_id ASC
        """)
        backorder_exposure = [
            {
                'product_id': int(r['product_id']),
                'brand': r['brand'],
                'product_name': r['product_name'],
                'sub_type': r['sub_type'],
                'on_hand': int(r['on_hand']),
                'allocated': int(r['allocated']),
                'deficit': int(r['deficit']),
                'incoming': int(r['incoming'] or 0),
                'restock_date': r['restock_date'],
            }
            for r in cursor.fetchall()
        ]

        return {
            'summary': summary,
            'by_category': by_category,
            'top_movers': top_movers,
            'dead_stock': dead_stock,
            'backorder_exposure': backorder_exposure,
        }
    finally:
        connection.close()


def get_ar_credit_report(as_of_date=None):
    """
    Evaluate Accounts Receivable balances, credit utilization %, and payment aging.

    Args:
        as_of_date (str | None): Optional reference date (`'YYYY-MM-DD'`); defaults to today.

    Returns:
        dict: `{summary, accounts}` excluding Guest account `#0`.
    """
    ref_str = _validate_iso_date(as_of_date, 'as_of_date') or datetime.now().strftime('%Y-%m-%d')
    ref_dt = datetime.strptime(ref_str, '%Y-%m-%d')

    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()
        cursor.execute("""
            SELECT account_number, customer_name, credit_limit, unpaid_balance, last_payment_date
            FROM customers
            WHERE account_number != 0
            ORDER BY unpaid_balance DESC, account_number ASC
        """)

        accounts = []
        total_ar = 0.0
        total_limit = 0.0
        high_risk_count = 0

        for r in cursor.fetchall():
            bal = round(float(r['unpaid_balance'] or 0.0), 2)
            limit = round(float(r['credit_limit'] or 0.0), 2)
            util = _safe_pct(bal, limit)
            high_risk = util >= 80.0
            if high_risk:
                high_risk_count += 1
            total_ar += bal
            total_limit += limit

            last_pay = r['last_payment_date']
            days_since = None
            if bal <= 0:
                bucket = 'CURRENT'
            elif not last_pay:
                bucket = 'NO PAYMENT'
            else:
                try:
                    pay_dt = datetime.strptime(last_pay.split()[0], '%Y-%m-%d')
                    days_since = max(0, (ref_dt - pay_dt).days)
                    if days_since <= 30:
                        bucket = '0-30d'
                    elif days_since <= 60:
                        bucket = '31-60d'
                    elif days_since <= 90:
                        bucket = '61-90d'
                    else:
                        bucket = '90+d'
                except ValueError:
                    bucket = 'NO PAYMENT'

            accounts.append({
                'account_number': int(r['account_number']),
                'customer_name': r['customer_name'],
                'credit_limit': limit,
                'unpaid_balance': bal,
                'utilization_pct': util,
                'last_payment_date': last_pay,
                'days_since_last_payment': days_since,
                'aging_bucket': bucket,
                'high_risk': high_risk,
            })

        accounts.sort(key=lambda a: (-a['unpaid_balance'], -a['utilization_pct'], a['account_number']))

        return {
            'summary': {
                'as_of_date': ref_str,
                'customer_count': len(accounts),
                'total_receivables': round(total_ar, 2),
                'total_credit_limit': round(total_limit, 2),
                'overall_utilization_pct': _safe_pct(total_ar, total_limit),
                'high_risk_count': high_risk_count,
            },
            'accounts': accounts,
        }
    finally:
        connection.close()


def get_purchasing_and_audit_kpis():
    """
    Aggregate vendor PO spend/freight ratios alongside cycle count accuracy and shrinkage.

    Returns:
        dict: `{vendors, purchasing_summary, audit_summary}`.
    """
    connection = database.get_connection(row_factory=True)
    try:
        cursor = connection.cursor()

        # Vendor-level non-cancelled PO spend
        cursor.execute("""
            SELECT
                b.brand_id,
                b.brand_name,
                COUNT(DISTINCT po.po_number) AS po_count,
                COUNT(DISTINCT CASE WHEN po.status IN ('OPEN', 'PARTIAL') THEN po.po_number END) AS active_pos,
                COUNT(DISTINCT CASE WHEN po.status = 'RECEIVED' THEN po.po_number END) AS received_pos,
                COALESCE(SUM(po_totals.merch_spend), 0.0) AS merchandise_spend,
                COALESCE(SUM(po.total_freight_cost), 0.0) AS freight_spend
            FROM purchase_orders po
            JOIN brands b ON po.brand_id = b.brand_id
            LEFT JOIN (
                SELECT po_number, SUM(quantity_ordered * unit_cost) AS merch_spend
                FROM po_items
                GROUP BY po_number
            ) po_totals ON po.po_number = po_totals.po_number
            WHERE po.status != 'CANCELLED'
            GROUP BY b.brand_id, b.brand_name
            ORDER BY (COALESCE(SUM(po_totals.merch_spend), 0.0) + COALESCE(SUM(po.total_freight_cost), 0.0)) DESC
        """)
        vendors = []
        tot_pos = 0
        tot_active = 0
        tot_received = 0
        tot_merch = 0.0
        tot_freight = 0.0

        for r in cursor.fetchall():
            merch = round(float(r['merchandise_spend'] or 0.0), 2)
            freight = round(float(r['freight_spend'] or 0.0), 2)
            landed = round(merch + freight, 2)
            po_cnt = int(r['po_count'] or 0)
            act_cnt = int(r['active_pos'] or 0)
            rec_cnt = int(r['received_pos'] or 0)

            tot_pos += po_cnt
            tot_active += act_cnt
            tot_received += rec_cnt
            tot_merch += merch
            tot_freight += freight

            vendors.append({
                'brand_id': int(r['brand_id']),
                'brand_name': r['brand_name'],
                'po_count': po_cnt,
                'active_pos': act_cnt,
                'received_pos': rec_cnt,
                'merchandise_spend': merch,
                'freight_spend': freight,
                'landed_spend': landed,
                'freight_pct': _safe_pct(freight, landed),
            })

        purchasing_summary = {
            'total_pos': tot_pos,
            'active_pos': tot_active,
            'received_pos': tot_received,
            'total_merchandise_spend': round(tot_merch, 2),
            'total_freight_spend': round(tot_freight, 2),
            'total_landed_spend': round(tot_merch + tot_freight, 2),
            'freight_pct': _safe_pct(tot_freight, tot_merch + tot_freight),
        }

        # Cycle Count & shrinkage summary
        cursor.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END), 0) AS open_books,
                COALESCE(SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END), 0) AS completed_books
            FROM cycle_count_books
        """)
        b_stats = cursor.fetchone()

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
        i_stats = cursor.fetchone()
        surplus_dollars = round(float(i_stats['surplus_dollars'] or 0.0), 2)
        shrink_dollars = round(float(i_stats['shrink_dollars'] or 0.0), 2)

        audit_summary = {
            'open_books': int(b_stats['open_books'] or 0),
            'completed_books': int(b_stats['completed_books'] or 0),
            'total_counted': int(i_stats['total_counted'] or 0),
            'exact_matches': int(i_stats['exact_matches'] or 0),
            'accuracy_pct': _safe_pct(i_stats['exact_matches'], i_stats['total_counted']),
            'surplus_units': int(i_stats['surplus_units'] or 0),
            'surplus_dollars': surplus_dollars,
            'shrinkage_units': int(i_stats['shrink_units'] or 0),
            'shrinkage_dollars': shrink_dollars,
            'net_variance_dollars': round(surplus_dollars - shrink_dollars, 2),
        }

        return {
            'vendors': vendors,
            'purchasing_summary': purchasing_summary,
            'audit_summary': audit_summary,
        }
    finally:
        connection.close()


def export_rows_to_csv(rows, filename, output_dir=None):
    """
    Write a list of flat dictionary rows to a UTF-8 CSV file.

    Args:
        rows (list[dict]): Non-empty list of report rows sharing uniform keys.
        filename (str): Output filename (e.g., `'margin_by_category.csv'`).
        output_dir (str | None): Optional target directory; defaults to `REPORTS_DIR`.

    Returns:
        str | None: Full path to the created CSV file, or None when `rows` is empty.
    """
    if not rows:
        return None
    target_dir = output_dir or REPORTS_DIR
    os.makedirs(target_dir, exist_ok=True)
    safe_name = filename if filename.lower().endswith('.csv') else f"{filename}.csv"
    out_path = os.path.join(target_dir, safe_name)

    with open(out_path, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return out_path


# =============================================================================
# CLI PRESENTATION LAYER
# =============================================================================

def display_executive_dashboard(start_date=None, end_date=None):
    """Render the executive KPI overview scorecard to the terminal."""
    try:
        kpis = get_executive_kpis(start_date=start_date, end_date=end_date)
    except (sqlite3.Error, ValueError) as e:
        print(f"[!] Analytics Error: {e}")
        return

    print("\n" + "=" * 78)
    print(f"{'EXECUTIVE WMS & FINANCIAL KPI DASHBOARD':^78}")
    print("=" * 78)
    print(f" SALES & PROFITABILITY (Non-Cancelled Orders)")
    print(f"   Orders       : {kpis['total_orders']} total ({kpis['shipped_orders']} shipped | {kpis['open_allocated_orders']} allocated | {kpis['cancelled_orders']} cancelled)")
    print(f"   Revenue      : ${kpis['total_revenue']:,.2f} | Avg Order Value: ${kpis['average_order_value']:,.2f}")
    print(f"   Landed COGS  : ${kpis['total_landed_cogs']:,.2f} | Gross Profit: ${kpis['gross_profit']:,.2f} ({kpis['gross_margin_pct']:.1f}%)")
    print("-" * 78)
    print(f" INVENTORY HEALTH & VALUATION")
    print(f"   Catalog SKUs : {kpis['total_skus']} ({kpis['out_of_stock_skus']} out-of-stock | {kpis['low_stock_skus']} below reorder pt)")
    print(f"   Units        : {kpis['total_units_on_hand']:,} on-hand | {kpis['total_units_allocated']:,} allocated | {kpis['total_units_incoming']:,} incoming")
    print(f"   Asset Value  : ${kpis['inventory_asset_value']:,.2f} (Fully Landed Cost)")
    print("-" * 78)
    print(f" FULFILLMENT, RECEIVABLES, PURCHASING & AUDITS")
    avg_ship = f"{kpis['avg_days_to_ship']:.1f} days" if kpis['avg_days_to_ship'] is not None else "N/A"
    print(f"   Fill Rate    : {kpis['order_fill_rate_pct']:.1f}% ({kpis['ready_to_ship_orders']} ready | {kpis['awaiting_stock_orders']} awaiting stock) | Avg Ship: {avg_ship}")
    print(f"   AR / Credit  : ${kpis['total_receivables']:,.2f} / ${kpis['total_credit_extended']:,.2f} ({kpis['credit_utilization_pct']:.1f}% utilized)")
    print(f"   Purchasing   : {kpis['active_pos']} active POs | Spend: ${kpis['total_po_merchandise_spend']:,.2f} + ${kpis['total_po_freight_spend']:,.2f} freight ({kpis['freight_pct_of_landed']:.1f}%)")
    print(f"   Audit Health : {kpis['cycle_count_accuracy_pct']:.1f}% accuracy ({kpis['total_audited_skus']} audited) | Net Var: ${kpis['net_audit_variance_dollars']:+,.2f}")
    print("=" * 78 + "\n")


def display_margin_report(group_by='category', start_date=None, end_date=None, limit=None):
    """Display gross profit and margin breakdown table for the requested dimension."""
    try:
        rows = get_gross_margin_breakdown(group_by=group_by, start_date=start_date, end_date=end_date, limit=limit)
    except (sqlite3.Error, ValueError) as e:
        print(f"[!] Analytics Error: {e}")
        return

    print(f"\n--- Gross Profit & Margin by {group_by.title()} ---")
    if not rows:
        print("No sales records found for this filter.")
        return

    print(f"{'Label':<32} | {'Ord':>4} | {'Units':>7} | {'Revenue':>12} | {'COGS':>12} | {'Profit':>12} | {'Margin'}")
    print("-" * 98)
    for r in rows:
        print(
            f"{str(r['label'])[:32]:<32} | {r['order_count']:>4} | {r['units_sold']:>7g} | "
            f"${r['revenue']:>11,.2f} | ${r['landed_cogs']:>11,.2f} | ${r['gross_profit']:>11,.2f} | {r['margin_pct']:>5.1f}%"
        )


def display_monthly_trend(start_date=None, end_date=None):
    """Display chronological monthly sales and gross profit trend table."""
    try:
        rows = get_monthly_sales_trend(start_date=start_date, end_date=end_date)
    except (sqlite3.Error, ValueError) as e:
        print(f"[!] Analytics Error: {e}")
        return

    print("\n--- Monthly Sales & Profit Trend ---")
    if not rows:
        print("No sales records found for this filter.")
        return

    print(f"{'Month':<8} | {'Orders':>6} | {'Units':>8} | {'Revenue':>13} | {'COGS':>13} | {'Profit':>13} | {'Margin'}")
    print("-" * 82)
    for r in rows:
        print(
            f"{r['month']:<8} | {r['order_count']:>6} | {r['units_sold']:>8g} | "
            f"${r['revenue']:>12,.2f} | ${r['landed_cogs']:>12,.2f} | ${r['gross_profit']:>12,.2f} | {r['margin_pct']:>5.1f}%"
        )


def display_inventory_valuation_report(top_n=10):
    """Display landed inventory valuation, top movers, dead stock, and backorder exposure."""
    try:
        data = get_inventory_valuation_and_movers(top_n=top_n)
    except sqlite3.Error as e:
        print(f"[!] Analytics Error: {e}")
        return

    s = data['summary']
    print("\n--- Inventory Valuation & Stock Movers ---")
    print(
        f"Total SKUs: {s['total_skus']} | On-Hand Units: {s['total_units_on_hand']:,} | "
        f"Base: ${s['total_base_value']:,.2f} + Freight: ${s['total_freight_value']:,.2f} = "
        f"Landed Value: ${s['total_landed_value']:,.2f}"
    )

    print("\nValuation by Category:")
    for c in data['by_category']:
        print(f"  - {c['category']:<18} | {c['sku_count']:>3} SKUs | {c['units_on_hand']:>7,} units | ${c['landed_value']:>12,.2f}")

    print(f"\nTop {top_n} Revenue Movers:")
    if not data['top_movers']:
        print("  None recorded.")
    else:
        for m in data['top_movers']:
            print(f"  - #{m['product_id']} {m['product_name'][:26]:<26} | Sold: {m['units_sold']:>6g} | Rev: ${m['revenue']:>10,.2f} | Profit: ${m['gross_profit']:>10,.2f}")

    print(f"\nTop {top_n} Dead Stock Items (On-Hand > 0, Zero Sales):")
    if not data['dead_stock']:
        print("  None — every stocked SKU has sales history.")
    else:
        for d in data['dead_stock']:
            print(f"  - #{d['product_id']} {d['product_name'][:26]:<26} | On-Hand: {d['on_hand']:>5} | Value: ${d['landed_value']:>10,.2f}")

    print("\nBackorder Exposure (Allocated > On-Hand):")
    if not data['backorder_exposure']:
        print("  None — physical floor covers all allocations.")
    else:
        for b in data['backorder_exposure']:
            print(f"  - #{b['product_id']} {b['product_name'][:26]:<26} | Deficit: {b['deficit']:>4} | Incoming: {b['incoming']:>4} (ETA: {b['restock_date'] or 'TBD'})")


def display_ar_credit_report():
    """Display Accounts Receivable balances, utilization %, and aging buckets."""
    try:
        report = get_ar_credit_report()
    except sqlite3.Error as e:
        print(f"[!] Analytics Error: {e}")
        return

    s = report['summary']
    print("\n--- Accounts Receivable & Credit Risk Report ---")
    print(
        f"Accounts: {s['customer_count']} | Total AR: ${s['total_receivables']:,.2f} / "
        f"${s['total_credit_limit']:,.2f} ({s['overall_utilization_pct']:.1f}%) | "
        f"High-Risk (>=80%): {s['high_risk_count']}"
    )
    if not report['accounts']:
        print("No registered customer accounts found.")
        return

    print(f"{'Acct #':<7} | {'Customer':<24} | {'Balance':>12} | {'Limit':>12} | {'Util %':>7} | {'Aging':<10} | {'Risk'}")
    print("-" * 88)
    for a in report['accounts']:
        flag = "HIGH" if a['high_risk'] else "OK"
        print(
            f"{a['account_number']:<7} | {a['customer_name'][:24]:<24} | "
            f"${a['unpaid_balance']:>11,.2f} | ${a['credit_limit']:>11,.2f} | "
            f"{a['utilization_pct']:>6.1f}% | {a['aging_bucket']:<10} | {flag}"
        )


def display_purchasing_audit_report():
    """Display vendor PO spend/freight summary alongside cycle count audit health."""
    try:
        data = get_purchasing_and_audit_kpis()
    except sqlite3.Error as e:
        print(f"[!] Analytics Error: {e}")
        return

    ps = data['purchasing_summary']
    au = data['audit_summary']
    print("\n--- Vendor Purchasing & Audit KPIs ---")
    print(
        f"PO Totals: {ps['total_pos']} ({ps['active_pos']} active | {ps['received_pos']} received) | "
        f"Merch: ${ps['total_merchandise_spend']:,.2f} + Freight: ${ps['total_freight_spend']:,.2f} "
        f"({ps['freight_pct']:.1f}% of landed)"
    )
    if not data['vendors']:
        print("  No non-cancelled purchase orders recorded.")
    else:
        for v in data['vendors']:
            print(
                f"  - {v['brand_name'][:20]:<20} | POs: {v['po_count']:>2} | "
                f"Merch: ${v['merchandise_spend']:>10,.2f} | Freight: ${v['freight_spend']:>9,.2f} ({v['freight_pct']:.1f}%)"
            )

    print("\nCycle Count Audit Accuracy:")
    print(
        f"  Books: {au['open_books']} OPEN / {au['completed_books']} COMPLETED | "
        f"Audited: {au['total_counted']} SKUs | Accuracy: {au['accuracy_pct']:.1f}%"
    )
    print(
        f"  Surplus: +{au['surplus_units']} (${au['surplus_dollars']:,.2f}) | "
        f"Shrinkage: -{au['shrinkage_units']} (-${au['shrinkage_dollars']:,.2f}) | "
        f"Net: ${au['net_variance_dollars']:+,.2f}"
    )


def export_report_interactive(output_dir=None):
    """Prompt the user to pick an analytics dataset and export it to CSV."""
    print("\n--- Export Analytics Report to CSV ---")
    print("01: Margin by Category")
    print("02: Margin by Brand")
    print("03: Margin by SKU")
    print("04: Margin by Customer")
    print("05: Monthly Sales Trend")
    print("06: AR & Credit Risk Report")
    print("07: Vendor PO Spend Summary")
    print("08: Executive KPI Snapshot")

    choice = input("Select Report to Export: ").strip()
    dispatch = {
        '01': ('margin_by_category.csv', lambda: get_gross_margin_breakdown('category')),
        '02': ('margin_by_brand.csv', lambda: get_gross_margin_breakdown('brand')),
        '03': ('margin_by_sku.csv', lambda: get_gross_margin_breakdown('sku')),
        '04': ('margin_by_customer.csv', lambda: get_gross_margin_breakdown('customer')),
        '05': ('monthly_sales_trend.csv', get_monthly_sales_trend),
        '06': ('ar_credit_report.csv', lambda: get_ar_credit_report()['accounts']),
        '07': ('vendor_po_spend.csv', lambda: get_purchasing_and_audit_kpis()['vendors']),
        '08': ('executive_kpis.csv', lambda: [
            {k: v for k, v in get_executive_kpis().items() if k != 'date_range'}
        ]),
    }
    if choice not in dispatch:
        print("[!] Invalid report selection.")
        return None

    filename, loader = dispatch[choice]
    try:
        rows = loader()
    except sqlite3.Error as e:
        print(f"[!] Export Error: {e}")
        return None

    path = export_rows_to_csv(rows, filename, output_dir=output_dir)
    if not path:
        print("[-] No rows available to export.")
        return None
    print(f"[SUCCESS] Exported {len(rows)} row(s) to {path}")
    return path


def analytics_menu():
    """Display and handle the interactive Business Analysis & KPI Dashboard submenu."""
    while True:
        print("\n --- Business Analysis & KPI Dashboard ---")
        print("01: Executive KPI Dashboard")
        print("02: Gross Profit & Margin by Category")
        print("03: Gross Profit & Margin by Brand")
        print("04: Gross Profit & Margin by SKU (Top 20)")
        print("05: Gross Profit & Margin by Customer")
        print("06: Monthly Sales & Profit Trend")
        print("07: Inventory Valuation, Movers & Dead Stock")
        print("08: Accounts Receivable & Credit Risk")
        print("09: Vendor Purchasing & Audit KPIs")
        print("10: Export Report to CSV")
        print("99: Return to Main Menu")

        choice = input("\nEnter Selection: ").strip()
        match choice:
            case '01':
                display_executive_dashboard()
            case '02':
                display_margin_report('category')
            case '03':
                display_margin_report('brand')
            case '04':
                display_margin_report('sku', limit=20)
            case '05':
                display_margin_report('customer')
            case '06':
                display_monthly_trend()
            case '07':
                display_inventory_valuation_report()
            case '08':
                display_ar_credit_report()
            case '09':
                display_purchasing_audit_report()
            case '10':
                export_report_interactive()
            case '99':
                break
            case _:
                print("Invalid selection.")
