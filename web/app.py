"""
FastAPI REST API & Single-Page Web Application Server.

Wraps the WMS simulator's pure Python service layer behind role-scoped JSON
endpoints authenticated with HMAC-SHA256 bearer tokens (`web.auth_tokens`).
Serves the self-contained SPA frontend from `web/static/`.
"""

import csv
import io
import os
import sqlite3
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import analytics
import auditing
import auth
import catalog
import customers
import database
import estimators
import fulfillment
import logistics
import orders
import purchasing
import quotes
import warehouse

from web import schemas
from web.auth_tokens import (
    create_access_token,
    get_authenticated_user,
    require_permissions,
)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ensure local SQLite schema, rulebook seeds, and default Admin exist on startup."""
    database.initialize_local_database()
    yield


app = FastAPI(
    title='WMS Simulator API',
    version='2.0.0',
    description='Role-scoped REST API powering the Building Products WMS Simulator Web App.',
    lifespan=lifespan,
)


def _raise_if_failed(result: dict, http_status: int = status.HTTP_400_BAD_REQUEST):
    if not result.get('ok'):
        raise HTTPException(status_code=http_status, detail=result.get('message', 'Operation failed.'))
    return result


# =============================================================================
# HEALTH & AUTHENTICATION
# =============================================================================

@app.get('/api/health')
def health_check():
    """Public health probe reporting database reachability and schema status."""
    db_ok = True
    try:
        conn = database.get_connection()
        conn.execute('SELECT 1')
        conn.close()
    except sqlite3.Error:
        db_ok = False
    return {'status': 'ok' if db_ok else 'degraded', 'database_connected': db_ok}


@app.post('/api/auth/login')
def login(payload: schemas.LoginRequest):
    """Authenticate an active operator and issue a signed bearer token."""
    user = auth.authenticate_user(payload.username, payload.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid credentials or inactive account.',
        )
    token = create_access_token(user)
    role_perms = sorted(auth.ROLE_PERMISSIONS.get(user['role'], set()))
    return {'access_token': token, 'token_type': 'bearer', 'user': user, 'permissions': role_perms}


@app.get('/api/auth/me')
def get_me(user: dict = Depends(get_authenticated_user)):
    """Return the authenticated operator's profile, permissions, and valid display options."""
    role_perms = sorted(auth.ROLE_PERMISSIONS.get(user['role'], set()))
    return {
        'user': user,
        'permissions': role_perms,
        'valid_themes': list(auth.VALID_THEMES),
        'valid_color_vision_modes': list(auth.VALID_COLOR_VISION_MODES),
    }


@app.patch('/api/auth/preferences')
def api_update_display_preferences(
    payload: schemas.UpdateDisplayPreferencesRequest,
    user: dict = Depends(get_authenticated_user),
):
    """Persist theme and color-vision accessibility preferences for the authenticated user."""
    return _raise_if_failed(auth.update_user_display_preferences(
        user['username'],
        theme_preference=payload.theme_preference,
        color_vision_mode=payload.color_vision_mode,
    ))


@app.post('/api/auth/change-password')
def api_change_own_password(
    payload: schemas.ChangeOwnPasswordRequest,
    user: dict = Depends(get_authenticated_user),
):
    """Allow any logged-in user to change their own password after verifying current password."""
    return _raise_if_failed(auth.change_own_password(
        user['username'], payload.current_password, payload.new_password
    ))


# =============================================================================
# ANALYTICS & KPI DASHBOARD
# =============================================================================

