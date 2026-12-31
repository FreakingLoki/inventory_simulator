"""Pydantic v2 Request Schemas for the WMS FastAPI REST API."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# --- Auth & Users ---
class LoginRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    full_name: str
    role: str
    password: str


class UpdateUserRoleRequest(BaseModel):
    role: str


class UpdateUserActiveRequest(BaseModel):
    is_active: bool


class ChangePasswordRequest(BaseModel):
    new_password: str


class ChangeOwnPasswordRequest(BaseModel):
    current_password: str
    new_password: str


class UpdateDisplayPreferencesRequest(BaseModel):
    theme_preference: Optional[str] = None
    color_vision_mode: Optional[str] = None


# --- Catalog & Kit Rules ---
class CreateBrandRequest(BaseModel):
    brand_name: str


class CreateCategoryRequest(BaseModel):
    category_name: str


class CreateSubCategoryRequest(BaseModel):
    category_id: int
    sub_category_name: str


class CreateProductRequest(BaseModel):
    brand_id: int
    sub_category_id: int
    product_name: str
    sub_type: str
    unit: str
    unit_price: float
    base_cost: float = 0.0
    qty_on_hand: int = 0
    qty_incoming: int = 0
    units_per_pallet: int = 0
    restock_date: Optional[str] = None
    allowed_units: Optional[str] = None


class UpdateProductRequest(BaseModel):
    product_name: Optional[str] = None
    sub_type: Optional[str] = None
    unit: Optional[str] = None
    units_per_pallet: Optional[int] = None
    allowed_units: Optional[str] = None


class UpdatePricingRequest(BaseModel):
    unit_price: Optional[float] = None
    base_cost: Optional[float] = None
    reason: Optional[str] = None


class UpsertKitRuleRequest(BaseModel):
    category: str
    required_accessory: str
    quantity_multiplier: float


class DeleteKitRuleRequest(BaseModel):
    category: str
    required_accessory: str


class MatchingRuleRequest(BaseModel):
    category: str
    color_matching_type: str


# --- Quotes & Orders ---
class QuotePackageRequest(BaseModel):
    product_id: int
    mode: int = 1
    hero_qty: Optional[float] = None
    site_specs: Optional[Dict[str, Any]] = None
    accessory_sub_type: Optional[str] = None
    custom_counts: Optional[Dict[str, float]] = None


class OrderLineInput(BaseModel):
    product_id: int
    quantity: float
    package_label: Optional[str] = 'Standalone'


class PlaceOrderRequest(BaseModel):
    items: List[OrderLineInput] = Field(default_factory=list)
    account_number: Optional[int] = None
    allow_push_date: bool = False
    ship_to_address_id: Optional[int] = None
    ship_to_address: Optional[str] = None


class FeasibilityRequest(BaseModel):
    items: List[OrderLineInput] = Field(default_factory=list)


# --- Customers & CRM ---
class CreateCustomerRequest(BaseModel):
    customer_name: str
    credit_limit: float
    primary_contact_name: Optional[str] = None
    phone: Optional[str] = None
    fax: Optional[str] = None
    email: Optional[str] = None
    billing_terms: str = 'Net 30'
    crm_notes: Optional[str] = None


class UpdateCustomerCrmRequest(BaseModel):
    customer_name: Optional[str] = None
    primary_contact_name: Optional[str] = None
    phone: Optional[str] = None
    fax: Optional[str] = None
    email: Optional[str] = None
    billing_terms: Optional[str] = None
    crm_notes: Optional[str] = None


class CustomerAddressRequest(BaseModel):
    address_type: str = 'DELIVERY'
    label: str
    recipient_name: Optional[str] = None
    street_line1: str
    street_line2: Optional[str] = None
    city: str
    state: str
    postal_code: str
    delivery_instructions: Optional[str] = None
    is_default: bool = False


class UpdateCustomerAddressRequest(BaseModel):
    address_type: Optional[str] = None
    label: Optional[str] = None
    recipient_name: Optional[str] = None
    street_line1: Optional[str] = None
    street_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = None
    delivery_instructions: Optional[str] = None
    is_default: Optional[bool] = None


class CreatePaymentMethodRequest(BaseModel):
    method_type: str
    provider_brand: str
    masked_last4: str
    processor_token: Optional[str] = None
    exp_month: Optional[int] = None
    exp_year: Optional[int] = None
    billing_name: Optional[str] = None
    is_default: bool = False


class RecordPaymentRequest(BaseModel):
    payment_amount: float
    payment_method_id: Optional[int] = None
    payment_method_summary: Optional[str] = None


class UpdateCreditLimitRequest(BaseModel):
    credit_limit: float
    reason: Optional[str] = None


# --- Purchasing ---
class POLineInput(BaseModel):
    product_id: int
    quantity_ordered: int
    unit_cost: Optional[float] = None


class CreatePORequest(BaseModel):
    brand_id: int
    items: List[POLineInput] = Field(default_factory=list)
    expected_delivery_date: str
    order_date: Optional[str] = None


class AutoReplenishRequest(BaseModel):
    lead_days: int = 14


class ReceivePOLineInput(BaseModel):
    product_id: int
    quantity: int


class ReceivePORequest(BaseModel):
    lines: List[ReceivePOLineInput] = Field(default_factory=list)
    freight_bill: float = 0.0


class ReorderPointRequest(BaseModel):
    reorder_point: int


class UpsertProductVendorRequest(BaseModel):
    brand_id: int
    vendor_cost: float
    lead_time_days: int = 14
    vendor_sku: Optional[str] = None
    is_preferred: bool = False
    notes: Optional[str] = None


class ExpensePOLineInput(BaseModel):
    expense_category: str = 'Warehouse Consumables'
    description: str
    unit: str = 'EA'
    quantity: float
    unit_cost: float


class CreateExpensePORequest(BaseModel):
    vendor_name: str
    department: str = 'Warehouse'
    expected_delivery_date: str
    order_date: Optional[str] = None
    notes: Optional[str] = None
    auto_approve: bool = False
    items: List[ExpensePOLineInput] = Field(default_factory=list)


class ReviewExpensePORequest(BaseModel):
    decision: str


class ReceiveExpensePORequest(BaseModel):
    shipping_tax_cost: float = 0.0


# --- Warehouse & Logistics ---
class CreateLocationRequest(BaseModel):
    building: str
    floor: str
    room: str
    aisle: str
    rack: str
    level: str
    location_type: str
    pallet_capacity: int


class UpdateLocationRequest(BaseModel):
    location_type: Optional[str] = None
    room: Optional[str] = None
    pallet_capacity: Optional[int] = None


class PutawayRequest(BaseModel):
    product_id: int
    barcode: str
    is_primary_pick: bool = False


class RemovePutawayRequest(BaseModel):
    product_id: int
    barcode: str


class CycleCountRequest(BaseModel):
    new_stock: int
    notes: Optional[str] = None
    reason: Optional[str] = None


class ReceiveSkuRequest(BaseModel):
    received_qty: int
    freight_bill: float = 0.0


# --- Auditing ---
class CreateBookRequest(BaseModel):
    strategy: str
    book_name: Optional[str] = None
    count: int = 10
    building: Optional[str] = None
    aisle: Optional[str] = None
    abc_class: str = 'A'
    blind_mode: bool = True


class BookCountEntry(BaseModel):
    product_id: int
    counted_qty: int


class RecordBookCountsRequest(BaseModel):
    counts: List[BookCountEntry] = Field(default_factory=list)