@app.get('/api/analytics/executive')
def api_executive_kpis(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    period: Optional[str] = None,
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    try:
        return analytics.get_executive_kpis(start_date=start_date, end_date=end_date, period=period)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/analytics/margins/{group_by}')
def api_margins(
    group_by: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: Optional[int] = None,
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    try:
        return analytics.get_gross_margin_breakdown(
            group_by=group_by, start_date=start_date, end_date=end_date, limit=limit
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/analytics/monthly-trend')
def api_monthly_trend(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    try:
        return analytics.get_monthly_sales_trend(start_date=start_date, end_date=end_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/analytics/valuation')
def api_valuation(
    top_n: int = Query(default=10, ge=1, le=100),
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    return analytics.get_inventory_valuation_and_movers(top_n=top_n)


@app.get('/api/analytics/ar')
def api_ar_report(
    as_of_date: Optional[str] = None,
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    try:
        return analytics.get_ar_credit_report(as_of_date=as_of_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/analytics/purchasing-audit')
def api_purchasing_audit(user: dict = Depends(require_permissions('FINANCE_KPI'))):
    return analytics.get_purchasing_and_audit_kpis()


@app.get('/api/analytics/export/{report_type}')
def api_export_csv(
    report_type: str,
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    loaders = {
        'margin_category': ('margin_by_category.csv', lambda: analytics.get_gross_margin_breakdown('category')),
        'margin_brand': ('margin_by_brand.csv', lambda: analytics.get_gross_margin_breakdown('brand')),
        'margin_sku': ('margin_by_sku.csv', lambda: analytics.get_gross_margin_breakdown('sku')),
        'margin_customer': ('margin_by_customer.csv', lambda: analytics.get_gross_margin_breakdown('customer')),
        'monthly_trend': ('monthly_sales_trend.csv', analytics.get_monthly_sales_trend),
        'ar_credit': ('ar_credit_report.csv', lambda: analytics.get_ar_credit_report()['accounts']),
        'vendor_po': ('vendor_po_spend.csv', lambda: analytics.get_purchasing_and_audit_kpis()['vendors']),
        'executive_kpis': ('executive_kpis.csv', lambda: [
            {k: v for k, v in analytics.get_executive_kpis().items() if k != 'date_range'}
        ]),
    }
    if report_type not in loaders:
        raise HTTPException(status_code=404, detail=f"Unknown export report type '{report_type}'.")

    filename, loader = loaders[report_type]
    rows = loader()
    if not rows:
        raise HTTPException(status_code=404, detail='No rows available to export.')

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


# =============================================================================
# CATALOG, HIERARCHY & KIT RULES
# =============================================================================

@app.get('/api/catalog/products')
def api_list_products(
    only_heroes: bool = False,
    search: Optional[str] = None,
    category: Optional[str] = None,
    brand: Optional[str] = None,
    user: dict = Depends(require_permissions('CATALOG_VIEW')),
):
    return catalog.list_products(only_heroes=only_heroes, search=search, category=category, brand=brand)


@app.get('/api/catalog/products/{product_id}')
def api_product_detail(
    product_id: int,
    user: dict = Depends(require_permissions('CATALOG_VIEW')),
):
    detail = catalog.get_product_detail(product_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Product #{product_id} not found.")
    return detail


@app.get('/api/catalog/hierarchy')
def api_hierarchy(user: dict = Depends(require_permissions('CATALOG_VIEW'))):
    return catalog.list_hierarchy()


@app.post('/api/catalog/products', status_code=201)
def api_create_product(
    payload: schemas.CreateProductRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.create_product(
        brand_id=payload.brand_id,
        sub_category_id=payload.sub_category_id,
        product_name=payload.product_name,
        sub_type=payload.sub_type,
        unit=payload.unit,
        unit_price=payload.unit_price,
        base_cost=payload.base_cost,
        qty_on_hand=payload.qty_on_hand,
        qty_incoming=payload.qty_incoming,
        units_per_pallet=payload.units_per_pallet,
        restock_date=payload.restock_date,
        allowed_units=payload.allowed_units,
        performed_by=user['username'],
    ))


@app.put('/api/catalog/products/{product_id}')
def api_update_product(
    product_id: int,
    payload: schemas.UpdateProductRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.update_product_details(
        product_id,
        product_name=payload.product_name,
        sub_type=payload.sub_type,
        unit=payload.unit,
        units_per_pallet=payload.units_per_pallet,
        allowed_units=payload.allowed_units,
        performed_by=user['username'],
    ))


@app.patch('/api/catalog/products/{product_id}/pricing')
def api_update_pricing(
    product_id: int,
    payload: schemas.UpdatePricingRequest,
    user: dict = Depends(require_permissions('PRICING_MANAGE')),
):
    return _raise_if_failed(catalog.set_product_pricing(
        product_id,
        unit_price=payload.unit_price,
        base_cost=payload.base_cost,
        performed_by=user['username'],
        reason=payload.reason,
    ))


@app.delete('/api/catalog/products/{product_id}')
def api_delete_product(
    product_id: int,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.delete_product_by_id(product_id, performed_by=user['username']))


@app.post('/api/catalog/brands', status_code=201)
def api_create_brand(
    payload: schemas.CreateBrandRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.create_brand(payload.brand_name))


@app.delete('/api/catalog/brands/{brand_id}')
def api_delete_brand(
    brand_id: int,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.delete_brand_by_id(brand_id))


@app.post('/api/catalog/categories', status_code=201)
def api_create_category(
    payload: schemas.CreateCategoryRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.create_category(payload.category_name))


@app.delete('/api/catalog/categories/{category_id}')
def api_delete_category(
    category_id: int,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.delete_category_by_id(category_id))


@app.post('/api/catalog/sub-categories', status_code=201)
def api_create_sub_category(
    payload: schemas.CreateSubCategoryRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.create_sub_category(payload.category_id, payload.sub_category_name))


@app.delete('/api/catalog/sub-categories/{sub_category_id}')
def api_delete_sub_category(
    sub_category_id: int,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    return _raise_if_failed(catalog.delete_sub_category_by_id(sub_category_id))


@app.get('/api/catalog/kit-rules')
def api_get_kit_rules(
    category: Optional[str] = None,
    user: dict = Depends(require_permissions('CATALOG_VIEW')),
):
    kits, matching = quotes.get_category_kit_rules(category=category)
    return {
        'kit_rules': kits,
        'matching_rules': matching,
        'estimators': estimators.list_registered_estimators(),
    }


@app.post('/api/catalog/kit-rules')
def api_upsert_kit_rule(
    payload: schemas.UpsertKitRuleRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    ok = quotes.upsert_kit_rule(payload.category, payload.required_accessory, payload.quantity_multiplier)
    if not ok:
        raise HTTPException(status_code=400, detail='Failed to save kit rule.')
    return {'ok': True, 'message': 'Kit rule saved.'}


@app.delete('/api/catalog/kit-rules')
def api_delete_kit_rule(
    payload: schemas.DeleteKitRuleRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    if not quotes.delete_kit_rule(payload.category, payload.required_accessory):
        raise HTTPException(status_code=404, detail='Kit rule not found.')
    return {'ok': True, 'message': 'Kit rule deleted.'}


@app.put('/api/catalog/matching-rules')
def api_set_matching_rule(
    payload: schemas.MatchingRuleRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE')),
):
    if not quotes.set_category_matching_rule(payload.category, payload.color_matching_type):
        raise HTTPException(status_code=400, detail='Invalid category or matching rule.')
    return {'ok': True, 'message': 'Matching rule updated.'}


# =============================================================================
# QUOTING & ORDERS
# =============================================================================

@app.get('/api/quotes/estimators')
def api_list_estimators(user: dict = Depends(require_permissions('QUOTE_ORDER', 'CATALOG_VIEW'))):
    return {'estimators': estimators.list_registered_estimators()}


@app.get('/api/quotes/products/{product_id}/colors')
def api_contrasting_colors(
    product_id: int,
    user: dict = Depends(require_permissions('QUOTE_ORDER', 'CATALOG_VIEW')),
):
    info = quotes.get_contrasting_colors(product_id)
    if not info['found']:
        raise HTTPException(status_code=404, detail=f"Product #{product_id} not found.")
    return info


@app.get('/api/quotes/products/{product_id}/accessories')
def api_compatible_accessories(
    product_id: int,
    accessory_sub_type: Optional[str] = None,
    user: dict = Depends(require_permissions('QUOTE_ORDER', 'CATALOG_VIEW')),
):
    return quotes.get_compatible_accessories(product_id, accessory_sub_type=accessory_sub_type)


@app.post('/api/quotes/package')
def api_build_quote_package(
    payload: schemas.QuotePackageRequest,
    user: dict = Depends(require_permissions('QUOTE_ORDER')),
):
    return _raise_if_failed(quotes.build_quote_package(
        product_id=payload.product_id,
        mode=payload.mode,
        hero_qty=payload.hero_qty,
        site_specs=payload.site_specs,
        accessory_sub_type=payload.accessory_sub_type,
        custom_counts=payload.custom_counts,
    ))


@app.post('/api/quotes/feasibility')
def api_check_feasibility(
    payload: schemas.FeasibilityRequest,
    user: dict = Depends(require_permissions('QUOTE_ORDER')),
):
    cart = quotes.create_empty_cart()
    for line in payload.items:
        prod = quotes.fetch_product_for_cart(line.product_id)
        if not prod:
            raise HTTPException(status_code=404, detail=f"Product #{line.product_id} not found.")
        if not quotes.add_line_to_cart(cart, prod, line.quantity, package_label=line.package_label):
            raise HTTPException(status_code=400, detail=f"Invalid quantity for Product #{line.product_id}.")
    is_possible, order_date, status_msg = orders.check_order_feasibility(cart)
    return {
        'is_possible': is_possible,
        'order_date': order_date,
        'status': status_msg,
        'grand_total': quotes.calculate_cart_total(cart),
        'warnings': cart['warnings'],
    }


@app.get('/api/orders/kpis')
def api_sales_kpis(
    period: str = 'all',
    user: dict = Depends(require_permissions('SALES_KPI')),
):
    try:
        return orders.get_sales_kpis(period=period)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/orders')
def api_list_orders(user: dict = Depends(require_permissions('ORDER_HISTORY'))):
    rows = orders.get_recent_orders_summary()
    return rows if rows is not None else []


@app.get('/api/orders/{invoice_number}')
def api_order_detail(
    invoice_number: int,
    user: dict = Depends(require_permissions('ORDER_HISTORY', 'FULFILLMENT')),
):
    data = orders.get_invoice_data(invoice_number)
    if not data:
        raise HTTPException(status_code=404, detail=f"Invoice #{invoice_number} not found.")
    total = round(sum(float(r['line_total']) for r in data), 2)
    return {'header': data[0], 'lines': data, 'grand_total': total}


@app.post('/api/orders', status_code=201)
def api_place_order(
    payload: schemas.PlaceOrderRequest,
    user: dict = Depends(require_permissions('QUOTE_ORDER')),
):
    result = orders.place_order(
        items=[item.model_dump() for item in payload.items],
        account_number=payload.account_number,
        allow_push_date=payload.allow_push_date,
        created_by=user['username'],
        ship_to_address_id=payload.ship_to_address_id,
        ship_to_address=payload.ship_to_address,
    )
    if not result['ok']:
        code = 409 if result.get('requires_delay') else 400
        raise HTTPException(status_code=code, detail=result)
    return result


# =============================================================================
# FULFILLMENT & SHIPPING
# =============================================================================

@app.get('/api/fulfillment/open')
def api_open_orders(user: dict = Depends(require_permissions('FULFILLMENT'))):
    return fulfillment.get_open_orders()


@app.get('/api/fulfillment/{invoice_number}/pick-ticket')
def api_pick_ticket(
    invoice_number: int,
    user: dict = Depends(require_permissions('FULFILLMENT')),
):
    header, lines = fulfillment.get_pick_ticket_data(invoice_number)
    if not header:
        raise HTTPException(status_code=404, detail=f"Invoice #{invoice_number} not found.")
    return {'header': header, 'lines': lines}


@app.post('/api/fulfillment/{invoice_number}/ship')
def api_ship_order(
    invoice_number: int,
    user: dict = Depends(require_permissions('FULFILLMENT')),
):
    auth.set_current_user(user)
    try:
        ok = fulfillment.fulfill_order(invoice_number)
    finally:
        auth.clear_current_user()
    if not ok:
        raise HTTPException(status_code=400, detail=f"Unable to ship Invoice #{invoice_number} (missing, not ALLOCATED, or short stock).")
    return {'ok': True, 'message': f"Invoice #{invoice_number} shipped."}


@app.post('/api/fulfillment/{invoice_number}/cancel')
def api_cancel_order(
    invoice_number: int,
    user: dict = Depends(require_permissions('FULFILLMENT')),
):
    if not fulfillment.cancel_order(invoice_number):
        raise HTTPException(status_code=400, detail=f"Unable to cancel Invoice #{invoice_number}.")
    return {'ok': True, 'message': f"Invoice #{invoice_number} cancelled."}


# =============================================================================
# CUSTOMERS & AR
# =============================================================================

@app.get('/api/customers/kpis')
def api_ar_kpis(
    period: str = 'all',
    user: dict = Depends(require_permissions('FINANCE_KPI')),
):
    try:
        return customers.get_ar_kpis(period=period)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/customers')
def api_list_customers(
    include_guest: bool = False,
    user: dict = Depends(require_permissions('CUSTOMER_VIEW', 'QUOTE_ORDER')),
):
    return customers.get_all_customers(include_guest=include_guest)


@app.get('/api/customers/{account_number}')
def api_get_customer(
    account_number: int,
    user: dict = Depends(require_permissions('CUSTOMER_VIEW', 'QUOTE_ORDER')),
):
    cust = customers.find_customer(account_number)
    if not cust:
        raise HTTPException(status_code=404, detail=f"Customer #{account_number} not found.")
    cust['available_credit'] = round(max(0.0, float(cust['credit_limit'] or 0.0) - float(cust['unpaid_balance'] or 0.0)), 2)
    return cust


@app.post('/api/customers', status_code=201)
def api_create_customer(
    payload: schemas.CreateCustomerRequest,
    user: dict = Depends(require_permissions('CUSTOMER_MANAGE')),
):
    return _raise_if_failed(customers.create_customer(
        payload.customer_name,
        payload.credit_limit,
        primary_contact_name=payload.primary_contact_name,
        phone=payload.phone,
        fax=payload.fax,
        email=payload.email,
        billing_terms=payload.billing_terms,
        crm_notes=payload.crm_notes,
        performed_by=user['username'],
    ))


@app.post('/api/customers/{account_number}/payments')
def api_record_payment(
    account_number: int,
    payload: schemas.RecordPaymentRequest,
    user: dict = Depends(require_permissions('FINANCE_MANAGE')),
):
    return _raise_if_failed(customers.apply_customer_payment(
        account_number,
        payload.payment_amount,
        recorded_by=user['username'],
        payment_method_id=payload.payment_method_id,
        payment_method_summary=payload.payment_method_summary,
    ))


@app.get('/api/customers/{account_number}/payments')
def api_customer_payments(
    account_number: int,
    user: dict = Depends(require_permissions('FINANCE_MANAGE')),
):
    if not customers.find_customer(account_number):
        raise HTTPException(status_code=404, detail=f"Customer #{account_number} not found.")
    return customers.get_customer_payments(account_number)


@app.patch('/api/customers/{account_number}/credit-limit')
def api_update_credit_limit(
    account_number: int,
    payload: schemas.UpdateCreditLimitRequest,
    user: dict = Depends(require_permissions('FINANCE_MANAGE')),
):
    return _raise_if_failed(customers.set_customer_credit_limit(
        account_number, payload.credit_limit, performed_by=user['username'], reason=payload.reason
    ))


@app.get('/api/customers/{account_number}/crm')
def api_get_customer_crm(
    account_number: int,
    user: dict = Depends(require_permissions('CRM_VIEW', 'CUSTOMER_VIEW', 'QUOTE_ORDER')),
):
    profile = customers.get_customer_crm_profile(account_number)
    if not profile:
        raise HTTPException(status_code=404, detail=f"Customer #{account_number} not found.")
    # Restrict tokenized payment metadata visibility to CRM_VIEW / FINANCE_MANAGE
    if not (auth.has_permission('CRM_VIEW', user) or auth.has_permission('FINANCE_MANAGE', user)):
        profile['payment_methods'] = []
    profile['valid_billing_terms'] = list(customers.VALID_BILLING_TERMS)
    profile['valid_address_types'] = list(customers.VALID_ADDRESS_TYPES)
    profile['valid_payment_method_types'] = list(customers.VALID_PAYMENT_METHOD_TYPES)
    return profile


@app.patch('/api/customers/{account_number}/crm')
def api_update_customer_crm(
    account_number: int,
    payload: schemas.UpdateCustomerCrmRequest,
    user: dict = Depends(require_permissions('CRM_MANAGE', 'CUSTOMER_MANAGE')),
):
    return _raise_if_failed(customers.update_customer_crm_profile(
        account_number,
        customer_name=payload.customer_name,
        primary_contact_name=payload.primary_contact_name,
        phone=payload.phone,
        fax=payload.fax,
        email=payload.email,
        billing_terms=payload.billing_terms,
        crm_notes=payload.crm_notes,
        performed_by=user['username'],
    ))


@app.get('/api/customers/{account_number}/addresses')
def api_get_customer_addresses(
    account_number: int,
    address_type: Optional[str] = None,
    user: dict = Depends(require_permissions('CRM_VIEW', 'CUSTOMER_VIEW', 'QUOTE_ORDER')),
):
    if not customers.find_customer(account_number):
        raise HTTPException(status_code=404, detail=f"Customer #{account_number} not found.")
    return customers.get_customer_addresses(account_number, address_type=address_type)


@app.post('/api/customers/{account_number}/addresses', status_code=201)
def api_add_customer_address(
    account_number: int,
    payload: schemas.CustomerAddressRequest,
    user: dict = Depends(require_permissions('CRM_MANAGE', 'CUSTOMER_MANAGE')),
):
    return _raise_if_failed(customers.add_customer_address(
        account_number=account_number,
        address_type=payload.address_type,
        label=payload.label,
        street_line1=payload.street_line1,
        city=payload.city,
        state=payload.state,
        postal_code=payload.postal_code,
        recipient_name=payload.recipient_name,
        street_line2=payload.street_line2,
        delivery_instructions=payload.delivery_instructions,
        is_default=payload.is_default,
        performed_by=user['username'],
    ))


@app.put('/api/customers/{account_number}/addresses/{address_id}')
def api_update_customer_address(
    account_number: int,
    address_id: int,
    payload: schemas.UpdateCustomerAddressRequest,
    user: dict = Depends(require_permissions('CRM_MANAGE', 'CUSTOMER_MANAGE')),
):
    return _raise_if_failed(customers.update_customer_address(
        account_number=account_number,
        address_id=address_id,
        address_type=payload.address_type,
        label=payload.label,
        recipient_name=payload.recipient_name,
        street_line1=payload.street_line1,
        street_line2=payload.street_line2,
        city=payload.city,
        state=payload.state,
        postal_code=payload.postal_code,
        delivery_instructions=payload.delivery_instructions,
        is_default=payload.is_default,
        performed_by=user['username'],
    ))


@app.delete('/api/customers/{account_number}/addresses/{address_id}')
def api_delete_customer_address(
    account_number: int,
    address_id: int,
    user: dict = Depends(require_permissions('CRM_MANAGE', 'CUSTOMER_MANAGE')),
):
    return _raise_if_failed(customers.delete_customer_address(account_number, address_id, performed_by=user['username']))


@app.get('/api/customers/{account_number}/payment-methods')
def api_get_customer_payment_methods(
    account_number: int,
    user: dict = Depends(require_permissions('CRM_VIEW', 'FINANCE_MANAGE')),
):
    if not customers.find_customer(account_number):
        raise HTTPException(status_code=404, detail=f"Customer #{account_number} not found.")
    return customers.get_customer_payment_methods(account_number)


@app.post('/api/customers/{account_number}/payment-methods', status_code=201)
def api_add_customer_payment_method(
    account_number: int,
    payload: schemas.CreatePaymentMethodRequest,
    user: dict = Depends(require_permissions('PAYMENT_METHODS_MANAGE', 'FINANCE_MANAGE')),
):
    return _raise_if_failed(customers.add_customer_payment_method(
        account_number=account_number,
        method_type=payload.method_type,
        provider_brand=payload.provider_brand,
        masked_last4=payload.masked_last4,
        processor_token=payload.processor_token,
        exp_month=payload.exp_month,
        exp_year=payload.exp_year,
        billing_name=payload.billing_name,
        is_default=payload.is_default,
        performed_by=user['username'],
    ))


@app.patch('/api/customers/{account_number}/payment-methods/{method_id}/default')
def api_set_default_payment_method(
    account_number: int,
    method_id: int,
    user: dict = Depends(require_permissions('PAYMENT_METHODS_MANAGE', 'FINANCE_MANAGE')),
):
    return _raise_if_failed(customers.set_default_customer_payment_method(
        account_number, method_id, performed_by=user['username']
    ))


@app.delete('/api/customers/{account_number}/payment-methods/{method_id}')
def api_delete_customer_payment_method(
    account_number: int,
    method_id: int,
    user: dict = Depends(require_permissions('PAYMENT_METHODS_MANAGE', 'FINANCE_MANAGE')),
):
    return _raise_if_failed(customers.delete_customer_payment_method(
        account_number, method_id, performed_by=user['username']
    ))


# =============================================================================
# PURCHASING & REPLENISHMENT
# =============================================================================

@app.get('/api/purchasing/low-stock')
def api_low_stock(
    include_incoming: bool = True,
    user: dict = Depends(require_permissions('PURCHASING', 'PURCHASING_VIEW')),
):
    return purchasing.get_low_stock_products(include_incoming=include_incoming)


@app.post('/api/purchasing/auto-replenish', status_code=201)
def api_auto_replenish(
    payload: schemas.AutoReplenishRequest,
    user: dict = Depends(require_permissions('PURCHASING')),
):
    return _raise_if_failed(purchasing.auto_create_replenishment_pos(
        lead_days=payload.lead_days, created_by=user['username']
    ))


@app.get('/api/purchasing/pos')
def api_list_pos(
    status_filter: str = 'ACTIVE',
    user: dict = Depends(require_permissions('PURCHASING', 'PURCHASING_VIEW')),
):
    return purchasing.get_purchase_orders(status_filter=status_filter)


@app.get('/api/purchasing/pos/{po_number}')
def api_po_detail(
    po_number: int,
    user: dict = Depends(require_permissions('PURCHASING', 'PURCHASING_VIEW')),
):
    header, lines = purchasing.get_po_details(po_number)
    if not header:
        raise HTTPException(status_code=404, detail=f"PO #{po_number} not found.")
    return {'header': header, 'lines': lines}


@app.post('/api/purchasing/pos', status_code=201)
def api_create_po(
    payload: schemas.CreatePORequest,
    user: dict = Depends(require_permissions('PURCHASING')),
):
    po_num = purchasing.create_purchase_order(
        brand_id=payload.brand_id,
        items=[item.model_dump() for item in payload.items],
        expected_delivery_date=payload.expected_delivery_date,
        order_date=payload.order_date,
        created_by=user['username'],
    )
    if not po_num:
        raise HTTPException(status_code=400, detail='Failed to create purchase order. Check brand, items, and dates.')
    return {'ok': True, 'po_number': int(po_num), 'message': f"PO #{po_num} created."}


@app.post('/api/purchasing/pos/{po_number}/receive')
def api_receive_po(
    po_number: int,
    payload: schemas.ReceivePORequest,
    user: dict = Depends(require_permissions('PURCHASING')),
):
    return _raise_if_failed(purchasing.receive_po_lines(
        po_number,
        line_receipts=[ln.model_dump() for ln in payload.lines],
        freight_bill=payload.freight_bill,
        performed_by=user['username'],
    ))


@app.post('/api/purchasing/pos/{po_number}/cancel')
def api_cancel_po(
    po_number: int,
    user: dict = Depends(require_permissions('PURCHASING')),
):
    if not purchasing.cancel_purchase_order(po_number):
        raise HTTPException(status_code=400, detail=f"Unable to cancel PO #{po_number}.")
    return {'ok': True, 'message': f"PO #{po_number} cancelled."}


@app.patch('/api/purchasing/reorder-point/{product_id}')
def api_set_reorder_point(
    product_id: int,
    payload: schemas.ReorderPointRequest,
    user: dict = Depends(require_permissions('PURCHASING')),
):
    return _raise_if_failed(purchasing.set_reorder_point(
        product_id, payload.reorder_point, performed_by=user['username']
    ))


@app.get('/api/catalog/products/{product_id}/vendors')
def api_get_product_vendors(
    product_id: int,
    user: dict = Depends(require_permissions('CATALOG_VIEW', 'PURCHASING', 'PURCHASING_VIEW')),
):
    if not catalog.get_product_detail(product_id):
        raise HTTPException(status_code=404, detail=f"Product #{product_id} not found.")
    return purchasing.get_product_vendors(product_id)


@app.post('/api/catalog/products/{product_id}/vendors')
def api_upsert_product_vendor(
    product_id: int,
    payload: schemas.UpsertProductVendorRequest,
    user: dict = Depends(require_permissions('PURCHASING', 'INVENTORY_MANAGE')),
):
    return _raise_if_failed(purchasing.upsert_product_vendor(
        product_id=product_id,
        brand_id=payload.brand_id,
        vendor_cost=payload.vendor_cost,
        lead_time_days=payload.lead_time_days,
        vendor_sku=payload.vendor_sku,
        is_preferred=payload.is_preferred,
        notes=payload.notes,
        performed_by=user['username'],
    ))


@app.delete('/api/catalog/products/{product_id}/vendors/{brand_id}')
def api_delete_product_vendor(
    product_id: int,
    brand_id: int,
    user: dict = Depends(require_permissions('PURCHASING', 'INVENTORY_MANAGE')),
):
    return _raise_if_failed(purchasing.remove_product_vendor(product_id, brand_id, performed_by=user['username']))


@app.get('/api/purchasing/vendors/{brand_id}/products')
def api_get_vendor_products(
    brand_id: int,
    user: dict = Depends(require_permissions('PURCHASING', 'PURCHASING_VIEW', 'CATALOG_VIEW')),
):
    return purchasing.get_vendor_products(brand_id)


@app.get('/api/purchasing/expense-pos')
def api_list_expense_pos(
    status_filter: str = 'ALL',
    ap_filter: str = 'ALL',
    user: dict = Depends(require_permissions(
        'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'PURCHASING', 'PURCHASING_VIEW', 'FINANCE_MANAGE'
    )),
):
    return {
        'items': purchasing.get_expense_pos(status_filter=status_filter, ap_filter=ap_filter),
        'summary': purchasing.get_expense_po_summary(),
        'categories': list(purchasing.EXPENSE_CATEGORIES),
        'departments': list(purchasing.EXPENSE_DEPARTMENTS),
    }


@app.get('/api/purchasing/expense-pos/{epo_number}')
def api_expense_po_detail(
    epo_number: int,
    user: dict = Depends(require_permissions(
        'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'PURCHASING', 'PURCHASING_VIEW', 'FINANCE_MANAGE'
    )),
):
    header, lines = purchasing.get_expense_po_details(epo_number)
    if not header:
        raise HTTPException(status_code=404, detail=f"Expense PO #{epo_number} not found.")
    return {'header': header, 'lines': lines}


@app.post('/api/purchasing/expense-pos', status_code=201)
def api_create_expense_po(
    payload: schemas.CreateExpensePORequest,
    user: dict = Depends(require_permissions('EXPENSE_PO_MANAGE', 'PURCHASING')),
):
    allow_auto = bool(payload.auto_approve and auth.has_permission('EXPENSE_PO_APPROVE', user))
    return _raise_if_failed(purchasing.create_expense_po(
        vendor_name=payload.vendor_name,
        items=[ln.model_dump() for ln in payload.items],
        expected_delivery_date=payload.expected_delivery_date,
        department=payload.department,
        notes=payload.notes,
        order_date=payload.order_date,
        created_by=user['username'],
        auto_approve=allow_auto,
    ))


@app.post('/api/purchasing/expense-pos/{epo_number}/review')
def api_review_expense_po(
    epo_number: int,
    payload: schemas.ReviewExpensePORequest,
    user: dict = Depends(require_permissions('EXPENSE_PO_APPROVE')),
):
    return _raise_if_failed(purchasing.review_expense_po(
        epo_number, payload.decision, reviewed_by=user['username']
    ))


@app.post('/api/purchasing/expense-pos/{epo_number}/receive')
def api_receive_expense_po(
    epo_number: int,
    payload: schemas.ReceiveExpensePORequest,
    user: dict = Depends(require_permissions('EXPENSE_PO_MANAGE', 'PURCHASING')),
):
    return _raise_if_failed(purchasing.receive_expense_po(
        epo_number, shipping_tax_cost=payload.shipping_tax_cost, received_by=user['username']
    ))


@app.post('/api/purchasing/expense-pos/{epo_number}/pay')
def api_pay_expense_po(
    epo_number: int,
    user: dict = Depends(require_permissions('FINANCE_MANAGE')),
):
    return _raise_if_failed(purchasing.pay_expense_po(epo_number, paid_by=user['username']))


@app.post('/api/purchasing/expense-pos/{epo_number}/cancel')
def api_cancel_expense_po(
    epo_number: int,
    user: dict = Depends(require_permissions('EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE', 'PURCHASING')),
):
    return _raise_if_failed(purchasing.cancel_expense_po(epo_number))


# =============================================================================
# WAREHOUSE BINS & LOGISTICS
# =============================================================================

@app.get('/api/warehouse/capacity')
def api_warehouse_capacity(
    horizon: str = 'month',
    user: dict = Depends(require_permissions('WAREHOUSE_KPI')),
):
    try:
        return warehouse.get_warehouse_capacity_summary(horizon=horizon)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/warehouse/locations')
def api_list_locations(
    filter_mode: str = 'all',
    aisle: Optional[str] = None,
    room: Optional[str] = None,
    search: Optional[str] = None,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE', 'CATALOG_VIEW')),
):
    return warehouse.get_locations(filter_mode=filter_mode, aisle=aisle, room=room, search=search)


@app.get('/api/warehouse/locations/{barcode}')
def api_location_detail(
    barcode: str,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE', 'CATALOG_VIEW')),
):
    detail = warehouse.get_location_detail(barcode)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Location '{barcode}' not found.")
    return detail


@app.post('/api/warehouse/locations', status_code=201)
def api_create_location(
    payload: schemas.CreateLocationRequest,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE')),
):
    return _raise_if_failed(warehouse.create_location(
        building=payload.building,
        floor=payload.floor,
        room=payload.room,
        aisle=payload.aisle,
        rack=payload.rack,
        level=payload.level,
        location_type=payload.location_type,
        pallet_capacity=payload.pallet_capacity,
    ))


@app.put('/api/warehouse/locations/{barcode}')
def api_update_location(
    barcode: str,
    payload: schemas.UpdateLocationRequest,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE')),
):
    return _raise_if_failed(warehouse.update_location_specs(
        barcode, location_type=payload.location_type, room=payload.room, pallet_capacity=payload.pallet_capacity
    ))


@app.delete('/api/warehouse/locations/{barcode}')
def api_delete_location(
    barcode: str,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE')),
):
    return _raise_if_failed(warehouse.delete_location_by_barcode(barcode))


@app.post('/api/warehouse/putaway')
def api_putaway(
    payload: schemas.PutawayRequest,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE')),
):
    return _raise_if_failed(warehouse.assign_product_to_location(
        payload.product_id, payload.barcode, is_primary_pick=payload.is_primary_pick
    ))


@app.delete('/api/warehouse/putaway')
def api_remove_putaway(
    payload: schemas.RemovePutawayRequest,
    user: dict = Depends(require_permissions('WAREHOUSE_MANAGE')),
):
    return _raise_if_failed(warehouse.unassign_product_from_location(payload.product_id, payload.barcode))


@app.get('/api/logistics/stock/{product_id}')
def api_stock_summary(
    product_id: int,
    user: dict = Depends(require_permissions('STOCK_CHECK', 'CATALOG_VIEW')),
):
    data = logistics.get_stock_summary(product_id)
    if not data:
        raise HTTPException(status_code=404, detail=f"Product #{product_id} not found.")
    return data


@app.post('/api/logistics/cycle-count/{product_id}')
def api_cycle_count(
    product_id: int,
    payload: schemas.CycleCountRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE', 'AUDITING')),
):
    return _raise_if_failed(logistics.adjust_stock_cycle_count(
        product_id,
        payload.new_stock,
        performed_by=user['username'],
        notes=payload.notes,
        reason=payload.reason,
    ))


@app.post('/api/logistics/receive/{product_id}')
def api_receive_sku(
    product_id: int,
    payload: schemas.ReceiveSkuRequest,
    user: dict = Depends(require_permissions('INVENTORY_MANAGE', 'PURCHASING')),
):
    return _raise_if_failed(logistics.receive_sku_stock(
        product_id, payload.received_qty, freight_bill=payload.freight_bill, performed_by=user['username']
    ))


# =============================================================================
# AUDITING & CYCLE COUNT BOOKS (WITH SERVER-SIDE BLIND MASKING)
# =============================================================================

@app.get('/api/auditing/summary')
def api_audit_summary(
    period: str = 'all',
    user: dict = Depends(require_permissions('AUDITING_KPI')),
):
    try:
        return auditing.get_audit_summary_data(period=period)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get('/api/auditing/change-log')
def api_audit_change_log(
    entity_type: Optional[str] = None,
    actor: Optional[str] = None,
    entity_id: Optional[str] = None,
    action: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(default=150, ge=1, le=500),
    user: dict = Depends(require_permissions('CHANGE_LOG_VIEW')),
):
    return {
        'items': auditing.get_audit_logs(
            entity_type=entity_type,
            actor=actor,
            entity_id=entity_id,
            action=action,
            search=search,
            limit=limit,
        ),
        'entity_types': list(auditing.VALID_AUDIT_ENTITY_TYPES),
    }


@app.get('/api/auditing/transactions')
def api_audit_transactions(
    product_id: Optional[int] = None,
    transaction_type: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    user: dict = Depends(require_permissions('AUDITING')),
):
    return auditing.get_inventory_transactions(
        product_id=product_id, transaction_type=transaction_type, limit=limit
    )


@app.get('/api/auditing/books')
def api_list_books(
    status_filter: str = 'OPEN',
    user: dict = Depends(require_permissions('AUDITING')),
):
    return auditing.get_cycle_count_books(status_filter=status_filter)


@app.get('/api/auditing/books/{book_id}')
def api_book_detail(
    book_id: int,
    user: dict = Depends(require_permissions('AUDITING')),
):
    header, lines = auditing.get_book_details(book_id)
    if not header:
        raise HTTPException(status_code=404, detail=f"Cycle Count Book #{book_id} not found.")

    # Never leak system on-hand counts over HTTP for uncounted lines on OPEN blind books
    hide_expected = (header['status'] == 'OPEN' and int(header['blind_mode']) == 1)
    safe_lines = []
    for ln in lines:
        item = dict(ln)
        if hide_expected and item['counted_qty'] is None:
            item['live_on_hand'] = None
            item['expected_qty'] = None
        safe_lines.append(item)
    return {'header': header, 'lines': safe_lines}


@app.post('/api/auditing/books', status_code=201)
def api_create_book(
    payload: schemas.CreateBookRequest,
    user: dict = Depends(require_permissions('AUDITING')),
):
    book_id = auditing.create_cycle_count_book(
        strategy=payload.strategy,
        book_name=payload.book_name,
        count=payload.count,
        building=payload.building,
        aisle=payload.aisle,
        abc_class=payload.abc_class,
        blind_mode=payload.blind_mode,
        created_by=user['username'],
    )
    if not book_id:
        raise HTTPException(status_code=400, detail='Unable to create cycle count book. Check strategy and filters.')
    return {'ok': True, 'book_id': int(book_id), 'message': f"Cycle Count Book #{book_id} created."}


@app.post('/api/auditing/books/{book_id}/counts')
def api_record_book_counts(
    book_id: int,
    payload: schemas.RecordBookCountsRequest,
    user: dict = Depends(require_permissions('AUDITING')),
):
    return _raise_if_failed(auditing.record_book_counts(
        book_id,
        counts=[c.model_dump() for c in payload.counts],
        performed_by=user['username'],
    ))


@app.post('/api/auditing/books/{book_id}/cancel')
def api_cancel_book(
    book_id: int,
    user: dict = Depends(require_permissions('AUDITING')),
):
    if not auditing.cancel_cycle_count_book(book_id):
        raise HTTPException(status_code=400, detail=f"Unable to cancel Book #{book_id}.")
    return {'ok': True, 'message': f"Book #{book_id} cancelled."}


# =============================================================================
# USER & ROLE MANAGEMENT (ADMIN ONLY)
# =============================================================================

@app.get('/api/users')
def api_list_users(
    search: Optional[str] = None,
    role: Optional[str] = None,
    status_filter: Optional[str] = None,
    user: dict = Depends(get_authenticated_user),
):
    return {
        'users': auth.list_visible_users_for(user, search=search, role_filter=role, status_filter=status_filter),
        'valid_roles': list(auth.VALID_ROLES),
        'can_manage_all': auth.has_permission('USER_MANAGE', user),
        'can_reset_team': auth.has_permission('TEAM_PASSWORD_RESET', user),
        'managed_roles': sorted(auth.get_managed_roles(user['role'])),
    }


@app.post('/api/users', status_code=201)
def api_create_user(
    payload: schemas.CreateUserRequest,
    user: dict = Depends(require_permissions('USER_MANAGE')),
):
    created = auth.create_user(
        payload.username, payload.full_name, payload.role, payload.password,
        performed_by=user['username'],
    )
    if not created:
        raise HTTPException(status_code=400, detail='Could not create user. Check username uniqueness, role, and password (>= 4 chars).')
    return {'ok': True, 'user': created}


@app.patch('/api/users/{username}/role')
def api_update_user_role(
    username: str,
    payload: schemas.UpdateUserRoleRequest,
    user: dict = Depends(require_permissions('USER_MANAGE')),
):
    if not auth.update_user_role(username, payload.role, performed_by=user['username']):
        raise HTTPException(status_code=400, detail='Role update failed (invalid user/role or last active ADMIN safeguard).')
    return {'ok': True, 'message': f"Role updated for '{username}'."}


@app.patch('/api/users/{username}/active')
def api_update_user_active(
    username: str,
    payload: schemas.UpdateUserActiveRequest,
    user: dict = Depends(require_permissions('USER_MANAGE')),
):
    if not auth.set_user_active(username, payload.is_active, performed_by=user['username']):
        raise HTTPException(status_code=400, detail='Status update failed (invalid user or last active ADMIN safeguard).')
    return {'ok': True, 'message': f"Status updated for '{username}'."}


@app.patch('/api/users/{username}/password')
def api_change_password(
    username: str,
    payload: schemas.ChangePasswordRequest,
    user: dict = Depends(get_authenticated_user),
):
    target = auth.get_user_by_username(username)
    if not target:
        raise HTTPException(status_code=404, detail=f"User '{username}' not found.")
    if not auth.can_reset_password_for(user, target):
        raise HTTPException(status_code=403, detail=f"Access denied: cannot reset password for '{username}'.")
    if not auth.change_password(username, payload.new_password, performed_by=user['username']):
        raise HTTPException(status_code=400, detail='Password change failed (password must be >= 4 chars).')
    return {'ok': True, 'message': f"Password updated for '{username}'."}


# =============================================================================
# STATIC SPA FRONTEND
# =============================================================================

if os.path.isdir(STATIC_DIR):
    app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')


@app.get('/', include_in_schema=False)
def serve_spa():
    """Serve the single-page web application shell."""
    index_path = os.path.join(STATIC_DIR, 'index.html')
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {'message': 'WMS API is running. Visit /docs for Swagger UI.'}
