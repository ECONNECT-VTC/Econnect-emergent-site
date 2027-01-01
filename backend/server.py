from fastapi.middleware.cors import CORSMiddleware
# Standard library
import asyncio
import copy
import hashlib
import math
import logging
import os
import re
import secrets
import smtplib
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.message import EmailMessage
from html import escape as html_escape
from io import BytesIO
from pathlib import Path
from typing import Any, List, Optional, Tuple
from urllib.parse import unquote, urlencode
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

# Third-party
import bcrypt
import jwt
import stripe
from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from pydantic import ValidationError
from booking_map import BookingCoordinates, MapPosition, MapRouteRequest, MapSearchRequest, MapService, enforce_map_limits, validate_route_response
from booking_terms import (
    CURRENT_TERMS_VERSION, TERMS_DOCUMENTS, booking_terms_enabled,
    generate_booking_terms_pdf, generate_legal_document_pdf,
)
from legal_documents import DraftUpdate, LegalDocuments, PublishRequest
from charge_drafts import ChargeDrafts, ChargeDraftUpdate
from booking_operations import BookingOperations, EDITABLE_STATUSES, OperationReview, WaitingRules, stop_waiting_fields, utc, waiting_summary
from supplementary_billing import (
    SupplementaryIssue, SupplementaryPayment, billing_capabilities, issue_supplementary_invoice,
    BillingRequest, CreditRequest, billing_transaction, next_billing_number, credit_invoice,
    InitialChargeIssue,
)
from supplementary_ledger import SupplementaryLedger
from billing_operations import (
    change_invoice, checkout_invoice, invoice_record, refund_payment, reconcile_checkout,
    send_billing_email, sync_checkout,
    resolve_checkout,
)
from billing_reporting import public_invoice, supplementary_report
from initial_charge_invoice import issue_initial_with_charges
from email_service import (
    TEMPLATE_KEY_ACCOUNT_ACTIVATION,
    TEMPLATE_KEY_ADMIN_MESSAGE,
    TEMPLATE_KEY_BOOKING_CREATED,
    TEMPLATE_KEY_BOOKING_COMPLETED,
    TEMPLATE_KEY_CANCELLATION,
    TEMPLATE_KEY_CANCELLATION_DRIVER,
    TEMPLATE_KEY_DRIVER_ASSIGNED,
    TEMPLATE_KEY_DRIVER_ASSIGNED_CLIENT,
    TEMPLATE_KEY_DRIVER_DOCUMENTS,
    TEMPLATE_KEY_INVOICE,
    TEMPLATE_KEY_PASSWORD_RESET,
    TEMPLATE_KEY_PAYMENT_CONFIRMED,
    TEMPLATE_KEY_QUOTE_AVAILABLE,
    send_brevo_transactional_email,
)

# Load environment variables before accessing os.environ
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# Logo path for PDF generation — prefer backend/assets/, fallback to frontend/public/photo/
LOGO_PATH = ROOT_DIR / "assets" / "logo.png"
if not LOGO_PATH.exists():
    LOGO_PATH = ROOT_DIR.parent / "frontend" / "public" / "photo" / "logo-cropped.png"
INVOICE_LOGO_PATH = ROOT_DIR / "assets" / "logo-invoice-hd.png"
if not INVOICE_LOGO_PATH.exists():
    INVOICE_LOGO_PATH = LOGO_PATH

# MongoDB connection
mongo_url = os.getenv("MONGO_URL")
db_name = os.getenv("DB_NAME")

if not mongo_url or not db_name:
    raise RuntimeError("MONGO_URL ou DB_NAME manquant")

client = AsyncIOMotorClient(mongo_url)
db = client[db_name]

# JWT Configuration
JWT_SECRET = os.environ.get('JWT_SECRET', secrets.token_hex(32))
JWT_ALGORITHM = "HS256"
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
UPLOADS_DIR = Path(os.environ.get("UPLOADS_DIR", ROOT_DIR / "uploads"))
VEHICLE_CATEGORY_UPLOADS_DIR = UPLOADS_DIR / "vehicle-categories"
VEHICLE_CATEGORY_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")
STRIPE_PUBLISHABLE_KEY = os.environ.get("STRIPE_PUBLISHABLE_KEY")
if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

DEFAULT_CORS_ORIGINS = [
    "https://econnect-vtc.com",
    "https://www.econnect-vtc.com",
    "https://econnect-emergent-site.hostingersite.com",
    "https://www.econnect-emergent-site.hostingersite.com",
    "http://localhost:3000",
    "http://localhost:5173",
]


def _normalize_origin(value: Optional[str]) -> Optional[str]:
    raw_value = str(value or "").strip()
    if not raw_value:
        return None
    parsed = urlsplit(raw_value)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return raw_value.rstrip("/")


def get_cors_origins() -> List[str]:
    configured_origins = os.environ.get("CORS_ORIGINS", "")
    origins: List[str] = []
    for candidate in [FRONTEND_URL, *configured_origins.split(","), *DEFAULT_CORS_ORIGINS]:
        normalized = _normalize_origin(candidate)
        if normalized and normalized not in origins:
            origins.append(normalized)
    return origins

# Create the main app
app = FastAPI(title="Econnect VTC API")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ==================== STATUS WORKFLOW ====================

BOOKING_STATUS_FLOW = [
    "DRAFT",
    "QUOTE_SENT",
    "QUOTE_ACCEPTED",
    "ORDER_ISSUED",
    "ASSIGNED",
    "IN_PROGRESS",
    "COMPLETED",
    "INVOICED",
    "PAID",
]

LEGACY_STATUS_MAP = {
    "pending": "DRAFT",
    "received": "QUOTE_ACCEPTED",
    "assigned": "ASSIGNED",
    "in_progress": "IN_PROGRESS",
    "completed": "COMPLETED",
    "invoiced": "INVOICED",
    "paid": "PAID",
    "cancellation_requested": "cancellation_requested",
    "cancelled": "cancelled",
}


def normalize_booking_status(status: Optional[str]) -> Optional[str]:
    if status is None:
        return None
    if str(status).strip().lower() in {"", "none", "null"}:
        return "DRAFT"
    if status in BOOKING_STATUS_FLOW:
        return status
    return LEGACY_STATUS_MAP.get(str(status).lower(), status)


def build_status_match_query(status: Optional[str]) -> Optional[dict]:
    normalized_status = normalize_booking_status(status)
    if not normalized_status:
        return None

    accepted_values = {normalized_status}
    for legacy_status, canonical_status in LEGACY_STATUS_MAP.items():
        if canonical_status == normalized_status:
            accepted_values.add(legacy_status)

    pattern = "|".join(sorted(re.escape(value) for value in accepted_values if value))
    return {"$regex": f"^(?:{pattern})$", "$options": "i"} if pattern else None


def build_driver_role_query() -> dict:
    return {"$regex": "^(?:driver|chauffeur)$", "$options": "i"}

# ==================== MODELS ====================

class UserBase(BaseModel):
    email: EmailStr
    name: str
    phone: Optional[str] = None

class UserCreate(UserBase):
    password: str
    role: str = "client"  # client, driver, admin
    vehicle_model: Optional[str] = None
    vehicle_plate: Optional[str] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    email: str
    name: str
    phone: Optional[str] = None
    role: str
    created_at: datetime

class DriverCreate(BaseModel):
    email: EmailStr
    name: str
    phone: str
    password: str
    vehicle_model: str
    vehicle_plate: str

class DriverResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    email: str
    name: str
    phone: str
    role: str = "driver"
    vehicle_model: str
    vehicle_plate: str
    is_available: bool = True
    created_at: datetime

class PassengerDetails(BaseModel):
    passenger_count: int = Field(default=1, ge=1, le=7)
    baby_seat_count: int = Field(default=0, ge=0, le=7)
    adult_count: Optional[int] = Field(default=None, ge=0, le=7)
    child_count: Optional[int] = Field(default=None, ge=0, le=7)
    infant_count: Optional[int] = Field(default=None, ge=0, le=7)
    booster_seat_count: int = Field(default=0, ge=0, le=7)

    @model_validator(mode="after")
    def validate_passengers(self):
        counts = (self.adult_count, self.child_count, self.infant_count)
        if self.baby_seat_count > self.passenger_count:
            raise ValueError("Le nombre de sièges bébé ne peut pas dépasser le nombre de passagers")
        if any(value is not None for value in counts):
            if any(value is None for value in counts) or sum(counts) != self.passenger_count:
                raise ValueError("Le total adultes, enfants et bébés doit correspondre au nombre de passagers")
            if self.booster_seat_count > self.child_count or self.baby_seat_count + self.booster_seat_count > self.child_count + self.infant_count:
                raise ValueError("Le nombre de sièges demandés dépasse le nombre d'enfants et de bébés")
        elif self.booster_seat_count:
            raise ValueError("Précisez le nombre d'adultes, enfants et bébés pour demander un rehausseur")
        return self

class BookingBase(BookingCoordinates, PassengerDetails):
    pickup_address: str
    dropoff_address: str
    pickup_date: str
    pickup_time: str
    transfer_type: str  # simple, retour, disposition
    vehicle_category_id: Optional[str] = None
    estimated_price: Optional[float] = None
    notes: Optional[str] = None
    disposition_hours: Optional[float] = None
    flight_number: Optional[str] = Field(default=None, max_length=30)
    train_number: Optional[str] = Field(default=None, max_length=30)
    luggage_count: int = Field(default=0, ge=0, le=50)

class BookingCreate(BookingBase):
    terms_accepted: bool = Field(default=False, strict=True)
    terms_version: Optional[str] = Field(default=None, strict=True, max_length=32)

class AdminBookingCreate(BookingCoordinates, PassengerDetails):
    client_name: str
    client_email: EmailStr
    pickup_address: str
    dropoff_address: str
    pickup_date: str
    pickup_time: str
    transfer_type: str
    client_phone: Optional[str] = None
    notes: Optional[str] = None
    estimated_price: Optional[float] = None
    vehicle_category_id: Optional[str] = None
    disposition_hours: Optional[float] = None
    payment_mode: Optional[str] = None  # "immediate" | "deferred" | None (defaults to deferred)
    payment_method: Optional[str] = None
    payment_status: Optional[str] = None

class ManualPaymentRecord(BaseModel):
    amount: float
    paid_at: datetime
    admin_id: Optional[str] = None
    admin_name: Optional[str] = None
    admin_email: Optional[str] = None
    note: Optional[str] = None

class BookingResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    @field_validator("waiting", mode="before")
    @classmethod
    def serialize_waiting(cls, value):
        return waiting_summary(value)

    @field_validator("route_change", mode="before")
    @classmethod
    def serialize_route_change(cls, value):
        return {**value, "changed_at": utc(value["changed_at"])} if value else value

    id: str
    client_id: Optional[str] = None
    client_name: str
    client_email: str
    client_phone: Optional[str] = None
    source: Optional[str] = None
    pickup_address: str
    dropoff_address: str
    pickup_lat: Optional[float] = None
    pickup_lng: Optional[float] = None
    dropoff_lat: Optional[float] = None
    dropoff_lng: Optional[float] = None
    pickup_postcode: Optional[str] = None
    dropoff_postcode: Optional[str] = None
    pickup_location_kind: Optional[str] = None
    dropoff_location_kind: Optional[str] = None
    pickup_date: str
    pickup_time: str
    transfer_type: str
    vehicle_category_id: Optional[str] = None
    vehicle_category_name: Optional[str] = None
    distance_km: Optional[float] = None
    duration_minutes: Optional[float] = None
    estimated_price: Optional[float] = None
    waiting: Optional[dict] = None
    route_change: Optional[dict] = None
    route_revision: int = 0
    financial_snapshot: Optional[dict[str, float]] = None
    has_issued_invoice: bool = False
    notes: Optional[str] = None
    disposition_hours: Optional[float] = None
    flight_number: Optional[str] = None
    train_number: Optional[str] = None
    luggage_count: int = 0
    passenger_count: int = 1
    baby_seat_count: int = 0
    adult_count: Optional[int] = None
    child_count: Optional[int] = None
    infant_count: Optional[int] = None
    booster_seat_count: int = 0
    status: str  # DRAFT, QUOTE_SENT, QUOTE_ACCEPTED, ORDER_ISSUED, ASSIGNED, IN_PROGRESS, COMPLETED, INVOICED, PAID, cancellation_requested, cancelled
    driver_id: Optional[str] = None
    driver_name: Optional[str] = None
    driver_display_name: Optional[str] = None
    commission_override: Optional[float] = None
    fulfilled_by_admin: Optional[bool] = None
    admin_vehicle_plate: Optional[str] = None
    admin_vehicle_model: Optional[str] = None
    admin_vehicle_brand: Optional[str] = None
    cancellation_reason: Optional[str] = None
    driver_cancellation_reason: Optional[str] = None
    cancellation_previous_status: Optional[str] = None
    refund_amount: Optional[float] = None
    refunded_at: Optional[datetime] = None
    stripe_refund_id: Optional[str] = None
    refund_status: Optional[str] = None
    refund_currency: Optional[str] = None
    refund_initiated_by: Optional[str] = None
    payment_status: Optional[str] = None
    payment_method: Optional[str] = None
    payment_completed_at: Optional[datetime] = None
    stripe_checkout_session_id: Optional[str] = None
    stripe_payment_intent_id: Optional[str] = None
    paid_amount: Optional[float] = None
    paid_currency: Optional[str] = None
    remaining_amount: Optional[float] = None
    manual_payments: Optional[List[ManualPaymentRecord]] = None
    payment_mode: Optional[str] = None
    created_at: datetime
    assigned_at: Optional[datetime] = None
    terms_accepted: bool = False
    terms_version: Optional[str] = None
    terms_accepted_at: Optional[datetime] = None


class AdminBookingResponse(BookingResponse):
    landing_page: Optional[str] = None
    landing_page_path: Optional[str] = None
    booking_request_type: Optional[str] = None
    utm_source: Optional[str] = None
    utm_campaign: Optional[str] = None
    gclid: Optional[str] = None


class BookingCheckoutCreate(BookingCreate):
    payment_method: Optional[str] = None
    success_path: Optional[str] = "/fr/booking/confirmation"
    cancel_path: Optional[str] = "/fr/booking/cancel"

class PublicBookingCreate(BookingCreate):
    client_name: str = Field(min_length=2, max_length=100)
    client_email: EmailStr
    client_phone: str = Field(min_length=6, max_length=30)
    payment_method: Optional[str] = Field(default=None, max_length=30)
    landing_page: Optional[str] = Field(default=None, max_length=30)
    landing_page_path: Optional[str] = Field(default=None, max_length=200)
    booking_request_type: Optional[str] = Field(default=None, max_length=30)
    utm_source: Optional[str] = Field(default=None, max_length=200)
    utm_campaign: Optional[str] = Field(default=None, max_length=200)
    gclid: Optional[str] = Field(default=None, max_length=255)
    success_path: Optional[str] = "/fr/booking/confirmation"
    cancel_path: Optional[str] = "/fr/booking/cancel"

class BookingCheckoutResponse(BaseModel):
    booking_id: str
    checkout_url: str
    session_id: str
    publishable_key: Optional[str] = None

class PublicBookingResponse(BaseModel):
    booking_id: str
    booking: BookingResponse
    checkout_url: Optional[str] = None
    session_id: Optional[str] = None

class BookingCheckoutResumeRequest(BaseModel):
    success_path: Optional[str] = "/fr/booking/confirmation"
    cancel_path: Optional[str] = "/fr/booking/cancel"


class PublicPaymentMethodRequest(BaseModel):
    payment_method: str = Field(min_length=2, max_length=30)


class PublicBookingCheckoutRequest(BaseModel):
    success_path: Optional[str] = "/fr/booking/confirmation"
    cancel_path: Optional[str] = "/fr/booking/confirmation"

class BookingPaymentConfirmationRequest(BaseModel):
    session_id: str

class BookingManualPaymentUpdate(BaseModel):
    amount: float
    note: Optional[str] = None

class BookingPaymentConfirmationResponse(BaseModel):
    verified: bool
    payment_status: Optional[str] = None
    booking: BookingResponse

class AssignBooking(BaseModel):
    driver_id: str
    expected_driver_id: Optional[str] = None

class AdminVehicle(BaseModel):
    id: str
    brand: str
    model: str
    plate: str
    color: Optional[str] = None
    capacity: Optional[int] = None
    is_active: bool = True

class AdminVehicleCreate(BaseModel):
    brand: str
    model: str
    plate: str
    color: Optional[str] = None
    capacity: Optional[int] = None

class AdminVehicleUpdate(BaseModel):
    brand: Optional[str] = None
    model: Optional[str] = None
    plate: Optional[str] = None
    color: Optional[str] = None
    capacity: Optional[int] = None
    is_active: Optional[bool] = None

class AdminAssignSelfRequest(BaseModel):
    vehicle_id: Optional[str] = None
    driver_display_name: Optional[str] = None

class BookingStatusUpdate(BaseModel):
    status: str

class CourseDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    course_id: str
    type: str  # quote | order_form | invoice
    url: str
    status: str
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class CourseStatusUpdateResponse(BaseModel):
    message: str
    status: str

class BookingCommissionUpdate(BaseModel):
    commission_override: float

class BookingCancelRequest(BaseModel):
    cancellation_reason: Optional[str] = None

class BookingCancellationDecision(BaseModel):
    approved: bool
    refund_amount: Optional[float] = None
    retain_supplementary_invoices: bool = False

class AdminCancellationRequest(BaseModel):
    cancellation_reason: Optional[str] = None
    refund_amount: Optional[float] = None
    retain_supplementary_invoices: bool = False

class DriverCancellationRequest(BaseModel):
    cancellation_reason: Optional[str] = None

class StatsResponse(BaseModel):
    total_bookings: int
    pending_bookings: int
    assigned_bookings: int
    completed_bookings: int
    total_clients: int
    total_drivers: int
    available_drivers: int

class PasswordResetRequest(BaseModel):
    email: EmailStr

class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str

# ==================== VEHICLE & PRICING MODELS ====================

class VehicleCategory(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    name: str  # e.g., "Berline", "Van", "Luxe"
    display_name: Optional[str] = None
    description: str
    price_per_km: float  # Prix par kilomètre en euros
    min_fare: float  # Tarif minimum
    has_wifi: Optional[bool] = None
    max_passengers: Optional[int] = None
    max_luggage: Optional[int] = None
    image_url: Optional[str] = None
    is_active: bool = True
    order: int = 0  # Pour l'ordre d'affichage

class VehicleCategoryCreate(BaseModel):
    name: str
    display_name: Optional[str] = None
    description: str
    price_per_km: float
    min_fare: float
    has_wifi: Optional[bool] = None
    max_passengers: Optional[int] = None
    max_luggage: Optional[int] = None
    image_url: Optional[str] = None
    order: int = 0

class VehicleCategoryUpdate(BaseModel):
    name: Optional[str] = None
    display_name: Optional[str] = None
    description: Optional[str] = None
    price_per_km: Optional[float] = None
    min_fare: Optional[float] = None
    has_wifi: Optional[bool] = None
    max_passengers: Optional[int] = None
    max_luggage: Optional[int] = None
    image_url: Optional[str] = None
    is_active: Optional[bool] = None
    order: Optional[int] = None

class LandingPriceCard(BaseModel):
    route: str = Field(min_length=1, max_length=100)
    price: str = Field(min_length=1, max_length=30)
    detail: str = Field(min_length=1, max_length=240)

class LandingFleetCard(BaseModel):
    key: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=60)
    details: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=240)
    price: str = Field(min_length=1, max_length=40)

class LandingPagePricing(BaseModel):
    key: str
    highlighted_title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    seo_title: str = Field(min_length=1, max_length=180)
    seo_description: str = Field(min_length=1, max_length=320)
    price_cards: List[LandingPriceCard] = Field(min_length=3, max_length=3)
    fleet_cards: List[LandingFleetCard] = Field(default_factory=list, max_length=4)

class UploadedVehicleImageDelete(BaseModel):
    url: str = Field(min_length=1, max_length=1000)

class PriceEstimate(BaseModel):
    category_id: str
    category_name: str
    distance_km: float
    duration_minutes: float
    base_price: float
    final_price: float
    min_fare: float
    price_per_km: float
    pricing_basis: str = "distance"
    disposition_hours: Optional[float] = None
    rate_label: Optional[str] = None

# ==================== FINANCIAL MODELS ====================

DEFAULT_CATEGORY_METADATA = {
    "Berline": {"has_wifi": True, "max_passengers": 4, "max_luggage": 4},
    "Van": {"has_wifi": True, "max_passengers": 7, "max_luggage": 8},
    "Luxe": {"has_wifi": True, "max_passengers": 3, "max_luggage": 3},
    "Green": {"has_wifi": True, "max_passengers": 3, "max_luggage": 3},
}

LEGACY_CATEGORY_METADATA = {
    "Berline": {"has_wifi": True, "max_passengers": 4, "max_luggage": 2},
    "Van": {"has_wifi": False, "max_passengers": 7, "max_luggage": 5},
    "Luxe": {"has_wifi": True, "max_passengers": 4, "max_luggage": 3},
    "Green": {"has_wifi": True, "max_passengers": 4, "max_luggage": 2},
}
LEGACY_CATEGORY_COMPATIBLE_VALUES = {
    "Berline": {"max_passengers": {3, 4}, "max_luggage": {2}},
    "Van": {"max_passengers": {7}, "max_luggage": {5, 7}},
    "Luxe": {"max_passengers": {3, 4}, "max_luggage": {3}},
    "Green": {"max_passengers": {4}, "max_luggage": {2, 3}},
}

CATEGORY_NAME_ALIASES = {
    "berline": "Berline",
    "comfort classique": "Berline",
    "confort classique": "Berline",
    "green": "Green",
    "comfort premium": "Green",
    "confort premium": "Green",
    "luxe": "Luxe",
    "prestige": "Luxe",
    "van": "Van",
}


def vehicle_category_reference_id(category: dict) -> str:
    normalized_name = str(category.get("name") or "").strip()
    if not normalized_name:
        raise ValueError("Vehicle category name is required")

    normalized_slug = unicodedata.normalize("NFKD", normalized_name).encode("ASCII", "ignore").decode("ASCII")
    normalized_slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized_slug).strip("-").lower()
    return str(category.get("id") or normalized_slug).strip()


def serialize_vehicle_category(category: dict) -> VehicleCategory:
    normalized_name = str(category.get("name") or "").strip()
    category_id = vehicle_category_reference_id(category)
    if not category_id:
        raise ValueError("Vehicle category id is required")

    return VehicleCategory(
        id=category_id,
        name=normalized_name,
        display_name=str(category.get("display_name") or "").strip() or None,
        description=str(category.get("description") or ""),
        price_per_km=float(category.get("price_per_km") or 0),
        min_fare=float(category.get("min_fare") or 0),
        has_wifi=category.get("has_wifi"),
        max_passengers=category.get("max_passengers"),
        max_luggage=category.get("max_luggage"),
        image_url=category.get("image_url"),
        is_active=category.get("is_active", True),
        order=category.get("order", 0),
    )


def normalize_category_name(category_name: Optional[str]) -> Optional[str]:
    if not category_name:
        return None
    normalized = unicodedata.normalize("NFKD", category_name).encode("ASCII", "ignore").decode("ASCII")
    normalized = re.sub(r"[-_]+", " ", normalized).strip().lower()
    return CATEGORY_NAME_ALIASES.get(normalized, category_name)


def _vehicle_category_reference_keys(value: Any) -> set[str]:
    text = str(value or "").strip()
    if not text:
        return set()

    readable = re.sub(r"[-_]+", " ", text)
    keys = set()
    for candidate in (text, readable):
        normalized = unicodedata.normalize("NFKD", candidate).encode("ASCII", "ignore").decode("ASCII")
        normalized = normalized.strip().lower()
        compact = re.sub(r"[^a-z0-9]+", "", normalized)
        if compact:
            keys.add(compact)
        canonical = normalize_category_name(candidate)
        if canonical and canonical != candidate:
            keys.add(re.sub(r"[^a-z0-9]+", "", str(canonical).strip().lower()))
    return keys


async def resolve_vehicle_category_document(
    category_ref: Optional[str],
    *,
    active_only: bool = False,
) -> Optional[dict]:
    normalized_ref = str(category_ref or "").strip()
    if not normalized_ref:
        return None

    active_filter = {"is_active": True} if active_only else {}
    category = await db.vehicle_categories.find_one(
        {"id": normalized_ref, **active_filter},
        {"_id": 0},
    )
    if category:
        return category

    reference_keys = _vehicle_category_reference_keys(normalized_ref)
    categories = await db.vehicle_categories.find(
        active_filter,
        {"_id": 0},
    ).to_list(100)
    for candidate in categories:
        candidate_id = None
        try:
            candidate_id = vehicle_category_reference_id(candidate)
        except ValueError:
            continue
        candidate_keys = set()
        for value in (
            candidate.get("id"),
            candidate.get("name"),
            candidate.get("display_name"),
            candidate_id,
        ):
            candidate_keys.update(_vehicle_category_reference_keys(value))
        if reference_keys.intersection(candidate_keys):
            return candidate
    return None


async def ensure_default_vehicle_categories() -> None:
    existing_categories = await db.vehicle_categories.count_documents({})
    if existing_categories == 0:
        default_categories = [
            {
                "id": str(uuid.uuid4()),
                "name": "Berline",
                "description": "Comfort et elegance pour vos trajets quotidiens. Mercedes Classe E, BMW Serie 5.",
                "price_per_km": 2.50,
                "min_fare": 25.00,
                "has_wifi": True,
                "max_passengers": 4,
                "max_luggage": 4,
                "image_url": "https://images.unsplash.com/photo-1555215695-3004980ad54e?w=400",
                "is_active": True,
                "order": 1
            },
            {
                "id": str(uuid.uuid4()),
                "name": "Van",
                "description": "Ideal pour les groupes jusqu'a 7 personnes. Mercedes Classe V, Volkswagen Caravelle.",
                "price_per_km": 3.00,
                "min_fare": 35.00,
                "has_wifi": True,
                "max_passengers": 7,
                "max_luggage": 8,
                "image_url": "https://images.unsplash.com/photo-1559416523-140ddc3d238c?w=400",
                "is_active": True,
                "order": 2
            },
            {
                "id": str(uuid.uuid4()),
                "name": "Luxe",
                "description": "Experience premium avec vehicules haut de gamme. Mercedes Classe S, BMW Serie 7.",
                "price_per_km": 4.00,
                "min_fare": 50.00,
                "has_wifi": True,
                "max_passengers": 3,
                "max_luggage": 3,
                "image_url": "https://images.unsplash.com/photo-1563720360172-67b8f3dce741?w=400",
                "is_active": True,
                "order": 3
            },
            {
                "id": str(uuid.uuid4()),
                "name": "Green",
                "description": "Vehicules electriques et hybrides pour un transport eco-responsable. Tesla Model S, Mercedes EQS.",
                "price_per_km": 2.80,
                "min_fare": 30.00,
                "has_wifi": True,
                "max_passengers": 3,
                "max_luggage": 3,
                "image_url": "https://images.unsplash.com/photo-1560958089-b8a1929cea89?w=400",
                "is_active": True,
                "order": 4
            }
        ]
        await db.vehicle_categories.insert_many(default_categories)
        logger.info("Default vehicle categories created")
        return

    categories = await db.vehicle_categories.find(
        {},
        {
            "_id": 1,
            "id": 1,
            "name": 1,
            "display_name": 1,
            "has_wifi": 1,
            "max_passengers": 1,
            "max_luggage": 1,
        },
    ).to_list(100)
    updated_categories = 0
    for category in categories:
        category_name = str(category.get("name") or "").strip()
        canonical_name = normalize_category_name(category_name)
        expected_metadata = DEFAULT_CATEGORY_METADATA.get(canonical_name, {})
        legacy_metadata = LEGACY_CATEGORY_METADATA.get(canonical_name, {})
        fields_to_update = {}
        if category_name and not category.get("id"):
            fields_to_update["id"] = str(uuid.uuid4())
        for field_name, expected_value in expected_metadata.items():
            current_value = category.get(field_name)
            legacy_value = legacy_metadata.get(field_name)
            compatible_values = LEGACY_CATEGORY_COMPATIBLE_VALUES.get(canonical_name, {}).get(field_name, set())
            should_update = (
                current_value is None
                or current_value == legacy_value
                or current_value in compatible_values
            )
            if should_update and current_value != expected_value:
                fields_to_update[field_name] = expected_value

        if fields_to_update:
            category_filter = (
                {"_id": category["_id"]}
                if category.get("_id") is not None
                else {"id": category.get("id")} if category.get("id") else {"name": category_name}
            )
            await db.vehicle_categories.update_one(category_filter, {"$set": fields_to_update})
            updated_categories += 1

    if updated_categories:
        logger.info("Backfilled vehicle category metadata for %s categories", updated_categories)


def normalize_driver_document(driver_doc: dict) -> Optional[DriverResponse]:
    if not driver_doc:
        return None

    normalized_role = str(driver_doc.get("role") or "driver").strip().lower()
    if normalized_role not in {"driver", "chauffeur"}:
        return None

    normalized_driver = {
        "id": str(driver_doc.get("id") or "").strip(),
        "email": str(driver_doc.get("email") or "").strip(),
        "name": str(driver_doc.get("name") or "").strip(),
        "phone": str(driver_doc.get("phone") or "").strip(),
        "role": "driver",
        "vehicle_model": str(driver_doc.get("vehicle_model") or driver_doc.get("vehicle") or "").strip(),
        "vehicle_plate": str(driver_doc.get("vehicle_plate") or driver_doc.get("plate") or "").strip(),
        "is_available": bool(driver_doc.get("is_available", True)),
        "created_at": driver_doc.get("created_at") or datetime.now(timezone.utc),
    }
    if not normalized_driver["id"] or not normalized_driver["email"] or not normalized_driver["name"]:
        return None

    return DriverResponse(**normalized_driver)


def select_disposition_rate(rates: List[dict], requested_hours: float) -> Optional[dict]:
    active_rates = sorted(
        [rate for rate in rates if rate.get("is_active", True)],
        key=lambda rate: rate.get("duration_hours", 0),
    )
    if not active_rates:
        return None

    exact_rate = next(
        (
            rate
            for rate in active_rates
            if abs(float(rate.get("duration_hours", 0)) - requested_hours) < 1e-9
        ),
        None,
    )
    if exact_rate:
        return exact_rate

    next_rate = next(
        (rate for rate in active_rates if float(rate.get("duration_hours", 0)) >= requested_hours),
        None,
    )
    return next_rate or active_rates[-1]


def validate_booking_status_transition(current_status: str, new_status: str) -> None:
    current_status = normalize_booking_status(current_status)
    new_status = normalize_booking_status(new_status)

    if current_status == new_status:
        return

    allowed_transitions = {
        "DRAFT": {"QUOTE_SENT", "cancelled"},
        "QUOTE_SENT": {"QUOTE_ACCEPTED", "DRAFT", "cancelled"},
        "QUOTE_ACCEPTED": {"ORDER_ISSUED", "ASSIGNED", "cancelled"},
        "ORDER_ISSUED": {"ASSIGNED", "cancelled"},
        "ASSIGNED": {"IN_PROGRESS", "QUOTE_ACCEPTED", "cancellation_requested", "cancelled"},
        "IN_PROGRESS": {"COMPLETED", "cancellation_requested"},
        "COMPLETED": {"INVOICED"},
        "INVOICED": {"PAID"},
        "PAID": set(),
        "cancellation_requested": {"cancelled", "ASSIGNED", "QUOTE_ACCEPTED"},
        "cancelled": set(),
    }

    valid_next_statuses = allowed_transitions.get(current_status, set())
    if new_status not in valid_next_statuses:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Transition de statut invalide: {current_status} → {new_status}. "
                f"Valeurs acceptées: {sorted(valid_next_statuses)}"
            ),
        )


def status_at_or_after(status: Optional[str], reference_status: str) -> bool:
    normalized = normalize_booking_status(status)
    if normalized not in BOOKING_STATUS_FLOW:
        return False
    return BOOKING_STATUS_FLOW.index(normalized) >= BOOKING_STATUS_FLOW.index(reference_status)


def ensure_client_invoice_available(booking: dict) -> None:
    if booking.get("has_issued_invoice"):
        return
    current_status = normalize_booking_status(booking.get("status"))
    if not status_at_or_after(current_status, "COMPLETED"):
        raise HTTPException(status_code=400, detail="La facture n'est disponible qu'après une course terminée")


async def create_course_document(
    booking: dict,
    document_type: str,
    document_status: str,
    created_by: Optional[str] = None,
    *,
    url: Optional[str] = None,
) -> dict:
    if document_type not in {"quote", "order_form", "invoice"}:
        raise HTTPException(status_code=400, detail="Type de document invalide")

    now = datetime.now(timezone.utc)
    booking_id = booking["id"]
    document_url = url or f"/api/courses/{booking_id}/documents/{document_type}"
    existing = await db.course_documents.find_one({"course_id": booking_id, "type": document_type}, {"_id": 0})

    if existing:
        updated_doc = {
            **existing,
            "url": document_url,
            "status": document_status,
            "created_by": created_by or existing.get("created_by"),
            "updated_at": now,
        }
        await db.course_documents.update_one(
            {"id": existing["id"]},
            {"$set": {
                "url": updated_doc["url"],
                "status": updated_doc["status"],
                "created_by": updated_doc["created_by"],
                "updated_at": updated_doc["updated_at"],
            }},
        )
        return updated_doc

    document = {
        "id": str(uuid.uuid4()),
        "course_id": booking_id,
        "type": document_type,
        "url": document_url,
        "status": document_status,
        "created_by": created_by,
        "created_at": now,
        "updated_at": now,
    }
    await db.course_documents.insert_one(document)
    return document


async def log_booking_status_transition(
    booking_id: str,
    previous_status: Optional[str],
    new_status: Optional[str],
    actor_id: Optional[str],
) -> None:
    prev = normalize_booking_status(previous_status)
    nxt = normalize_booking_status(new_status)
    if prev == nxt:
        return
    await db.booking_status_history.insert_one(
        {
            "id": str(uuid.uuid4()),
            "course_id": booking_id,
            "from_status": prev,
            "to_status": nxt,
            "changed_by": actor_id,
            "changed_at": datetime.now(timezone.utc),
        }
    )

class CommissionSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    commission_rate: float  # ex: 0.10 = 10%
    tva_client_rate: float  # ex: 0.10 = 10%
    tva_commission_rate: float  # ex: 0.20 = 20%
    company_name: str = "Econnect VTC"
    company_address: str = "À compléter"
    company_phone: str = "À compléter"
    company_email: str = "À compléter"
    company_siret: str = "À compléter"
    company_vtc_number: str = "À compléter"
    company_vat_number: str = "À compléter"
    company_iban: str = "À compléter"
    booking_alert_email: str = "reservation@econnect-vtc.com"
    updated_at: datetime

class CommissionSettingsUpdate(BaseModel):
    commission_rate: Optional[float] = None
    tva_client_rate: Optional[float] = None
    tva_commission_rate: Optional[float] = None
    company_name: Optional[str] = None
    company_address: Optional[str] = None
    company_phone: Optional[str] = None
    company_email: Optional[str] = None
    company_siret: Optional[str] = None
    company_vtc_number: Optional[str] = None
    company_vat_number: Optional[str] = None
    company_iban: Optional[str] = None
    booking_alert_email: Optional[EmailStr] = None

class FinancialStats(BaseModel):
    total_revenue_ttc: float
    total_revenue_ht: float
    total_tva_client: float
    total_commission_ttc: float
    total_commission_ht: float
    total_tva_commission: float
    total_driver_earnings: float
    commission_rate: float
    completed_bookings_count: int

class DriverEarning(BaseModel):
    model_config = ConfigDict(extra="ignore")
    booking_id: str
    pickup_address: str
    dropoff_address: str
    pickup_date: str
    pickup_time: str
    price_ttc: float
    commission_ttc: float
    driver_earning: float
    status: str
    created_at: datetime
    entry_id: Optional[str] = None
    is_supplementary: bool = False

class InvoiceMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    invoice_number: str
    booking_id: str
    client_name: str
    client_email: str
    amount_ttc: float
    amount_ht: float
    tva_amount: float
    tva_rate: Optional[float]
    type: str  # "quote", "invoice", "order", "driver", "commission", "activity"
    created_at: datetime

# ==================== AUTH HELPERS ====================

def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))

# Password policy: ≥10 chars, at least one uppercase, one lowercase, one special character.
_PASSWORD_MIN_LENGTH = 10
_RE_UPPERCASE = re.compile(r'[A-Z]')
_RE_LOWERCASE = re.compile(r'[a-z]')
_RE_SPECIAL   = re.compile(r'[^A-Za-z0-9]')

def validate_password_strength(password: str) -> Optional[str]:
    """Return a French error message if *password* does not meet the policy, else None."""
    if len(password) < _PASSWORD_MIN_LENGTH:
        return f"Le mot de passe doit contenir au moins {_PASSWORD_MIN_LENGTH} caractères"
    if not _RE_UPPERCASE.search(password):
        return "Le mot de passe doit contenir au moins une lettre majuscule"
    if not _RE_LOWERCASE.search(password):
        return "Le mot de passe doit contenir au moins une lettre minuscule"
    if not _RE_SPECIAL.search(password):
        return "Le mot de passe doit contenir au moins un caractère spécial"
    return None

def create_access_token(user_id: str, email: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=24),
        "type": "access"
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def create_refresh_token(user_id: str) -> str:
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
        "type": "refresh"
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_driver_order_token(booking_id: str, driver_id: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "type": "driver_order_download",
        "booking_id": booking_id,
        "driver_id": driver_id,
        "iat": now,
        "exp": now + timedelta(days=30),
    }, JWT_SECRET, algorithm=JWT_ALGORITHM)


def driver_order_download_url(booking_id: str, driver_id: str, base_url: str) -> str:
    token = create_driver_order_token(booking_id, driver_id)
    public_base = os.environ.get("BACKEND_URL", str(base_url)).rstrip("/")
    return f"{public_base}/api/driver/bookings/{booking_id}/order-pdf?{urlencode({'token': token})}"

async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Non authentifié")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Type de token invalide")
        user = await db.users.find_one({"id": payload["sub"]})
        if not user:
            raise HTTPException(status_code=401, detail="Utilisateur non trouvé")
        user.pop("_id", None)
        user.pop("password_hash", None)
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expiré")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token invalide")

async def require_admin(request: Request) -> dict:
    user = await get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Accès administrateur requis")
    return user

async def require_driver(request: Request) -> dict:
    user = await get_current_user(request)
    if user.get("role") != "driver":
        raise HTTPException(status_code=403, detail="Accès chauffeur requis")
    return user

def round_amount(value: float) -> float:
    # Small epsilon helps avoid floating-point artifacts so values like 1.005 round to 1.01.
    return round(value + 1e-9, 2)

def get_default_commission_settings() -> dict:
    return {
        "id": str(uuid.uuid4()),
        "commission_rate": 0.10,
        "tva_client_rate": 0.10,
        "tva_commission_rate": 0.20,
        "company_name": "Econnect VTC",
        "company_address": "À compléter",
        "company_phone": "À compléter",
        "company_email": "À compléter",
        "company_siret": "À compléter",
        "company_vtc_number": "À compléter",
        "company_vat_number": "À compléter",
        "company_iban": "À compléter",
        "booking_alert_email": "reservation@econnect-vtc.com",
        "updated_at": datetime.now(timezone.utc)
    }

async def get_commission_settings() -> dict:
    settings = await db.commission_settings.find_one({}, {"_id": 0})
    if settings:
        return settings
    defaults = get_default_commission_settings()
    await db.commission_settings.insert_one(defaults)
    return defaults

# Client VAT business rule (easy to adjust if regulation changes)
CLIENT_TVA_RATE_STANDARD_COURSE = 0.10
CLIENT_TVA_RATE_DISPOSITION = 0.20
PAYMENT_METHOD_LABELS = {
    "cb": "Carte bancaire",
    "cash": "Espèces",
    "tpe": "TPE au chauffeur",
    "virement": "Virement bancaire",
    "invoice": "Sur facture",
}
PAYMENT_STATUS_LABELS = {
    "pending": "À payer",
    "partially_paid": "Paiement partiel",
    "paid": "Payée",
    "failed": "Paiement échoué",
    "refunded": "Remboursée",
    "partially_refunded": "Partiellement remboursée",
    "not_required": "À payer",
}

def is_disposition_transfer(transfer_type: Optional[str]) -> bool:
    """Return True when the transfer type corresponds to a disposition service.

    Input text is normalized (lowercase + accent removal) so variants such as
    "mise à disposition" are matched reliably.
    """
    normalized = ''.join(
        char for char in unicodedata.normalize("NFD", str(transfer_type or "").lower()) if unicodedata.category(char) != "Mn"
    ).strip()
    return "disposition" in normalized

def get_client_tva_rate_for_booking(booking: Optional[dict]) -> float:
    """Resolve client VAT rate from booking type.

    Args:
        booking: Booking payload containing transfer_type.
    Returns:
        20% for disposition, 10% for other client courses.
    """
    if is_disposition_transfer((booking or {}).get("transfer_type")):
        return CLIENT_TVA_RATE_DISPOSITION
    return CLIENT_TVA_RATE_STANDARD_COURSE

def normalize_payment_method_code(value: Any, fallback: Any = None) -> Optional[str]:
    source = str(value or fallback or "").strip().lower()
    normalized = ''.join(
        char for char in unicodedata.normalize("NFD", source) if unicodedata.category(char) != "Mn"
    )
    if any(token in normalized for token in ["cb", "carte", "card", "bleue", "bleu"]):
        return "cb"
    if any(token in normalized for token in ["cash", "espece", "especes"]):
        return "cash"
    if "tpe" in normalized or "terminal" in normalized:
        return "tpe"
    if "virement" in normalized or "transfer" in normalized:
        return "virement"
    if "invoice" in normalized or "facture" in normalized:
        return "invoice"
    return None

def normalize_payment_status_code(value: Any) -> Optional[str]:
    source = str(value or "").strip().lower()
    normalized = ''.join(
        char for char in unicodedata.normalize("NFD", source) if unicodedata.category(char) != "Mn"
    )
    normalized_key = normalized.replace("-", "_").replace(" ", "_")
    if normalized in {"paid", "payee", "paye"}:
        return "paid"
    if normalized in {"pending", "due", "a payer", "a_payer", "unpaid"}:
        return "pending"
    if normalized_key in {"partially_paid", "partial_paid", "partiellement_paye", "partiellement_payee", "paiement_partiel"}:
        return "partially_paid"
    if normalized in PAYMENT_STATUS_LABELS:
        return normalized
    if normalized_key in PAYMENT_STATUS_LABELS:
        return normalized_key
    return None

def get_payment_method_label(value: Any, fallback: Any = None) -> str:
    code = normalize_payment_method_code(value, fallback=fallback)
    return PAYMENT_METHOD_LABELS.get(code, "N/A")

def get_payment_status_label(value: Any, default: str = "N/A") -> str:
    code = normalize_payment_status_code(value)
    return PAYMENT_STATUS_LABELS.get(code, default)

def normalize_manual_payments(value: Any) -> List[dict]:
    normalized_payments = []
    for entry in value or []:
        if not isinstance(entry, dict):
            continue
        try:
            amount = round_amount(float(entry.get("amount")))
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        paid_at = entry.get("paid_at")
        if isinstance(paid_at, str):
            try:
                paid_at = datetime.fromisoformat(paid_at.replace("Z", "+00:00"))
            except ValueError:
                continue
        elif isinstance(paid_at, (int, float)):
            paid_at = datetime.fromtimestamp(float(paid_at), tz=timezone.utc)
        elif not isinstance(paid_at, datetime):
            continue
        normalized_payments.append({
            "amount": amount,
            "paid_at": paid_at,
            "admin_id": entry.get("admin_id"),
            "admin_name": entry.get("admin_name"),
            "admin_email": entry.get("admin_email"),
            "note": entry.get("note"),
        })
    return normalized_payments

def resolve_client_paid_amount(booking: Optional[dict]) -> Optional[float]:
    if not booking or booking.get("admin_deleted_at"):
        return None
    paid_amount = booking.get("paid_amount")
    if paid_amount is None:
        manual_payments = normalize_manual_payments(booking.get("manual_payments"))
        if manual_payments:
            paid_amount = sum(payment.get("amount", 0.0) for payment in manual_payments)
    if paid_amount is None and normalize_payment_status_code(booking.get("payment_status")) == "paid":
        paid_amount = booking.get("estimated_price")
    if paid_amount is None:
        return None
    try:
        return round_amount(float(paid_amount))
    except (TypeError, ValueError):
        return None

def compute_client_remaining_amount(booking: Optional[dict]) -> Optional[float]:
    if not booking or booking.get("estimated_price") is None:
        return None
    try:
        estimated_price = round_amount(float(booking.get("estimated_price")))
    except (TypeError, ValueError):
        return None
    paid_amount = resolve_client_paid_amount(booking) or 0.0
    return round_amount(max(estimated_price - paid_amount, 0.0))

def enrich_booking_payment_tracking(booking: Optional[dict]) -> Optional[dict]:
    if not booking or booking.get("admin_deleted_at"):
        return booking
    booking["payment_status"] = normalize_payment_status_code(booking.get("payment_status")) or "pending"
    booking["payment_method"] = normalize_payment_method_code(booking.get("payment_method"), fallback=booking.get("notes"))
    booking["manual_payments"] = normalize_manual_payments(booking.get("manual_payments"))
    paid_amount = resolve_client_paid_amount(booking)
    if paid_amount is not None:
        booking["paid_amount"] = paid_amount
    remaining_amount = compute_client_remaining_amount(booking)
    if remaining_amount is not None:
        booking["remaining_amount"] = remaining_amount
    return booking

async def get_document_driver_profile(booking: dict) -> Optional[dict]:
    if bool(booking.get("fulfilled_by_admin")) or not booking.get("driver_id"):
        return None
    return await db.users.find_one({"id": booking.get("driver_id"), "role": build_driver_role_query()}, {"_id": 0})

async def build_document_issuer_profile(booking: dict, settings: dict, driver: Optional[dict] = None) -> dict:
    """Build issuer details for generated documents.

    Uses main company information for admin-fulfilled bookings, and switches to
    driver/company fields when the booking is assigned to a non-admin driver.
    """
    issuer = {
        "name": settings["company_name"],
        "address": settings["company_address"],
        "email": settings["company_email"],
        "phone": settings.get("company_phone", "À compléter"),
        "siret": settings["company_siret"],
        "vtc_number": settings["company_vtc_number"],
        "vat_number": settings.get("company_vat_number") or settings.get("company_tva_number"),
        "is_driver_issuer": False,
    }

    if bool(booking.get("fulfilled_by_admin")) or not booking.get("driver_id"):
        return issuer

    driver = driver or await get_document_driver_profile(booking)
    if not driver:
        return issuer

    return {
        "name": driver.get("company_name") or driver.get("name") or issuer["name"],
        "address": driver.get("company_address") or driver.get("address") or issuer["address"],
        "email": driver.get("company_email") or driver.get("email") or issuer["email"],
        "phone": driver.get("company_phone") or driver.get("phone") or issuer["phone"],
        "siret": driver.get("company_siret") or issuer["siret"],
        "vtc_number": driver.get("company_vtc_number") or issuer["vtc_number"],
        "vat_number": driver.get("company_vat_number") or driver.get("company_tva_number") or issuer.get("vat_number"),
        "is_driver_issuer": True,
    }

def compute_financial_breakdown(
    price_ttc: float,
    commission_rate: float,
    tva_client_rate: float,
    tva_commission_rate: float,
    commission_override: Optional[float] = None,
    fulfilled_by_admin: bool = False
) -> dict:
    safe_price_ttc = float(price_ttc or 0)
    if fulfilled_by_admin:
        commission_ttc = 0.0
    elif commission_override is not None:
        commission_ttc = float(commission_override)
    else:
        commission_ttc = safe_price_ttc * commission_rate
    driver_earning = 0.0 if fulfilled_by_admin else safe_price_ttc - commission_ttc

    price_ht = safe_price_ttc / (1 + tva_client_rate) if (1 + tva_client_rate) > 0 else safe_price_ttc
    tva_client = safe_price_ttc - price_ht

    commission_ht = commission_ttc / (1 + tva_commission_rate) if (1 + tva_commission_rate) > 0 else commission_ttc
    tva_commission = commission_ttc - commission_ht

    return {
        "price_ttc": round_amount(safe_price_ttc),
        "price_ht": round_amount(price_ht),
        "tva_client": round_amount(tva_client),
        "commission_ttc": round_amount(commission_ttc),
        "commission_ht": round_amount(commission_ht),
        "tva_commission": round_amount(tva_commission),
        "driver_earning": round_amount(driver_earning),
    }


def resolve_financial_breakdown(booking: dict, settings: dict) -> dict:
    snapshot = booking.get("financial_snapshot")
    if isinstance(snapshot, dict) and snapshot:
        return snapshot
    price = booking.get("estimated_price")
    if price is None:
        return {
            "price_ttc": 0.0,
            "price_ht": 0.0,
            "tva_client": 0.0,
            "commission_ttc": 0.0,
            "commission_ht": 0.0,
            "tva_commission": 0.0,
            "driver_earning": 0.0,
        }
    return compute_financial_breakdown(
        price,
        settings["commission_rate"],
        get_client_tva_rate_for_booking(booking),
        settings["tva_commission_rate"],
        booking.get("commission_override"),
        bool(booking.get("fulfilled_by_admin")),
    )

async def get_next_sequential_number() -> str:
    """Get the next sequential 6-digit invoice number (000001 to 999999)."""
    result = await db.counters.find_one_and_update(
        {"_id": "invoice_seq"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    seq = result["seq"]
    if seq > 999999:
        raise HTTPException(
            status_code=500,
            detail="La limite de numérotation des factures (999999) a été atteinte. Contactez l'administrateur."
        )
    return str(seq).zfill(6)

def generate_financial_pdf(booking: dict, settings: dict, document_type: str, document_number: str) -> bytes:
    booking_reference = booking_short_reference(booking.get("id"))
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # ---- colour palette ----
    GOLD      = (0.0, 0.0, 0.0)
    GOLD_LIGHT = (0.92, 0.92, 0.92)   # light grey for table headers
    DARK      = (0.08, 0.08, 0.08)
    DARK_GREY = (0.12, 0.12, 0.12)
    MID_GREY  = (0.30, 0.30, 0.30)
    LIGHT_BG  = (0.97, 0.97, 0.97)    # light grey panel background
    WHITE     = (1.0,  1.0,  1.0)
    PRIMARY_TEXT = DARK

    def set_fill(rgb):
        c.setFillColorRGB(*rgb)

    def set_stroke(rgb):
        c.setStrokeColorRGB(*rgb)

    if booking.get("estimated_price") is None:
        raise HTTPException(status_code=400, detail="Montant de course indisponible")

    resolved_client_tva_rate = get_client_tva_rate_for_booking(booking)
    breakdown = booking.get("financial_snapshot") or compute_financial_breakdown(
        booking["estimated_price"],
        settings["commission_rate"],
        resolved_client_tva_rate,
        settings["tva_commission_rate"],
        booking.get("commission_override"),
        bool(booking.get("fulfilled_by_admin"))
    )

    title_map = {
        "quote": "DEVIS CLIENT",
        "invoice": "FACTURE CLIENT",
        "order": "BON DE COMMANDE",
        "driver": "FACTURE CHAUFFEUR",
        "commission": "FACTURE COMMISSION",
        "activity": "RELEVÉ D'ACTIVITÉ",
    }
    title = title_map.get(document_type, "DOCUMENT")
    is_order_document = document_type == "order"
    is_quote_document = document_type == "quote"
    is_invoice_document = document_type in {"invoice", "quote"}
    is_commission_document = document_type == "commission"
    is_driver_statement = document_type in ("driver", "activity")
    if is_order_document:
        GOLD = (0.83, 0.69, 0.22)
        GOLD_LIGHT = (0.18, 0.15, 0.08)
        DARK_GREY = (0.09, 0.09, 0.09)
        MID_GREY = (0.78, 0.78, 0.78)
        LIGHT_BG = (0.13, 0.13, 0.13)
        PRIMARY_TEXT = (0.95, 0.95, 0.95)
    issuer = booking.get("issuer", {
        "name": settings["company_name"],
        "address": settings["company_address"],
        "email": settings["company_email"],
        "phone": settings.get("company_phone", "À compléter"),
        "siret": settings["company_siret"],
        "vtc_number": settings["company_vtc_number"],
        "vat_number": settings.get("company_vat_number") or settings.get("company_tva_number"),
        "is_driver_issuer": False,
    })

    distance_km = None
    try:
        raw_distance = booking.get("distance_km")
        if raw_distance is not None:
            parsed_distance = float(raw_distance)
            if parsed_distance > 0:
                distance_km = round_amount(parsed_distance)
    except (TypeError, ValueError):
        distance_km = None

    unit_price_ht = None
    try:
        raw_price_per_km = booking.get("price_per_km")
        if raw_price_per_km is not None and float(raw_price_per_km) > 0:
            unit_price_ht = round_amount(float(raw_price_per_km))
        elif distance_km:
            unit_price_ht = round_amount(breakdown["price_ht"] / distance_km)
    except (TypeError, ValueError, ZeroDivisionError):
        unit_price_ht = None

    line_price_ht = breakdown["price_ht"]
    if distance_km and unit_price_ht:
        line_price_ht = round_amount(distance_km * unit_price_ht)
    payment_method = normalize_payment_method_code(booking.get("payment_method"), fallback=booking.get("notes"))
    is_admin_fulfillment = bool(booking.get("fulfilled_by_admin"))
    driver_display_name = (
        booking.get("document_driver_name")
        or booking.get("driver_name")
        or settings["company_name"]
        or "N/A"
    )
    driver_company_name = (
        booking.get("document_driver_company")
        or (settings["company_name"] if is_admin_fulfillment else issuer.get("name"))
        or settings["company_name"]
        or "N/A"
    )
    driver_phone = (
        booking.get("document_driver_phone")
        or (settings.get("company_phone") if is_admin_fulfillment else issuer.get("phone"))
        or "À compléter"
    )
    driver_vtc_number = (
        booking.get("document_driver_vtc_number")
        or (settings.get("company_vtc_number") if is_admin_fulfillment else issuer.get("vtc_number"))
        or "À compléter"
    )
    driver_vehicle_plate = (
        booking.get("document_driver_vehicle_plate")
        or booking.get("admin_vehicle_plate")
        or "À compléter"
    )

    def clean_pdf_value(value, *, allow_zero: bool = False) -> str:
        """Normalize a PDF field value into printable text.

        Args:
            value: Raw value coming from the booking, driver profile, or settings.
            allow_zero: When True, a numeric zero is preserved instead of treated as missing.
        Returns:
            A printable string, using "N/A" for missing or placeholder values and
            formatting datetimes as "dd/mm/YYYY à HH:MM".
        """
        if value is None:
            return "N/A"
        if isinstance(value, datetime):
            dt_value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return dt_value.astimezone(timezone.utc).strftime("%d/%m/%Y à %H:%M")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value == 0 and not allow_zero:
                return "N/A"
            return str(int(value)) if float(value).is_integer() else f"{value}"

        text = str(value).strip()
        normalized = ''.join(
            char for char in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(char) != "Mn"
        )
        if not text or normalized in {"a completer", "n/a", "na", "none", "null"}:
            return "N/A"
        return text

    def wrap_pdf_text(value: Any, max_width: float, font_name: str = "Helvetica", font_size: float = 8.7) -> list[str]:
        text = " ".join(clean_pdf_value(value).splitlines()).strip() or "N/A"
        return simpleSplit(text, font_name, font_size, max_width) or [text]

    def format_schedule(date_value: Any, time_value: Any) -> str:
        """Combine separate date/time inputs into a single printable reservation slot.

        Args:
            date_value: Date-like value already stored on the booking.
            time_value: Time-like value already stored on the booking.
        Returns:
            A single string in the form "<date> à <time>", or the non-missing part
            when only one component is available.
        """
        date_text = clean_pdf_value(date_value)
        time_text = clean_pdf_value(time_value)
        if date_text == "N/A":
            return time_text
        if time_text == "N/A":
            return date_text
        return f"{date_text} à {time_text}"

    def format_booking_creation(value: Any) -> str:
        """Format the booking creation timestamp for the order form header.

        Args:
            value: A datetime instance, an ISO-8601 string, or any other raw value.
        Returns:
            A normalized printable timestamp when parsing succeeds, otherwise the
            best-effort cleaned string or "N/A".
        """
        if isinstance(value, datetime):
            return clean_pdf_value(value)
        if value is None:
            return "N/A"

        raw_text = str(value).strip()
        if not raw_text:
            return "N/A"

        try:
            parsed_value = datetime.fromisoformat(raw_text.replace("Z", "+00:00"))
            return clean_pdf_value(parsed_value)
        except ValueError:
            return clean_pdf_value(raw_text)

    normalized_category_name = normalize_category_name(booking.get("vehicle_category_name"))
    category_metadata = (
        DEFAULT_CATEGORY_METADATA.get(normalized_category_name or "")
        or LEGACY_CATEGORY_METADATA.get(normalized_category_name or "")
        or {}
    )
    passenger_count = (
        booking.get("passenger_count")
        or booking.get("number_of_passengers")
        or booking.get("passengers")
        or category_metadata.get("max_passengers")
    )
    luggage_count = (
        booking.get("luggage_count")
        or booking.get("number_of_luggage")
        or booking.get("bag_count")
        or category_metadata.get("max_luggage")
    )
    reservation_datetime = format_booking_creation(booking.get("created_at"))
    pickup_datetime = format_schedule(booking.get("pickup_date"), booking.get("pickup_time"))
    payment_method_label = get_payment_method_label(booking.get("payment_method"), fallback=booking.get("notes"))
    payment_status_label = get_payment_status_label(booking.get("payment_status"), default="À payer")
    options_parts = []
    if clean_pdf_value(luggage_count, allow_zero=True) != "N/A":
        options_parts.append(f"{clean_pdf_value(luggage_count, allow_zero=True)} bagage(s) max")
    notes_value = clean_pdf_value(booking.get("notes"))
    if notes_value != "N/A":
        options_parts.append(notes_value)
    bagages_options = " • ".join(options_parts) if options_parts else "N/A"

    if is_invoice_document:
        INVOICE_GOLD = (0.83, 0.69, 0.22)
        INVOICE_DARK = (0.10, 0.10, 0.10)
        INVOICE_BORDER = (0.82, 0.82, 0.82)
        INVOICE_MUTED = (0.38, 0.38, 0.38)
        INVOICE_LIGHT = (0.96, 0.96, 0.96)
        # Slightly lighter shade for section header backgrounds (reduced opacity)
        INVOICE_HEADER_BG = (0.28, 0.28, 0.28)

        def draw_wrapped_text(x_pos: float, y_pos: float, text: str, max_width: float, line_height: float = 10.5) -> float:
            safe_text = text or "N/A"
            lines = simpleSplit(safe_text, "Helvetica", 9.2, max_width) or [safe_text]
            for index, line in enumerate(lines):
                c.drawString(x_pos, y_pos - (index * line_height), line)
            return len(lines) * line_height

        def draw_party_box(x_pos: float, top_y: float, width_box: float, title_text: str, lines: list[str], height_box: float = 108) -> None:
            bottom_y = top_y - height_box
            set_stroke(INVOICE_BORDER)
            c.setLineWidth(0.9)
            c.rect(x_pos, bottom_y, width_box, height_box, fill=0, stroke=1)
            set_fill(INVOICE_HEADER_BG)
            c.rect(x_pos, top_y - 22, width_box, 22, fill=1, stroke=0)
            set_fill(WHITE)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(x_pos + 12, top_y - 15, title_text)
            cursor_y = top_y - 38
            set_fill(DARK)
            for index, line in enumerate(lines):
                c.setFont("Helvetica-Bold" if index == 0 else "Helvetica", 9.2)
                consumed = draw_wrapped_text(x_pos + 12, cursor_y, line, width_box - 24)
                cursor_y -= consumed + 3

        now_str = datetime.now(timezone.utc).strftime("%d/%m/%Y")
        due_date = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%d/%m/%Y")
        company_iban = clean_pdf_value(settings.get("company_iban"))
        normalized_company_iban = ''.join(
            char for char in unicodedata.normalize("NFD", company_iban.strip().lower()) if unicodedata.category(char) != "Mn"
        )
        has_real_company_iban = normalized_company_iban not in {"", "n/a", "na", "none", "null", "a completer"}
        should_show_iban = not is_quote_document and payment_method == "virement" and has_real_company_iban
        # Support legacy `company_tva_number` while `company_vat_number` is the canonical VAT key.
        company_vat_number = clean_pdf_value(settings.get("company_vat_number") or settings.get("company_tva_number"))
        service_description = "Mise à disposition VTC" if is_disposition_transfer(booking.get("transfer_type")) else "Courses effectuées"
        invoice_qty = "1"
        document_label = "DEVIS" if is_quote_document else "FACTURE"
        secondary_date_label = "Validité" if is_quote_document else "Échéance"
        info_box_title = "INFORMATIONS DE VALIDATION" if is_quote_document else "INFORMATIONS DE PAIEMENT"
        payment_method_prefix = "Mode de paiement prévu" if is_quote_document else "Mode de paiement"
        status_value = "Devis envoyé" if is_quote_document else payment_status_label
        client_lines = [
            clean_pdf_value(booking.get("client_name")),
            clean_pdf_value(booking.get("client_email")),
            clean_pdf_value(booking.get("client_phone")),
        ]
        if issuer.get("is_driver_issuer"):
            partner_vat_number = clean_pdf_value(
                booking.get("document_driver_company_vat_number")
                or booking.get("document_driver_company_tva_number")
                or issuer.get("vat_number")
                or issuer.get("company_vat_number")
                or issuer.get("company_tva_number")
            )
            partner_phone_number = clean_pdf_value(
                issuer.get("phone")
                or booking.get("document_driver_phone")
                or booking.get("driver_phone")
            )
            driver_name = clean_pdf_value(
                issuer.get("driver_name")
                or booking.get("driver_name")
            )
            issuer_lines = [
                "Facture émise par ECONNECT VTC pour :",
                clean_pdf_value(issuer.get("name")),
                clean_pdf_value(f"Chauffeur : {driver_name}"),
                clean_pdf_value(f"Numéro de Téléphone : {partner_phone_number}"),
                clean_pdf_value(f"Numéro de TVA : {partner_vat_number}"),
            ]
        else:
            issuer_lines = [
                clean_pdf_value(issuer.get("name")),
                clean_pdf_value(issuer.get("address")),
                clean_pdf_value(issuer.get("email")),
                f"Tél : {clean_pdf_value(issuer.get('phone'))}",
            ]

        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, width, height, fill=1, stroke=0)

        header_top = height - 42
        branding_x = 40
        branding_y = header_top - 70
        branding_w = 220
        branding_h = 68
        set_fill(INVOICE_LIGHT)
        c.roundRect(branding_x, branding_y, branding_w, branding_h, 6, fill=1, stroke=0)
        logo_drawn = False
        try:
            img = ImageReader(str(INVOICE_LOGO_PATH))
            img_w, img_h = img.getSize()
            logo_h = 54
            logo_w = logo_h * img_w / img_h
            c.drawImage(
                img,
                branding_x + ((branding_w - logo_w) / 2),
                branding_y + ((branding_h - logo_h) / 2),
                width=logo_w,
                height=logo_h,
                mask='auto',
                preserveAspectRatio=True,
            )
            logo_drawn = True
        except Exception as exc:
            logger.warning("PDF logo could not be drawn (%s); using text fallback.", exc)

        if not logo_drawn:
            set_fill(INVOICE_DARK)
            c.setFont("Helvetica-Bold", 16)
            c.drawCentredString(branding_x + (branding_w / 2), branding_y + 27, "ECONNECT VTC")

        box_x = width - 212
        box_w = 172
        box_top = header_top
        box_h = 86
        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.7)
        c.rect(box_x, box_top - box_h, box_w, box_h, fill=0, stroke=1)
        set_fill(INVOICE_DARK)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(box_x + 14, box_top - 18, f"{document_label} N° {document_number}")
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(box_x + 14, box_top - 36, f"Date : {now_str}")
        c.drawString(box_x + 14, box_top - 50, f"{secondary_date_label} : {due_date}")
        c.drawString(box_x + 14, box_top - 64, f"Référence course : {booking_reference}")

        sections_top = box_top - box_h - 22
        box_width = (width - 80 - 16) / 2
        draw_party_box(40, sections_top, box_width, "ÉMETTEUR", issuer_lines)
        draw_party_box(40 + box_width + 16, sections_top, box_width, "CLIENT", client_lines)

        table_top = sections_top - 132
        table_x = 40
        table_w = width - 80
        description_w = 248
        qty_w = 52
        price_ht_w = 84
        tva_w = 64
        total_ttc_w = table_w - description_w - qty_w - price_ht_w - tva_w
        provisional_description_lines = [
            service_description,
            f"Départ : {clean_pdf_value(booking.get('pickup_address'))}",
            f"Arrivée : {clean_pdf_value(booking.get('dropoff_address'))}",
            f"Date : {clean_pdf_value(booking.get('pickup_date'))} à {clean_pdf_value(booking.get('pickup_time'))}",
        ]
        _disposition_hours = booking.get('disposition_hours')
        if is_disposition_transfer(booking.get('transfer_type')) and _disposition_hours:
            try:
                _hours_val = float(_disposition_hours)
                if _hours_val > 0:
                    provisional_description_lines.append(f"Durée : {_hours_val:g}h")
            except (TypeError, ValueError):
                pass
        wrapped_description_lines = [
            line
            for index, detail_line in enumerate(provisional_description_lines)
            for line in wrap_pdf_text(
                detail_line,
                description_w - 20,
                "Helvetica-Bold" if index == 0 else "Helvetica",
                9.2 if index == 0 else 8.7,
            )
        ]
        row_h = max(72, 28 + (len(wrapped_description_lines) * 11))

        set_fill(INVOICE_HEADER_BG)
        c.rect(table_x, table_top - 24, table_w, 24, fill=1, stroke=0)
        headers = [
            ("Description", table_x + 10),
            ("Qté", table_x + description_w + 10),
            ("Prix HT", table_x + description_w + qty_w + 10),
            ("TVA", table_x + description_w + qty_w + price_ht_w + 10),
            ("Total TTC", table_x + description_w + qty_w + price_ht_w + tva_w + 10),
        ]
        set_fill(WHITE)
        c.setFont("Helvetica-Bold", 8.6)
        for header_text, x_pos in headers:
            c.drawString(x_pos, table_top - 16, header_text)

        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.8)
        c.rect(table_x, table_top - 24 - row_h, table_w, row_h, fill=0, stroke=1)
        column_xs = [
            table_x + description_w,
            table_x + description_w + qty_w,
            table_x + description_w + qty_w + price_ht_w,
            table_x + description_w + qty_w + price_ht_w + tva_w,
        ]
        for x_pos in column_xs:
            c.line(x_pos, table_top - 24, x_pos, table_top - 24 - row_h)

        text_y = table_top - 38
        set_fill(DARK)
        for index, detail_line in enumerate(wrapped_description_lines):
            if index == 0:
                c.setFont("Helvetica-Bold", 9.2)
                set_fill(DARK)
            else:
                c.setFont("Helvetica", 8.7)
                set_fill(INVOICE_MUTED)
            c.drawString(table_x + 10, text_y, detail_line)
            text_y -= 11

        set_fill(DARK)
        c.setFont("Helvetica", 9.2)
        c.drawCentredString(table_x + description_w + (qty_w / 2), table_top - 55, invoice_qty)
        c.drawRightString(table_x + description_w + qty_w + price_ht_w - 10, table_top - 55, f"{line_price_ht:.2f} EUR")
        c.drawCentredString(
            table_x + description_w + qty_w + price_ht_w + (tva_w / 2),
            table_top - 55,
            f"{round_amount(resolved_client_tva_rate * 100):.0f}%",
        )
        c.drawRightString(table_x + table_w - 10, table_top - 55, f"{breakdown['price_ttc']:.2f} EUR")

        payment_top = table_top - 24 - row_h - 20
        payment_h = 92
        payment_w = 250
        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.9)
        c.rect(table_x, payment_top - payment_h, payment_w, payment_h, fill=0, stroke=1)
        set_fill(INVOICE_HEADER_BG)
        c.rect(table_x, payment_top - 22, payment_w, 22, fill=1, stroke=0)
        set_fill(WHITE)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(table_x + 12, payment_top - 15, info_box_title)
        set_fill(DARK)
        c.setFont("Helvetica", 9)
        c.drawString(table_x + 12, payment_top - 38, f"{payment_method_prefix} : {payment_method_label}")
        status_line = f"Statut : {status_value}"
        status_y = payment_top - 52
        set_fill(INVOICE_GOLD)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(table_x + 12, status_y, status_line)
        if should_show_iban:
            # IBAN fully bold (label + value)
            set_fill(DARK)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(table_x + 12, payment_top - 66, f"IBAN : {company_iban}")

        totals_w = 214
        totals_x = table_x + table_w - totals_w
        totals_top = payment_top
        line_gap = 18
        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.9)
        c.rect(totals_x, totals_top - 58, totals_w, 58, fill=0, stroke=1)
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(totals_x + 14, totals_top - 16, "Total HT")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 16, f"{breakdown['price_ht']:.2f} EUR")
        c.drawString(totals_x + 14, totals_top - 16 - line_gap, f"Montant TVA ({round_amount(resolved_client_tva_rate * 100):.0f}%)")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 16 - line_gap, f"{breakdown['tva_client']:.2f} EUR")
        set_fill(INVOICE_GOLD)
        c.rect(totals_x, totals_top - 84, totals_w, 22, fill=1, stroke=0)
        set_fill(DARK)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(totals_x + 14, totals_top - 76, "TOTAL TTC")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 76, f"{breakdown['price_ttc']:.2f} EUR")

        if is_quote_document:
            legal_note_1 = "Ce devis doit être validé avant l'émission du bon de commande."
            legal_note_2 = "Le montant estimatif pourra être ajusté en cas de modification de la course."
        else:
            legal_note_1 = "Article L441-10 du Code de commerce : des pénalités de retard sont applicables en cas de paiement tardif."
            legal_note_2 = "Paiement sous 30 jours. Tout retard entraîne des pénalités égales à 3 fois le taux ECONNECT."
        legal_notes_y = payment_top - payment_h - 18
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 8)
        c.drawString(table_x, legal_notes_y, legal_note_1)
        c.drawString(table_x, legal_notes_y - 11, legal_note_2)

        footer_y = 42
        set_stroke(INVOICE_BORDER)
        c.line(40, footer_y + 22, width - 40, footer_y + 22)
        # Footer line 1: company name in bold + identifiers
        _company_name_str = re.sub(r"\beconnect\b", "ECONNECT", clean_pdf_value(settings.get('company_name')), flags=re.IGNORECASE)
        _siret_str = clean_pdf_value(settings.get('company_siret'))
        _vtc_str = clean_pdf_value(settings.get('company_vtc_number'))
        _rest_str = f" - SIRET : {_siret_str} - N° TVA : {company_vat_number}"
        _cn_width = c.stringWidth(_company_name_str, "Helvetica-Bold", 8)
        _rest_width = c.stringWidth(_rest_str, "Helvetica", 8)
        _line_start_x = (width - _cn_width - _rest_width) / 2
        set_fill(DARK)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(_line_start_x, footer_y + 8, _company_name_str)
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 8)
        c.drawString(_line_start_x + _cn_width, footer_y + 8, _rest_str)
        c.drawCentredString(
            width / 2,
            footer_y - 4,
            f"{clean_pdf_value(settings.get('company_address'))} - Tél : {clean_pdf_value(settings.get('company_phone'))} - {clean_pdf_value(settings.get('company_email'))}",
        )
        c.drawCentredString(width / 2, footer_y - 16, f"N° VTC : {_vtc_str}")

        c.showPage()
        c.save()
        pdf_bytes = buffer.getvalue()
        buffer.close()
        return pdf_bytes

    if is_commission_document:
        INVOICE_GOLD = (0.83, 0.69, 0.22)
        INVOICE_DARK = (0.10, 0.10, 0.10)
        INVOICE_BORDER = (0.82, 0.82, 0.82)
        INVOICE_MUTED = (0.38, 0.38, 0.38)
        INVOICE_LIGHT = (0.96, 0.96, 0.96)
        INVOICE_HEADER_BG = (0.28, 0.28, 0.28)

        def draw_wrapped_text(x_pos: float, y_pos: float, text: str, max_width: float, line_height: float = 10.5) -> float:
            safe_text = text or "N/A"
            lines = simpleSplit(safe_text, "Helvetica", 9.2, max_width) or [safe_text]
            for index, line in enumerate(lines):
                c.drawString(x_pos, y_pos - (index * line_height), line)
            return len(lines) * line_height

        def draw_party_box(x_pos: float, top_y: float, width_box: float, title_text: str, lines: list[str], height_box: float = 124) -> None:
            bottom_y = top_y - height_box
            set_stroke(INVOICE_BORDER)
            c.setLineWidth(0.9)
            c.rect(x_pos, bottom_y, width_box, height_box, fill=0, stroke=1)
            set_fill(INVOICE_HEADER_BG)
            c.rect(x_pos, top_y - 22, width_box, 22, fill=1, stroke=0)
            set_fill(WHITE)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(x_pos + 12, top_y - 15, title_text)
            cursor_y = top_y - 38
            set_fill(INVOICE_DARK)
            for index, line in enumerate(lines):
                c.setFont("Helvetica-Bold" if index == 0 else "Helvetica", 9.2)
                consumed = draw_wrapped_text(x_pos + 12, cursor_y, line, width_box - 24)
                cursor_y -= consumed + 3

        def format_euro(amount: Any) -> str:
            try:
                return f"{round_amount(float(amount or 0)):.2f} €"
            except (TypeError, ValueError):
                return "0.00 €"

        def build_company_lines(*values: str) -> list[str]:
            return [value for value in values if clean_pdf_value(value) != "N/A"]

        now_str = datetime.now(timezone.utc).strftime("%d/%m/%Y")
        due_date = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%d/%m/%Y")
        company_vat_number = clean_pdf_value(settings.get("company_vat_number") or settings.get("company_tva_number"))
        operator_name = clean_pdf_value(settings.get("company_name"))
        operator_address = clean_pdf_value(settings.get("company_address"))
        operator_email = clean_pdf_value(settings.get("company_email"))
        operator_phone = clean_pdf_value(settings.get("company_phone"))
        operator_siret = clean_pdf_value(settings.get("company_siret"))
        operator_vtc = clean_pdf_value(settings.get("company_vtc_number"))
        partner_name = clean_pdf_value(booking.get("document_driver_company") or issuer.get("name") or settings.get("company_name"))
        partner_address = clean_pdf_value(booking.get("document_driver_address") or (None if is_admin_fulfillment else issuer.get("address")) or settings.get("company_address"))
        partner_email = clean_pdf_value((None if is_admin_fulfillment else issuer.get("email")) or settings.get("company_email"))
        partner_phone = clean_pdf_value(booking.get("document_driver_phone") or (None if is_admin_fulfillment else issuer.get("phone")) or settings.get("company_phone"))
        partner_siret = clean_pdf_value(booking.get("document_driver_siret") or (None if is_admin_fulfillment else issuer.get("siret")) or settings.get("company_siret"))
        partner_vat_number = clean_pdf_value(
            booking.get("document_driver_company_vat_number")
            or booking.get("document_driver_company_tva_number")
            or (None if is_admin_fulfillment else issuer.get("vat_number"))
            or settings.get("company_vat_number")
            or settings.get("company_tva_number")
        )
        commission_description = (
            "commission mise à disposition"
            if is_disposition_transfer(booking.get("transfer_type"))
            else "Commission sur course"
        )
        operator_lines = build_company_lines(
            operator_name,
            operator_address,
            operator_email,
            f"Tél : {operator_phone}",
            f"SIRET : {operator_siret}",
            f"N° TVA : {company_vat_number}",
        )
        partner_lines = build_company_lines(
            partner_name,
            partner_address,
            partner_email,
            f"Tél : {partner_phone}",
            f"SIRET : {partner_siret}",
            f"N° TVA : {partner_vat_number}",
            f"Chauffeur : {clean_pdf_value(driver_display_name)}",
        )

        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, width, height, fill=1, stroke=0)

        header_top = height - 42
        branding_x = 40
        branding_y = header_top - 70
        branding_w = 220
        branding_h = 68
        set_fill(INVOICE_LIGHT)
        c.roundRect(branding_x, branding_y, branding_w, branding_h, 6, fill=1, stroke=0)
        logo_drawn = False
        try:
            img = ImageReader(str(INVOICE_LOGO_PATH))
            img_w, img_h = img.getSize()
            logo_h = 54
            logo_w = logo_h * img_w / img_h
            c.drawImage(
                img,
                branding_x + ((branding_w - logo_w) / 2),
                branding_y + ((branding_h - logo_h) / 2),
                width=logo_w,
                height=logo_h,
                mask='auto',
                preserveAspectRatio=True,
            )
            logo_drawn = True
        except Exception as exc:
            logger.warning("PDF logo could not be drawn (%s); using text fallback.", exc)

        if not logo_drawn:
            set_fill(INVOICE_DARK)
            c.setFont("Helvetica-Bold", 16)
            c.drawCentredString(branding_x + (branding_w / 2), branding_y + 27, "ECONNECT VTC")

        box_x = width - 212
        box_w = 172
        box_top = header_top
        box_h = 98
        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.7)
        c.rect(box_x, box_top - box_h, box_w, box_h, fill=0, stroke=1)
        set_fill(INVOICE_DARK)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(box_x + 14, box_top - 18, f"FACTURE N° {document_number}")
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(box_x + 14, box_top - 36, f"Type : Commission")
        c.drawString(box_x + 14, box_top - 50, f"Date : {now_str}")
        c.drawString(box_x + 14, box_top - 64, f"Échéance : {due_date}")
        c.drawString(box_x + 14, box_top - 78, f"Référence course : {booking_reference}")

        sections_top = box_top - box_h - 22
        box_width = (width - 80 - 16) / 2
        draw_party_box(40, sections_top, box_width, "SOCIETE EMETTRICE", operator_lines)
        draw_party_box(40 + box_width + 16, sections_top, box_width, "SOCIETE PARTENAIRE", partner_lines)

        table_top = sections_top - 146
        table_x = 40
        table_w = width - 80
        description_w = 250
        qty_w = 42
        price_ht_w = 88
        tva_w = 60
        total_ttc_w = table_w - description_w - qty_w - price_ht_w - tva_w
        provisional_description_lines = [
            commission_description,
            f"Client : {clean_pdf_value(booking.get('client_name'))}",
            f"Départ : {clean_pdf_value(booking.get('pickup_address'))}",
            f"Arrivée : {clean_pdf_value(booking.get('dropoff_address'))}",
            f"Date : {clean_pdf_value(booking.get('pickup_date'))} à {clean_pdf_value(booking.get('pickup_time'))}",
        ]
        wrapped_description_lines = [
            line
            for index, detail_line in enumerate(provisional_description_lines)
            for line in wrap_pdf_text(
                detail_line,
                description_w - 20,
                "Helvetica-Bold" if index == 0 else "Helvetica",
                9.2 if index == 0 else 8.7,
            )
        ]
        row_h = max(82, 30 + (len(wrapped_description_lines) * 11))

        set_fill(INVOICE_HEADER_BG)
        c.rect(table_x, table_top - 24, table_w, 24, fill=1, stroke=0)
        set_fill(WHITE)
        c.setFont("Helvetica-Bold", 8.6)
        c.drawString(table_x + 10, table_top - 16, "Description")
        c.drawCentredString(table_x + description_w + (qty_w / 2), table_top - 16, "Qté")
        c.drawCentredString(table_x + description_w + qty_w + (price_ht_w / 2), table_top - 16, "Montant HT")
        c.drawCentredString(table_x + description_w + qty_w + price_ht_w + (tva_w / 2), table_top - 16, "TVA")
        c.drawCentredString(table_x + description_w + qty_w + price_ht_w + tva_w + (total_ttc_w / 2), table_top - 16, "Total TTC")

        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.8)
        c.rect(table_x, table_top - 24 - row_h, table_w, row_h, fill=0, stroke=1)
        column_xs = [
            table_x + description_w,
            table_x + description_w + qty_w,
            table_x + description_w + qty_w + price_ht_w,
            table_x + description_w + qty_w + price_ht_w + tva_w,
        ]
        for x_pos in column_xs:
            c.line(x_pos, table_top - 24, x_pos, table_top - 24 - row_h)

        text_y = table_top - 38
        for index, detail_line in enumerate(wrapped_description_lines):
            c.setFont("Helvetica-Bold" if index == 0 else "Helvetica", 9.2 if index == 0 else 8.7)
            set_fill(INVOICE_DARK if index == 0 else INVOICE_MUTED)
            c.drawString(table_x + 10, text_y, detail_line)
            text_y -= 11

        set_fill(INVOICE_DARK)
        c.setFont("Helvetica", 9.2)
        c.drawCentredString(table_x + description_w + (qty_w / 2), table_top - 58, "1")
        c.drawCentredString(
            table_x + description_w + qty_w + (price_ht_w / 2),
            table_top - 58,
            format_euro(breakdown["commission_ht"]),
        )
        c.drawCentredString(
            table_x + description_w + qty_w + price_ht_w + (tva_w / 2),
            table_top - 58,
            f"{round_amount(settings['tva_commission_rate'] * 100):.0f}%",
        )
        c.drawCentredString(
            table_x + description_w + qty_w + price_ht_w + tva_w + (total_ttc_w / 2),
            table_top - 58,
            format_euro(breakdown["commission_ttc"]),
        )

        totals_w = 214
        totals_x = table_x + table_w - totals_w
        totals_top = table_top - 24 - row_h - 18
        line_gap = 18
        set_stroke(INVOICE_BORDER)
        c.setLineWidth(0.9)
        c.rect(totals_x, totals_top - 58, totals_w, 58, fill=0, stroke=1)
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(totals_x + 14, totals_top - 16, "Commission HT")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 16, format_euro(breakdown["commission_ht"]))
        c.drawString(totals_x + 14, totals_top - 16 - line_gap, f"Montant TVA ({round_amount(settings['tva_commission_rate'] * 100):.0f}%)")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 16 - line_gap, format_euro(breakdown["tva_commission"]))
        set_fill(INVOICE_GOLD)
        c.rect(totals_x, totals_top - 84, totals_w, 22, fill=1, stroke=0)
        set_fill(INVOICE_DARK)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(totals_x + 14, totals_top - 76, "COMMISSION TTC")
        c.drawRightString(totals_x + totals_w - 14, totals_top - 76, format_euro(breakdown["commission_ttc"]))

        footer_y = 42
        set_stroke(INVOICE_BORDER)
        c.line(40, footer_y + 22, width - 40, footer_y + 22)
        footer_company_name = re.sub(r"\beconnect\b", "ECONNECT", operator_name, flags=re.IGNORECASE)
        footer_rest = f" - SIRET : {operator_siret} - N° TVA : {company_vat_number}"
        company_width = c.stringWidth(footer_company_name, "Helvetica-Bold", 8)
        rest_width = c.stringWidth(footer_rest, "Helvetica", 8)
        line_start_x = (width - company_width - rest_width) / 2
        set_fill(INVOICE_DARK)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(line_start_x, footer_y + 8, footer_company_name)
        set_fill(INVOICE_MUTED)
        c.setFont("Helvetica", 8)
        c.drawString(line_start_x + company_width, footer_y + 8, footer_rest)
        c.drawCentredString(
            width / 2,
            footer_y - 4,
            f"{operator_address} - Tél : {operator_phone} - {operator_email} - N° VTC : {operator_vtc}",
        )

        c.showPage()
        c.save()
        pdf_bytes = buffer.getvalue()
        buffer.close()
        return pdf_bytes

    if document_type == "activity":
        ACT_GOLD = (0.83, 0.69, 0.22)
        ACT_DARK = (0.10, 0.10, 0.10)
        ACT_BORDER = (0.82, 0.82, 0.82)
        ACT_MUTED = (0.38, 0.38, 0.38)
        ACT_LIGHT = (0.96, 0.96, 0.96)
        ACT_HEADER_BG = (0.28, 0.28, 0.28)

        def _act_draw_wrapped(x_pos: float, y_pos: float, text: str, max_width: float, line_height: float = 10.5) -> float:
            safe_text = text or "N/A"
            lines = simpleSplit(safe_text, "Helvetica", 9.2, max_width) or [safe_text]
            for idx, line in enumerate(lines):
                c.drawString(x_pos, y_pos - (idx * line_height), line)
            return len(lines) * line_height

        def _act_draw_party_box(x_pos: float, top_y: float, width_box: float, title_text: str, lines: list, height_box: float = 124) -> None:
            bottom_y = top_y - height_box
            c.setStrokeColorRGB(*ACT_BORDER)
            c.setLineWidth(0.9)
            c.rect(x_pos, bottom_y, width_box, height_box, fill=0, stroke=1)
            c.setFillColorRGB(*ACT_HEADER_BG)
            c.rect(x_pos, top_y - 22, width_box, 22, fill=1, stroke=0)
            c.setFillColorRGB(1, 1, 1)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(x_pos + 12, top_y - 15, title_text)
            cursor_y = top_y - 38
            c.setFillColorRGB(*ACT_DARK)
            for i, line in enumerate(lines):
                c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 9.2)
                consumed = _act_draw_wrapped(x_pos + 12, cursor_y, line, width_box - 24)
                cursor_y -= consumed + 3

        def _act_fmt(amount: Any) -> str:
            try:
                return f"{round_amount(float(amount or 0)):.2f} \u20ac"
            except (TypeError, ValueError):
                return "0.00 \u20ac"

        now_str_act = datetime.now(timezone.utc).strftime("%d/%m/%Y")
        act_company_vat = clean_pdf_value(settings.get("company_vat_number") or settings.get("company_tva_number"))
        act_op_name = clean_pdf_value(settings.get("company_name"))
        act_op_address = clean_pdf_value(settings.get("company_address"))
        act_op_email = clean_pdf_value(settings.get("company_email"))
        act_op_phone = clean_pdf_value(settings.get("company_phone"))
        act_op_siret = clean_pdf_value(settings.get("company_siret"))
        act_op_vtc = clean_pdf_value(settings.get("company_vtc_number"))
        act_partner_name = clean_pdf_value(booking.get("document_driver_company") or issuer.get("name") or settings.get("company_name"))
        act_partner_address = clean_pdf_value(booking.get("document_driver_address") or (None if is_admin_fulfillment else issuer.get("address")) or settings.get("company_address"))
        act_partner_email = clean_pdf_value((None if is_admin_fulfillment else issuer.get("email")) or settings.get("company_email"))
        act_partner_phone = clean_pdf_value(booking.get("document_driver_phone") or (None if is_admin_fulfillment else issuer.get("phone")) or settings.get("company_phone"))
        act_partner_siret = clean_pdf_value(booking.get("document_driver_siret") or (None if is_admin_fulfillment else issuer.get("siret")) or settings.get("company_siret"))
        act_partner_vat = clean_pdf_value(
            booking.get("document_driver_company_vat_number")
            or booking.get("document_driver_company_tva_number")
            or (None if is_admin_fulfillment else issuer.get("vat_number"))
            or settings.get("company_vat_number")
            or settings.get("company_tva_number")
        )
        act_service_label = (
            "Mise à disposition VTC"
            if is_disposition_transfer(booking.get("transfer_type"))
            else "Course(s) réalisée(s) :"
        )

        def _act_build_lines(*values: str) -> list:
            return [v for v in values if clean_pdf_value(v) != "N/A"]

        act_operator_lines = _act_build_lines(
            act_op_name,
            act_op_address,
            act_op_email,
            f"Tél : {act_op_phone}",
            f"SIRET : {act_op_siret}",
            f"N° TVA : {act_company_vat}",
        )
        act_partner_lines = _act_build_lines(
            act_partner_name,
            act_partner_address,
            act_partner_email,
            f"Tél : {act_partner_phone}",
            f"SIRET : {act_partner_siret}",
            f"N° TVA : {act_partner_vat}",
            f"Chauffeur : {clean_pdf_value(driver_display_name)}",
        )

        # White background
        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, width, height, fill=1, stroke=0)

        # Logo block (top-left, rounded light-grey bg)
        act_header_top = height - 42
        act_brand_x = 40
        act_brand_y = act_header_top - 70
        act_brand_w = 220
        act_brand_h = 68
        c.setFillColorRGB(*ACT_LIGHT)
        c.roundRect(act_brand_x, act_brand_y, act_brand_w, act_brand_h, 6, fill=1, stroke=0)
        act_logo_drawn = False
        try:
            act_img = ImageReader(str(INVOICE_LOGO_PATH))
            act_img_w, act_img_h = act_img.getSize()
            act_logo_h = 54
            act_logo_w = act_logo_h * act_img_w / act_img_h
            c.drawImage(
                act_img,
                act_brand_x + ((act_brand_w - act_logo_w) / 2),
                act_brand_y + ((act_brand_h - act_logo_h) / 2),
                width=act_logo_w,
                height=act_logo_h,
                mask="auto",
                preserveAspectRatio=True,
            )
            act_logo_drawn = True
        except Exception as exc:
            logger.warning("Activity PDF logo could not be drawn (%s); using text fallback.", exc)

        if not act_logo_drawn:
            c.setFillColorRGB(*ACT_DARK)
            c.setFont("Helvetica-Bold", 16)
            c.drawCentredString(act_brand_x + (act_brand_w / 2), act_brand_y + 27, "ECONNECT VTC")

        # Document info box (top-right)
        act_box_x = width - 212
        act_box_w = 172
        act_box_top = act_header_top
        act_box_h = 112
        c.setStrokeColorRGB(*ACT_BORDER)
        c.setLineWidth(0.7)
        c.rect(act_box_x, act_box_top - act_box_h, act_box_w, act_box_h, fill=0, stroke=1)
        c.setFillColorRGB(*ACT_DARK)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(act_box_x + 14, act_box_top - 18, f"RELEVÉ D'ACTIVITÉ N° {document_number}")
        c.setFillColorRGB(*ACT_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(act_box_x + 14, act_box_top - 44, "Type : Activité")
        c.drawString(act_box_x + 14, act_box_top - 58, f"Date : {now_str_act}")
        c.drawString(act_box_x + 14, act_box_top - 72, f"Référence course : {booking_reference}")

        # Party boxes: SOCIETE EMETTRICE / SOCIETE PARTENAIRE
        act_sections_top = act_box_top - act_box_h - 22
        act_box_width = (width - 80 - 16) / 2
        _act_draw_party_box(40, act_sections_top, act_box_width, "SOCIETE EMETTRICE", act_operator_lines)
        _act_draw_party_box(40 + act_box_width + 16, act_sections_top, act_box_width, "SOCIETE PARTENAIRE", act_partner_lines)

        # Table
        act_table_top = act_sections_top - 146
        act_table_x = 40
        act_table_w = width - 80
        act_desc_w = 210
        act_course_w = 95
        act_comm_w = 105
        act_verse_w = act_table_w - act_desc_w - act_course_w - act_comm_w
        act_desc_lines = [
            act_service_label,
            f"Client : {clean_pdf_value(booking.get('client_name'))}",
            f"Départ : {clean_pdf_value(booking.get('pickup_address'))}",
            f"Arrivée : {clean_pdf_value(booking.get('dropoff_address'))}",
            f"Date : {clean_pdf_value(booking.get('pickup_date'))} à {clean_pdf_value(booking.get('pickup_time'))}",
        ]
        wrapped_act_desc_lines = [
            line
            for index, detail_line in enumerate(act_desc_lines)
            for line in wrap_pdf_text(
                detail_line,
                act_desc_w - 20,
                "Helvetica-Bold" if index == 0 else "Helvetica",
                9.2 if index == 0 else 8.7,
            )
        ]
        act_row_h = max(82, 30 + (len(wrapped_act_desc_lines) * 11))

        # Table header (dark bg, white text)
        c.setFillColorRGB(*ACT_HEADER_BG)
        c.rect(act_table_x, act_table_top - 24, act_table_w, 24, fill=1, stroke=0)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 8.6)
        c.drawString(act_table_x + 10, act_table_top - 16, "Description")
        c.drawCentredString(act_table_x + act_desc_w + (act_course_w / 2), act_table_top - 16, "Course TTC")
        c.drawCentredString(act_table_x + act_desc_w + act_course_w + (act_comm_w / 2), act_table_top - 16, "Commission TTC")
        c.drawCentredString(act_table_x + act_desc_w + act_course_w + act_comm_w + (act_verse_w / 2), act_table_top - 16, "Versé HT")

        # Table row border + vertical dividers
        c.setStrokeColorRGB(*ACT_BORDER)
        c.setLineWidth(0.8)
        c.rect(act_table_x, act_table_top - 24 - act_row_h, act_table_w, act_row_h, fill=0, stroke=1)
        for act_col_x in [
            act_table_x + act_desc_w,
            act_table_x + act_desc_w + act_course_w,
            act_table_x + act_desc_w + act_course_w + act_comm_w,
        ]:
            c.line(act_col_x, act_table_top - 24, act_col_x, act_table_top - 24 - act_row_h)

        # Table row: description + amounts
        act_text_y = act_table_top - 38
        for index, act_dline in enumerate(wrapped_act_desc_lines):
            c.setFillColorRGB(*(ACT_DARK if index == 0 else ACT_MUTED))
            c.setFont("Helvetica-Bold" if index == 0 else "Helvetica", 9.2 if index == 0 else 8.7)
            c.drawString(act_table_x + 10, act_text_y, act_dline)
            act_text_y -= 11

        act_amt_y = act_table_top - 58
        c.setFillColorRGB(*ACT_DARK)
        c.setFont("Helvetica", 9.2)
        c.drawCentredString(act_table_x + act_desc_w + (act_course_w / 2), act_amt_y, _act_fmt(breakdown["price_ttc"]))
        c.drawCentredString(act_table_x + act_desc_w + act_course_w + (act_comm_w / 2), act_amt_y, _act_fmt(breakdown["commission_ttc"]))
        c.drawCentredString(act_table_x + act_desc_w + act_course_w + act_comm_w + (act_verse_w / 2), act_amt_y, _act_fmt(breakdown["driver_earning"]))

        # Totals block (white bordered + gold bottom row)
        act_totals_w = 214
        act_totals_x = act_table_x + act_table_w - act_totals_w
        act_totals_top = act_table_top - 24 - act_row_h - 18
        act_line_gap = 18
        c.setStrokeColorRGB(*ACT_BORDER)
        c.setLineWidth(0.9)
        c.rect(act_totals_x, act_totals_top - 58, act_totals_w, 58, fill=0, stroke=1)
        c.setFillColorRGB(*ACT_MUTED)
        c.setFont("Helvetica", 9)
        c.drawString(act_totals_x + 14, act_totals_top - 16, "Montant course TTC")
        c.drawRightString(act_totals_x + act_totals_w - 14, act_totals_top - 16, _act_fmt(breakdown["price_ttc"]))
        _act_comm_label = f"Commission prélevée TTC ({round_amount(settings['commission_rate'] * 100):.0f}%)"
        c.drawString(act_totals_x + 14, act_totals_top - 16 - act_line_gap, _act_comm_label)
        c.drawRightString(act_totals_x + act_totals_w - 14, act_totals_top - 16 - act_line_gap, f"- {_act_fmt(breakdown['commission_ttc'])}")
        # Gold row: TOTAL ACTIVITÉ HT
        c.setFillColorRGB(*ACT_GOLD)
        c.rect(act_totals_x, act_totals_top - 84, act_totals_w, 22, fill=1, stroke=0)
        c.setFillColorRGB(*ACT_DARK)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(act_totals_x + 14, act_totals_top - 76, "TOTAL ACTIVITÉ HT")
        c.drawRightString(act_totals_x + act_totals_w - 14, act_totals_top - 76, _act_fmt(breakdown["driver_earning"]))

        # Footer (commission-style: horizontal rule + centred company info)
        act_footer_y = 42
        c.setStrokeColorRGB(*ACT_BORDER)
        c.line(40, act_footer_y + 22, width - 40, act_footer_y + 22)
        act_footer_name = re.sub(r"\beconnect\b", "ECONNECT", act_op_name, flags=re.IGNORECASE)
        act_footer_rest = f" - SIRET : {act_op_siret} - N° TVA : {act_company_vat}"
        act_name_w = c.stringWidth(act_footer_name, "Helvetica-Bold", 8)
        act_rest_w = c.stringWidth(act_footer_rest, "Helvetica", 8)
        act_footer_start_x = (width - act_name_w - act_rest_w) / 2
        c.setFillColorRGB(*ACT_DARK)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(act_footer_start_x, act_footer_y + 8, act_footer_name)
        c.setFillColorRGB(*ACT_MUTED)
        c.setFont("Helvetica", 8)
        c.drawString(act_footer_start_x + act_name_w, act_footer_y + 8, act_footer_rest)
        c.drawCentredString(
            width / 2,
            act_footer_y - 4,
            f"{act_op_address} - Tél : {act_op_phone} - {act_op_email} - N° VTC : {act_op_vtc}",
        )

        c.showPage()
        c.save()
        pdf_bytes = buffer.getvalue()
        buffer.close()
        return pdf_bytes

    if is_order_document:
        ORDER_GOLD = (0.79, 0.64, 0.20)
        ORDER_DARK = (0.18, 0.18, 0.18)
        ORDER_TEXT = (0.20, 0.20, 0.20)
        ORDER_MUTED = (0.34, 0.34, 0.34)
        ORDER_CARD = (0.97, 0.965, 0.945)
        ORDER_BORDER = (0.68, 0.63, 0.50)
        ORDER_CARD_SHADOW = (0.86, 0.83, 0.76)

        def set_order_fill(rgb):
            c.setFillColorRGB(*rgb)

        def set_order_stroke(rgb):
            c.setStrokeColorRGB(*rgb)

        def draw_wrapped_value(x: float, y_pos: float, text: str, max_width: float, line_height: float = 11.5) -> float:
            safe_text = text or "N/A"
            wrapped_lines = simpleSplit(safe_text, "Helvetica", 9, max_width) or [safe_text]
            for idx, line in enumerate(wrapped_lines):
                c.drawString(x, y_pos - (idx * line_height), line)
            return len(wrapped_lines) * line_height

        def measure_card_height(
            rows: list[tuple[str, Any]],
            width: float,
            label_width: float = 118,
            min_height: float = 120
        ) -> float:
            """Return the required card height after accounting for wrapped row values.

            Args:
                rows: Ordered list of ``(label, value)`` tuples rendered inside the card.
                width: Outer card width in PDF points.
                label_width: Reserved width for the left-hand label column.
                min_height: Minimum card height to preserve visual balance.
            Returns:
                The card height in PDF points.
            """
            value_width = width - 28 - label_width
            total_height = 34
            for _, value in rows:
                wrapped_lines = simpleSplit(clean_pdf_value(value), "Helvetica", 9, value_width) or ["N/A"]
                total_height += (len(wrapped_lines) * 11.5) + 7
            return max(total_height, min_height)

        def draw_info_card(
            x: float,
            top_y: float,
            width: float,
            title: str,
            rows: list[tuple[str, Any]],
            card_height: Optional[float] = None,
            label_width: float = 118,
        ) -> float:
            """Render a rounded information card and return its bottom Y coordinate.

            Args:
                x: Left coordinate of the card.
                top_y: Top coordinate of the card in PDF points.
                width: Outer card width in PDF points.
                title: Section title displayed in the card header.
                rows: Ordered list of ``(label, value)`` tuples rendered inside the card.
                card_height: Optional fixed card height. When omitted, height is computed.
            Returns:
                The bottom Y coordinate of the rendered card.
            """
            value_x = x + 18 + label_width
            value_width = width - 28 - label_width
            resolved_height = card_height or measure_card_height(rows, width, label_width=label_width)
            bottom_y = top_y - resolved_height

            set_order_fill(ORDER_CARD_SHADOW)
            c.roundRect(x + 1.8, bottom_y - 1.8, width, resolved_height, 14, fill=1, stroke=0)
            set_order_fill(ORDER_CARD)
            set_order_stroke(ORDER_BORDER)
            c.setLineWidth(1.5)
            c.roundRect(x, bottom_y, width, resolved_height, 14, fill=1, stroke=1)

            set_order_fill(ORDER_GOLD)
            c.setFont("Helvetica-Bold", 10)
            c.drawString(x + 18, top_y - 18, title)

            cursor_y = top_y - 36
            for label, value in rows:
                set_order_fill(ORDER_MUTED)
                c.setFont("Helvetica-Bold", 8.8)
                c.drawString(x + 18, cursor_y, f"{label} :")
                set_order_fill(ORDER_TEXT)
                c.setFont("Helvetica", 9.4)
                display_value = clean_pdf_value(value)
                consumed_height = draw_wrapped_value(value_x, cursor_y, display_value, value_width)
                cursor_y -= consumed_height + 8

            return bottom_y

        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, width, height, fill=1, stroke=0)

        header_height = 104
        header_y = height - 36 - header_height
        set_order_fill(ORDER_DARK)
        c.roundRect(28, header_y, width - 56, header_height, 18, fill=1, stroke=0)

        logo_drawn = False
        logo_h = 50
        logo_x = 44
        logo_y = header_y + (header_height - logo_h) / 2
        try:
            img = ImageReader(str(LOGO_PATH))
            img_w, img_h = img.getSize()
            logo_w = logo_h * img_w / img_h
            c.drawImage(
                img,
                logo_x,
                logo_y,
                width=logo_w,
                height=logo_h,
                mask='auto',
                preserveAspectRatio=True
            )
            logo_drawn = True
        except Exception as exc:
            logger.warning("PDF logo could not be drawn (%s); using text fallback.", exc)

        if not logo_drawn:
            set_order_fill(ORDER_GOLD)
            c.setFont("Helvetica-Bold", 20)
            c.drawString(logo_x, header_y + 62, "ECONNECT VTC")
            c.setFont("Helvetica", 8.5)
            c.drawString(logo_x, header_y + 48, "Service de transport privé premium")

        set_order_fill(ORDER_GOLD)
        c.setFont("Helvetica-Bold", 18)
        c.drawString(320, header_y + 65, title)
        c.setFont("Helvetica", 9.5)
        c.drawString(320, header_y + 47, f"Référence : {booking_reference}")
        c.drawString(320, header_y + 31, f"Réservation créée : {reservation_datetime}")

        current_y = header_y - 18
        left_x = 36
        gap_x = 16
        card_width = (width - 72 - gap_x) / 2

        driver_rows = [
            ("Nom du chauffeur", driver_display_name),
            ("Dénomination sociale", driver_company_name),
            ("Adresse complète", booking.get("document_driver_address") or issuer.get("address")),
            ("Téléphone", driver_phone),
            ("SIREN / SIRET", booking.get("document_driver_siret") or issuer.get("siret")),
            ("REVTC", driver_vtc_number),
        ]
        client_rows = [
            ("Nom du client", booking.get("client_name")),
            ("Téléphone", booking.get("client_phone")),
        ]
        top_cards_height = max(
            measure_card_height(driver_rows, card_width, min_height=166),
            measure_card_height(client_rows, card_width, min_height=166),
        )
        left_bottom = draw_info_card(left_x, current_y, card_width, "IDENTITÉ CHAUFFEUR / SOCIÉTÉ", driver_rows, card_height=top_cards_height)
        right_bottom = draw_info_card(left_x + card_width + gap_x, current_y, card_width, "INFORMATIONS CLIENT", client_rows, card_height=top_cards_height)

        current_y = min(left_bottom, right_bottom) - 16
        trip_rows = [
            ("Date et heure de réservation", reservation_datetime),
            ("Date et heure de prise en charge", pickup_datetime),
            ("Lieu de prise en charge", booking.get("pickup_address")),
            ("Destination", booking.get("dropoff_address")),
        ]
        trip_bottom = draw_info_card(
            36,
            current_y,
            width - 72,
            "DÉTAILS DE LA COURSE",
            trip_rows,
            card_height=measure_card_height(trip_rows, width - 72, label_width=164, min_height=155),
            label_width=164,
        )

        current_y = trip_bottom - 16
        complementary_rows = [
            ("Nombre de passagers", passenger_count),
            ("Prix total TTC", f"{breakdown['price_ttc']:.2f} EUR"),
            ("Mode de paiement", payment_method_label),
            ("Bagages / options", bagages_options),
        ]
        complementary_bottom = draw_info_card(
            36,
            current_y,
            width - 72,
            "INFORMATIONS COMPLÉMENTAIRES",
            complementary_rows,
            card_height=measure_card_height(complementary_rows, width - 72, label_width=152, min_height=122),
            label_width=152,
        )

        total_box_top = complementary_bottom - 18
        total_box_height = 44
        set_order_fill(ORDER_DARK)
        set_order_stroke(ORDER_DARK)
        c.roundRect(36, total_box_top - total_box_height, width - 72, total_box_height, 14, fill=1, stroke=0)
        set_order_fill((1, 1, 1))
        c.setFont("Helvetica-Bold", 11)
        c.drawString(54, total_box_top - 18, "TOTAL TTC")
        set_order_fill(ORDER_GOLD)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(width - 176, total_box_top - 20, f"{breakdown['price_ttc']:.2f} EUR")

        footer_y = 28
        set_order_stroke(ORDER_BORDER)
        c.setLineWidth(0.8)
        c.line(36, footer_y + 18, width - 36, footer_y + 18)
        set_order_fill(ORDER_MUTED)
        c.setFont("Helvetica", 7.6)
        c.drawString(
            36,
            footer_y,
            "Réservation préalable conforme à l’article R3120-2 du Code des transports et à l’Arrêté du 6 août 2025."
        )

        c.showPage()
        c.save()
        pdf_bytes = buffer.getvalue()
        buffer.close()
        return pdf_bytes

    # ================================================================
    # HEADER BAND  (top 90 pt — white background with logo + title)
    # ================================================================
    header_top = height - 20
    header_bot = height - 105

    if is_order_document:
        set_fill((0.04, 0.04, 0.04))
        c.rect(0, 0, width, height, fill=1, stroke=0)

    # Header background
    set_fill(LIGHT_BG if is_order_document else WHITE)
    c.rect(0, header_bot, width, header_top - header_bot, fill=1, stroke=0)

    # --- Logo (left side, height ~55 pt) ---
    logo_drawn = False
    logo_h = 55
    logo_x = 36
    logo_y = header_bot + (header_top - header_bot - logo_h) / 2
    try:
        img = ImageReader(str(LOGO_PATH))
        img_w, img_h = img.getSize()
        logo_w = logo_h * img_w / img_h
        c.drawImage(
            img,
            logo_x,
            logo_y,
            width=logo_w,
            height=logo_h,
            mask='auto',
            preserveAspectRatio=True
        )
        logo_drawn = True
    except Exception as exc:
        logger.warning("PDF logo could not be drawn (%s); using text fallback.", exc)

    if not logo_drawn:
        set_fill(GOLD)
        c.setFont("Helvetica-Bold", 20)
        c.drawString(logo_x, logo_y + 28, "ECONNECT VTC")
        set_fill(MID_GREY)
        c.setFont("Helvetica", 9)
        c.drawString(logo_x, logo_y + 14, "Service de Transport Privé Premium")

    # --- Document title (right side) ---
    set_fill(GOLD)
    c.setFont("Helvetica-Bold", 16)
    c.drawRightString(width - 36, header_bot + 54, title)
    set_fill(MID_GREY)
    c.setFont("Helvetica", 10)
    c.drawRightString(width - 36, header_bot + 36, f"N° {document_number}")
    c.drawRightString(width - 36, header_bot + 18, f"Référence course : {booking_reference}")

    # Gold separator line under header
    set_stroke(GOLD)
    c.setLineWidth(2)
    c.line(36, header_bot, width - 36, header_bot)

    y = header_bot - 18

    # ================================================================
    # META BAR  (date / échéance / siret)
    # ================================================================
    now_str = datetime.now(timezone.utc).strftime("%d/%m/%Y")
    due_date = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%d/%m/%Y")

    # Subtle panel
    set_fill(LIGHT_BG)
    c.rect(36, y - 6, width - 72, 18, fill=1, stroke=0)
    set_fill(MID_GREY)
    c.setFont("Helvetica", 8)
    c.drawString(42, y + 3, f"Date : {now_str}   |   Échéance : {due_date}   |   SIRET : {issuer['siret']}")
    y -= 22

    # ================================================================
    # PARTIES  (émetteur / destinataire) — two-column panel
    # ================================================================
    col_w = (width - 72 - 8) / 2   # each column width
    col1_x = 36
    col2_x = 36 + col_w + 8

    # Panel background for both columns
    panel_h = 68
    set_fill(LIGHT_BG)
    c.rect(col1_x, y - panel_h + 12, col_w, panel_h, fill=1, stroke=0)
    c.rect(col2_x, y - panel_h + 12, col_w, panel_h, fill=1, stroke=0)

    # Column labels
    set_fill(GOLD)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(col1_x + 4, y + 6, "ÉMETTEUR")
    right_column_label = "CHAUFFEUR / SOCIÉTÉ" if is_order_document else ("CHAUFFEUR" if is_driver_statement else "DESTINATAIRE")
    c.drawString(col2_x + 4, y + 6, right_column_label)
    y -= 4

    set_fill(PRIMARY_TEXT)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(col1_x + 4, y, issuer["name"])
    if is_order_document:
        c.drawString(col2_x + 4, y, driver_display_name)
    elif is_driver_statement:
        c.drawString(col2_x + 4, y, driver_display_name)
    else:
        c.drawString(col2_x + 4, y, booking.get("client_name", "N/A"))
    y -= 12

    set_fill(MID_GREY)
    c.setFont("Helvetica", 8)
    c.drawString(col1_x + 4, y, issuer["address"])
    if is_order_document:
        c.drawString(col2_x + 4, y, driver_company_name)
    elif is_driver_statement:
        c.drawString(col2_x + 4, y, "Administrateur" if is_admin_fulfillment else driver_company_name)
    else:
        c.drawString(col2_x + 4, y, booking.get("client_email", "N/A"))
    y -= 11

    c.drawString(col1_x + 4, y, issuer["email"])
    y -= 11
    c.drawString(col1_x + 4, y, f"Tél : {issuer['phone']}")
    if is_order_document:
        c.drawString(col2_x + 4, y, f"Tél : {driver_phone}")
    elif not is_driver_statement and booking.get("client_phone"):
        c.drawString(col2_x + 4, y, f"Tél : {booking.get('client_phone')}")
    y -= 18

    if is_order_document:
        detail_h = 48
        set_fill(LIGHT_BG)
        c.rect(36, y - detail_h + 10, width - 72, detail_h, fill=1, stroke=0)
        set_fill(GOLD)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(40, y + 2, "CHAUFFEUR ASSIGNÉ")
        set_fill(MID_GREY)
        c.setFont("Helvetica", 8)
        c.drawString(40, y - 8, f"Nom : {driver_display_name}")
        c.drawString(40, y - 18, f"Tél : {driver_phone}")
        c.drawString(300, y - 8, f"N° VTC : {driver_vtc_number}")
        c.drawString(300, y - 18, f"Plaque d'immatriculation : {driver_vehicle_plate}")
        y -= detail_h + 6

    # Gold divider
    set_stroke(GOLD)
    c.setLineWidth(0.8)
    c.line(36, y, width - 36, y)
    y -= 16

    # ================================================================
    # TRIP DETAILS
    # ================================================================
    set_fill(GOLD)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(36, y, "DÉTAILS DU TRAJET")
    y -= 12

    set_fill(MID_GREY)
    c.setFont("Helvetica", 9)
    pickup_label = "Prise en charge" if is_order_document else "Départ"
    dropoff_label = "Adresse de destination" if is_order_document else "Arrivée"
    pickup_lines = wrap_pdf_text(f"{pickup_label} : {booking.get('pickup_address', 'N/A')}", width - 72)
    dropoff_lines = wrap_pdf_text(f"{dropoff_label} : {booking.get('dropoff_address', 'N/A')}", width - 72)
    for line in pickup_lines:
        c.drawString(36, y, line)
        y -= 12
    for line in dropoff_lines:
        c.drawString(36, y, line)
        y -= 12
    c.drawString(36, y, f"Date : {booking.get('pickup_date', 'N/A')} à {booking.get('pickup_time', 'N/A')}")
    if is_order_document:
        y -= 12
        c.drawString(36, y, f"Service : {'Mise à disposition' if is_disposition_transfer(booking.get('transfer_type')) else 'Course'}")
    y -= 16

    # Gold divider
    set_stroke(GOLD)
    c.setLineWidth(0.8)
    c.line(36, y, width - 36, y)
    y -= 14

    # ================================================================
    # TABLE
    # ================================================================
    table_row_h = 13

    def draw_table_header_band(cols_text: list, xs: list, band_h: int = 18):
        """Draw a gold-band table header row. Modifies the nonlocal `y` in-place."""
        nonlocal y
        set_fill(GOLD_LIGHT)
        c.rect(36, y - band_h + 12, width - 72, band_h, fill=1, stroke=0)
        set_stroke(GOLD)
        c.setLineWidth(0.5)
        c.rect(36, y - band_h + 12, width - 72, band_h, fill=0, stroke=1)
        set_fill(PRIMARY_TEXT)
        c.setFont("Helvetica-Bold", 8)
        for text, x in zip(cols_text, xs):
            if x < 0:   # negative x means right-aligned at |x|
                c.drawRightString(-x, y + 2, text)
            else:
                c.drawString(x, y + 2, text)
        y -= band_h

    if is_invoice_document:
        x_desc, x_km, x_rate, x_ht = 40, 365, 455, width - 36
        draw_table_header_band(
            ["DÉSIGNATION", "KM", "TARIF/KM HT", "PRIX HT"],
            [x_desc, -x_km, -x_rate, -x_ht]
        )
        y -= 3

        set_fill(MID_GREY)
        c.setFont("Helvetica", 9)
        pickup_lines = wrap_pdf_text(f"Départ : {booking.get('pickup_address', 'N/A')}", x_km - x_desc - 18)
        for line_index, line in enumerate(pickup_lines):
            c.drawString(x_desc, y - (line_index * table_row_h), line)
        pickup_height = max(1, len(pickup_lines)) * table_row_h
        c.drawRightString(x_km, y, "-")
        c.drawRightString(x_rate, y, "-")
        c.drawRightString(x_ht, y, "-")
        y -= pickup_height

        dropoff_lines = wrap_pdf_text(f"Arrivée : {booking.get('dropoff_address', 'N/A')}", x_km - x_desc - 18)
        for line_index, line in enumerate(dropoff_lines):
            c.drawString(x_desc, y - (line_index * table_row_h), line)
        dropoff_height = max(1, len(dropoff_lines)) * table_row_h
        c.drawRightString(x_km, y, f"{distance_km:.2f}" if distance_km else "-")
        c.drawRightString(x_rate, y, f"{unit_price_ht:.2f} EUR" if unit_price_ht else "-")
        c.drawRightString(x_ht, y, f"{line_price_ht:.2f} EUR")
        y -= dropoff_height

        set_stroke(GOLD)
        c.setLineWidth(0.5)
        c.line(36, y, width - 36, y)
        y -= 12

        # Payment method row
        set_fill(PRIMARY_TEXT)
        c.setFont("Helvetica", 9)
        c.drawString(36, y, "Mode de paiement :")
        c.drawString(138, y, f"{'[X]' if payment_method == 'cb' else '[ ]'} CB")
        c.drawString(216, y, f"{'[X]' if payment_method == 'cash' else '[ ]'} Espèces")
        c.drawString(316, y, f"{'[X]' if payment_method == 'virement' else '[ ]'} Virement bancaire")
        y -= 14

        # Sub-totals
        set_fill(MID_GREY)
        c.setFont("Helvetica", 9)
        c.drawString(36, y, "Montant HT")
        c.drawRightString(width - 36, y, f"{breakdown['price_ht']:.2f} EUR")
        y -= table_row_h
        c.drawString(36, y, f"Montant TVA ({round_amount(resolved_client_tva_rate * 100):.0f}%)")
        c.drawRightString(width - 36, y, f"{breakdown['tva_client']:.2f} EUR")
        y -= table_row_h
        total_label = "TOTAL TTC"
        total_value = breakdown['price_ttc']

    elif is_order_document:
        set_fill(MID_GREY)
        c.setFont("Helvetica", 9)
        c.drawString(36, y, "Récapitulatif de la réservation")
        y -= 12

        set_fill(PRIMARY_TEXT)
        c.drawString(36, y, "Mode de paiement :")
        c.drawString(138, y, f"{'[X]' if payment_method == 'cb' else '[ ]'} CB")
        c.drawString(216, y, f"{'[X]' if payment_method == 'cash' else '[ ]'} Espèces")
        c.drawString(316, y, f"{'[X]' if payment_method == 'virement' else '[ ]'} Virement bancaire")
        y -= 14

        set_fill(MID_GREY)
        c.drawString(36, y, "Montant HT")
        c.drawRightString(width - 36, y, f"{breakdown['price_ht']:.2f} EUR")
        y -= table_row_h
        c.drawString(36, y, f"Montant TVA ({round_amount(resolved_client_tva_rate * 100):.0f}%)")
        c.drawRightString(width - 36, y, f"{breakdown['tva_client']:.2f} EUR")
        y -= table_row_h
        total_label = "TOTAL TTC"
        total_value = breakdown["price_ttc"]

    else:
        # Driver / commission / activity
        draw_table_header_band(["DESCRIPTION", "MONTANT"], [40, -(width - 36)])
        y -= 3
        set_fill(PRIMARY_TEXT)
        c.setFont("Helvetica", 9)

    if is_driver_statement:
        if document_type == "activity":
            x_date, x_service, x_ref, x_amount = 40, 220, 410, width - 36
            # Sub-header for activity columns
            set_fill(LIGHT_BG)
            c.rect(36, y - table_row_h + 4, width - 72, table_row_h + 2, fill=1, stroke=0)
            set_fill(PRIMARY_TEXT)
            c.setFont("Helvetica-Bold", 8)
            c.drawString(x_date, y, "DATE")
            c.drawString(x_service, y, "SERVICE")
            c.drawString(x_ref, y, "RÉF.")
            c.drawRightString(x_amount, y, "MONTANT HT")
            y -= table_row_h + 2

            set_fill(MID_GREY)
            c.setFont("Helvetica", 9)
            c.drawString(x_date, y, f"{booking.get('pickup_date', 'N/A')} {booking.get('pickup_time', '')}")
            c.drawString(x_service, y, booking.get('transfer_type', 'VTC'))
            c.drawString(x_ref, y, document_number)
            c.drawRightString(x_amount, y, f"{breakdown['driver_earning']:.2f} €")
            y -= table_row_h

            set_stroke(GOLD)
            c.setLineWidth(0.5)
            c.line(36, y, width - 36, y)
            y -= 12

            c.setFont("Helvetica", 9)
            c.drawString(36, y, "Récapitulatif : Montant course client TTC")
            c.drawRightString(width - 36, y, f"{breakdown['price_ttc']:.2f} €")
            y -= table_row_h
            c.drawString(36, y, "Commission prélevée TTC")
            c.drawRightString(width - 36, y, f"- {breakdown['commission_ttc']:.2f} €")
            y -= 16
        else:
            description = "Rémunération trajet"
            set_fill(PRIMARY_TEXT)
            c.setFont("Helvetica", 9)
            c.drawString(36, y, f"{description} - {booking.get('transfer_type', 'VTC')}")
            c.drawRightString(width - 36, y, f"{breakdown['driver_earning']:.2f} EUR HT")
            y -= table_row_h

            set_fill(MID_GREY)
            c.drawString(36, y, "Montant course client TTC")
            c.drawRightString(width - 36, y, f"{breakdown['price_ttc']:.2f} EUR")
            y -= table_row_h
            c.drawString(36, y, f"Commission prélevée TTC ({round_amount(settings['commission_rate'] * 100):.0f}%)")
            c.drawRightString(width - 36, y, f"- {breakdown['commission_ttc']:.2f} EUR")
            y -= 16

        total_label = "TOTAL ACTIVITÉ TTC" if document_type == "activity" else "MONTANT À VERSER (HT)"
        total_value = breakdown['driver_earning']

    elif document_type == "commission":
        # Commission-specific two-column info block
        set_fill(LIGHT_BG)
        c.rect(36, y - 46, width - 72, 46, fill=1, stroke=0)

        set_fill(GOLD)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(40, y - 4, "Fournisseur")
        c.drawString(300, y - 4, "Destinataire")
        set_fill(MID_GREY)
        c.setFont("Helvetica", 8)
        c.drawString(40, y - 16, f"{issuer['name']}")
        c.drawString(300, y - 16, f"{booking.get('client_name', 'N/A')}")
        c.drawString(40, y - 27, issuer['email'])
        c.drawString(300, y - 27, booking.get('client_email', 'N/A'))
        y -= 46 + 8

        set_fill(PRIMARY_TEXT)
        c.setFont("Helvetica", 9)
        c.drawString(36, y, f"Commission de gestion - {booking.get('transfer_type', 'VTC')}")
        c.drawRightString(width - 36, y, f"{breakdown['commission_ht']:.2f} EUR")
        y -= table_row_h

        set_fill(MID_GREY)
        c.drawString(36, y, "Commission HT")
        c.drawRightString(width - 36, y, f"{breakdown['commission_ht']:.2f} EUR")
        y -= table_row_h
        c.drawString(36, y, f"TVA commission ({round_amount(settings['tva_commission_rate'] * 100):.0f}%)")
        c.drawRightString(width - 36, y, f"{breakdown['tva_commission']:.2f} EUR")
        y -= 16

        total_label = "TOTAL COMMISSION TTC"
        total_value = breakdown['commission_ttc']

    # ================================================================
    # TOTAL BOX  — gold fill, prominent amount
    # ================================================================
    legal_lines = []
    if is_order_document:
        legal_lines = [
            "Justification de réservation préalable : Article R3120-2 du code des transports - Arrêté du 6 août 2025."
        ]
    elif document_type != "activity":
        legal_lines = [
            "Conditions : Paiement sous 30 jours. Tout retard entraîne des pénalités de 3 fois le taux d'intérêt légal.",
        ]

    footer_top_y = 60
    show_legal_box = bool(legal_lines) and not is_order_document
    legal_box_y = footer_top_y + 12 if show_legal_box else None
    legal_box_h = 24 + (len(legal_lines) * 11) if show_legal_box else 0
    min_total_start_y = (legal_box_y + legal_box_h + 26) if show_legal_box else (footer_top_y + 44)
    y = max(y - 6, min_total_start_y)

    box_h = 30
    set_fill(DARK_GREY)
    set_stroke(DARK_GREY)
    c.setLineWidth(1.5)
    c.rect(36, y - box_h + 10, width - 72, box_h, fill=1, stroke=1)
    set_fill(WHITE)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(44, y - 4, total_label)
    c.drawRightString(width - 44, y - 4, f"{total_value:.2f} €")
    y -= box_h + 16

    # ================================================================
    # FOOTER  — anchored issuer section + dedicated legal notice block
    # ================================================================
    if show_legal_box:
        set_fill(LIGHT_BG)
        set_stroke(DARK_GREY)
        c.setLineWidth(0.8)
        c.roundRect(36, legal_box_y, width - 72, legal_box_h, 10, fill=1, stroke=1)

        set_fill(GOLD)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(48, legal_box_y + legal_box_h - 14, "Justification réglementaire" if is_order_document else "Mentions légales")

        set_fill(MID_GREY)
        c.setFont("Helvetica", 7.4)
        legal_text_y = legal_box_y + legal_box_h - 26
        for line in legal_lines:
            c.drawString(48, legal_text_y, line)
            legal_text_y -= 10

    set_stroke(GOLD)
    c.setLineWidth(1)
    c.line(36, footer_top_y, width - 36, footer_top_y)

    set_fill(MID_GREY)
    c.setFont("Helvetica", 7.6)
    c.drawCentredString(width / 2, footer_top_y - 11, issuer["name"])
    c.setFont("Helvetica-Oblique", 7.1)
    c.drawCentredString(width / 2, footer_top_y - 21, "Service de transport privé premium")

    c.setFont("Helvetica", 7.1)
    c.drawCentredString(
        width / 2,
        footer_top_y - 33,
        f"{issuer['address']}  |  Tél : {issuer['phone']}"
    )
    c.drawCentredString(
        width / 2,
        footer_top_y - 43,
        f"{issuer['email']}  |  SIRET : {issuer['siret']}"
    )
    if is_order_document and legal_lines:
        c.setFont("Helvetica", 7.2)
        c.drawString(36, 8, legal_lines[0])

    c.showPage()
    c.save()
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes

async def generate_and_store_document(booking: dict, settings: dict, document_type: str) -> Tuple[bytes, dict]:
    existing_document = await db.invoices.find_one(
        {"booking_id": booking["id"], "type": document_type},
        {"_id": 0}
    )
    if existing_document and "pdf_snapshot" in existing_document:
        pdf_snapshot = existing_document.pop("pdf_snapshot")
        if not isinstance(pdf_snapshot, bytes) or not pdf_snapshot.startswith(b"%PDF-"):
            raise RuntimeError("Archived client invoice PDF is invalid")
        return bytes(pdf_snapshot), existing_document

    if not existing_document and booking.get("initial_charge_invoice_id") and document_type in {"driver", "activity", "commission"}:
        kind = "commission" if document_type == "commission" else "driver"
        document = await db.billing_documents.find_one({"_id": f"{booking['initial_charge_invoice_id']}:{kind}"})
        if not document:
            raise HTTPException(409, "Aucun document partenaire archivé pour cette facture ; aucune nouvelle facture créée")
        frozen = document["snapshot"]
        return bytes(document["pdf"]), {
            "id": f"{booking['initial_charge_invoice_id']}:{kind}", "invoice_number": frozen["invoice_number"],
            "booking_id": booking["id"], "type": document_type, "created_at": frozen["issued_at"],
        }

    if not existing_document and document_type in {"invoice", "driver", "activity", "commission"}:
        draft = await db.charge_drafts.find_one({"_id": booking["id"]})
        if draft and draft.get("lines"):
            original = await db.invoices.find_one({"booking_id": booking["id"], "type": "invoice"}, {"id": 1})
            if not original:
                raise HTTPException(409, "Des frais sont préparés : émettez la facture initiale avec ces frais depuis l’administration")
    enriched_booking = {**booking}
    driver_profile = await get_document_driver_profile(booking)
    enriched_booking["issuer"] = await build_document_issuer_profile(booking, settings, driver=driver_profile)
    enriched_booking["document_driver_name"] = (
        booking.get("driver_name")
        or (driver_profile or {}).get("name")
        or settings["company_name"]
    )
    enriched_booking["document_driver_company"] = (
        (driver_profile or {}).get("company_name")
        or (driver_profile or {}).get("name")
        or settings["company_name"]
    )
    enriched_booking["document_driver_phone"] = (
        (driver_profile or {}).get("company_phone")
        or (driver_profile or {}).get("phone")
        or settings.get("company_phone")
        or "À compléter"
    )
    enriched_booking["document_driver_address"] = (
        (driver_profile or {}).get("company_address")
        or (driver_profile or {}).get("address")
        or settings.get("company_address")
        or "À compléter"
    )
    enriched_booking["document_driver_siret"] = (
        (driver_profile or {}).get("company_siret")
        or settings.get("company_siret")
        or "À compléter"
    )
    enriched_booking["document_driver_vtc_number"] = (
        (driver_profile or {}).get("company_vtc_number")
        or settings.get("company_vtc_number")
        or "À compléter"
    )
    enriched_booking["document_driver_vehicle_plate"] = (
        (driver_profile or {}).get("vehicle_plate")
        or booking.get("admin_vehicle_plate")
        or "À compléter"
    )
    resolved_client_tva_rate = get_client_tva_rate_for_booking(booking)

    if existing_document:
        if document_type == "invoice":
            logger.warning(
                "Client invoice %s predates PDF archiving; original PDF is unavailable",
                existing_document["invoice_number"],
            )
        existing_pdf = generate_financial_pdf(
            enriched_booking,
            settings,
            document_type,
            existing_document["invoice_number"]
        )
        return existing_pdf, existing_document

    transactional = os.getenv("SUPPLEMENTARY_INVOICES_ENABLED", "").lower() == "true"
    if transactional:
        async def publish(session):
            existing = await db.invoices.find_one(
                {"booking_id": booking["id"], "type": document_type}, {"_id": 0}, session=session,
            )
            if existing:
                pdf = existing.pop("pdf_snapshot", None)
                if not pdf:
                    raise HTTPException(409, "Document concurrent sans archive ; rechargez")
                return bytes(pdf), existing
            latest = await db.bookings.find_one({"id": booking["id"]}, session=session)
            if not latest or any(latest.get(key) != booking.get(key) for key in (
                "estimated_price", "driver_id", "fulfilled_by_admin", "commission_override", "initial_charge_invoice_id",
            )):
                raise HTTPException(409, "Course modifiée ; rechargez avant d’émettre le document")
            if document_type in {"invoice", "driver", "activity", "commission"}:
                draft = await ChargeDrafts(db.charge_drafts, session=session).get(booking["id"])
                if draft["lines"]:
                    original = await db.invoices.find_one(
                        {"booking_id": booking["id"], "type": "invoice"}, {"id": 1}, session=session,
                    )
                    if document_type == "invoice" or not original:
                        raise HTTPException(409, "Des frais sont préparés : utilisez l’émission initiale avec frais")
                await db.charge_drafts.update_one(
                    {"_id": booking["id"], "revision": draft["revision"]},
                    {"$inc": {"revision": 1}}, session=session,
                )
            number = await next_billing_number(db, session)
            pdf = generate_financial_pdf(enriched_booking, settings, document_type, number)
            snapshot_breakdown = enriched_booking.get("financial_snapshot") or compute_financial_breakdown(
                booking["estimated_price"], settings["commission_rate"], resolved_client_tva_rate,
                settings["tva_commission_rate"], booking.get("commission_override"), bool(booking.get("fulfilled_by_admin")),
            )
            prefix = "commission" if document_type == "commission" else "driver" if document_type in {"driver", "activity"} else "price"
            amount = snapshot_breakdown["commission_ttc" if prefix == "commission" else "driver_earning" if prefix == "driver" else "price_ttc"]
            ht = snapshot_breakdown["commission_ht" if prefix == "commission" else "driver_earning" if prefix == "driver" else "price_ht"]
            metadata = {
                "id": str(uuid.uuid4()), "invoice_number": number, "booking_id": booking["id"], "type": document_type,
                "client_name": booking.get("client_name", "N/A"), "client_email": booking.get("client_email", "N/A"),
                "driver_id": booking.get("driver_id"), "driver_name": booking.get("driver_name"),
                "amount_ttc": amount, "amount_ht": ht, "tva_amount": round_amount(amount - ht),
                "tva_rate": settings["tva_commission_rate"] if prefix == "commission" else 0 if prefix == "driver" else resolved_client_tva_rate,
                "created_at": datetime.now(timezone.utc), "financial_snapshot": snapshot_breakdown,
            }
            await db.invoices.insert_one({**metadata, "pdf_snapshot": pdf}, session=session)
            if document_type == "invoice":
                await db.bookings.update_one(
                    {"id": booking["id"]}, {"$set": {"financial_snapshot": snapshot_breakdown, "has_issued_invoice": True}}, session=session,
                )
            return pdf, metadata
        return await billing_transaction(db, publish)

    document_number = await get_next_sequential_number()
    pdf_bytes = generate_financial_pdf(enriched_booking, settings, document_type, document_number)
    breakdown = compute_financial_breakdown(
        booking["estimated_price"],
        settings["commission_rate"],
        resolved_client_tva_rate,
        settings["tva_commission_rate"],
        booking.get("commission_override"),
        bool(booking.get("fulfilled_by_admin"))
    )

    if document_type in ("driver", "activity"):
        amount_ttc = breakdown["driver_earning"]
        amount_ht = breakdown["driver_earning"]
        tva_amount = 0.0
        tva_rate = 0.0
    elif document_type == "commission":
        amount_ttc = breakdown["commission_ttc"]
        amount_ht = breakdown["commission_ht"]
        tva_amount = breakdown["tva_commission"]
        tva_rate = settings["tva_commission_rate"]
    else:
        amount_ttc = breakdown["price_ttc"]
        amount_ht = breakdown["price_ht"]
        tva_amount = breakdown["tva_client"]
        tva_rate = resolved_client_tva_rate

    metadata = {
        "id": str(uuid.uuid4()),
        "invoice_number": document_number,
        "booking_id": booking["id"],
        "client_name": booking.get("client_name", "N/A"),
        "client_email": booking.get("client_email", "N/A"),
        "amount_ttc": amount_ttc,
        "amount_ht": amount_ht,
        "tva_amount": tva_amount,
        "tva_rate": tva_rate,
        "type": document_type,
        "driver_id": booking.get("driver_id"),
        "driver_name": booking.get("driver_name"),
        "created_at": datetime.now(timezone.utc)
    }
    stored_metadata = dict(metadata)
    if document_type == "invoice":
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError("Generated client invoice PDF is invalid")
        stored_metadata["pdf_snapshot"] = pdf_bytes
    try:
        await db.invoices.insert_one(stored_metadata)
    except DuplicateKeyError:
        existing = await db.invoices.find_one(
            {"booking_id": booking["id"], "type": document_type}, {"_id": 0},
        )
        if existing is None:
            raise
        if document_type == "invoice":
            snapshot = existing.pop("pdf_snapshot", None)
            if not isinstance(snapshot, bytes) or not snapshot.startswith(b"%PDF-"):
                raise RuntimeError("Concurrent invoice exists without an archived PDF")
            logger.warning(
                "Concurrent invoice allocation %s was not issued; invoice %s already exists",
                document_number, existing["invoice_number"],
            )
            return bytes(snapshot), existing
        return generate_financial_pdf(enriched_booking, settings, document_type, existing["invoice_number"]), existing
    return pdf_bytes, metadata

# ==================== EMAIL SERVICE ====================

def booking_short_reference(booking_id) -> str:
    return str(booking_id or "").strip()[:6].upper() or "INCONNU"


def get_logo_url() -> str:
    """Return the absolute public URL for the Econnect VTC logo."""
    return f"{FRONTEND_URL.rstrip('/')}/photo/logo.png"


def _ensure_stripe_configured():
    if not STRIPE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Configuration Stripe absente")


def stripe_checkout_error_detail(exc: Exception) -> str:
    error_type = type(exc).__name__.lower()
    stripe_code = str(getattr(exc, "code", "") or "").strip().lower()
    if "authentication" in error_type or stripe_code == "api_key_expired":
        return "Stripe refuse la configuration du paiement. Vérifiez la clé secrète et le compte Stripe."
    if "invalidrequest" in error_type:
        return "Stripe refuse la demande de paiement. Vérifiez la configuration du compte, des moyens de paiement et des URLs de retour."
    if "permission" in error_type:
        return "Le compte Stripe n’autorise pas la création de ce paiement. Vérifiez ses droits et son activation."
    if "apiconnection" in error_type or "connection" in error_type:
        return "Stripe est momentanément inaccessible. Réessayez dans quelques instants."
    if stripe_code in {"amount_too_small", "amount_too_large"}:
        return "Le montant du paiement est refusé par Stripe."
    return "Stripe a refusé la création du paiement. Vérifiez la configuration du compte puis réessayez."


def _safe_frontend_url(path: Optional[str], fallback: str, extra_params: Optional[List[Tuple[str, str]]] = None) -> str:
    target_path = (path or fallback).strip()
    if not target_path.startswith("/"):
        target_path = fallback
    params = urlencode([(k, v) for k, v in (extra_params or []) if v is not None])
    params = params.replace("%7BCHECKOUT_SESSION_ID%7D", "{CHECKOUT_SESSION_ID}")
    if params:
        delimiter = "&" if "?" in target_path else "?"
        target_path = f"{target_path}{delimiter}{params}"
    return f"{FRONTEND_URL}{target_path}"


def _stripe_value(obj, key: str, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _normalized_stripe_value(obj, key: str) -> str:
    return str(_stripe_value(obj, key) or "").lower()


def _resolve_refund_payment_status(booking: dict, refund_amount: Optional[float]) -> Optional[str]:
    if refund_amount is None:
        return None
    paid_amount = booking.get("paid_amount")
    if paid_amount is None:
        paid_amount = booking.get("estimated_price")
    if paid_amount is None:
        return "refunded"
    if round_amount(refund_amount) < round_amount(float(paid_amount)):
        return "partially_refunded"
    return "refunded"


async def _refund_booking_payment(booking: dict, amount: Optional[float], initiated_by: str) -> dict:
    existing_refund_id = booking.get("stripe_refund_id")
    existing_payment_status = booking.get("payment_status")
    if existing_refund_id or existing_payment_status in {"refunded", "partially_refunded"}:
        return {
            "stripe_refund_id": existing_refund_id,
            "refund_amount": booking.get("refund_amount"),
            "refund_currency": booking.get("refund_currency") or booking.get("paid_currency"),
            "refund_status": booking.get("refund_status") or "succeeded",
            "refunded_at": booking.get("refunded_at"),
            "refund_initiated_by": booking.get("refund_initiated_by"),
        }

    if (
        booking.get("payment_status") not in {"paid", "partially_paid"}
        or not booking.get("stripe_payment_intent_id")
    ):
        return {
            "stripe_refund_id": None,
            "refund_amount": None,
            "refund_currency": None,
            "refund_status": "none",
            "refunded_at": None,
            "refund_initiated_by": None,
        }

    paid_amount = booking.get("paid_amount")
    if paid_amount is None:
        paid_amount = booking.get("estimated_price")
    if paid_amount is None:
        raise HTTPException(status_code=400, detail="Montant payé introuvable pour cette réservation")
    paid_amount = round_amount(float(paid_amount))

    partial_refund = amount is not None
    if partial_refund:
        requested_amount = round_amount(float(amount))
        if requested_amount <= 0 or requested_amount > paid_amount:
            raise HTTPException(status_code=400, detail=f"Montant de remboursement invalide. Il doit être > 0 et <= {paid_amount:.2f}")
        refund_amount = requested_amount
    else:
        refund_amount = paid_amount

    _ensure_stripe_configured()

    refund_payload = {"payment_intent": booking["stripe_payment_intent_id"]}
    if partial_refund:
        refund_payload["amount"] = int(round(refund_amount * 100))

    try:
        stripe_refund = stripe.Refund.create(
            **refund_payload,
            idempotency_key=(
                f"booking-refund-{booking['id']}-{booking['stripe_payment_intent_id']}-"
                f"{int(round(refund_amount * 100))}"
            ),
        )
    except stripe.error.StripeError as exc:
        raise HTTPException(status_code=502, detail=f"Échec du remboursement Stripe: {str(exc)}")

    refunded_at = datetime.now(timezone.utc)
    refund_created_at = _stripe_value(stripe_refund, "created")
    if refund_created_at:
        refunded_at = datetime.fromtimestamp(float(refund_created_at), tz=timezone.utc)

    refund_amount_value = _stripe_amount_to_float(_stripe_value(stripe_refund, "amount"))
    if refund_amount_value is None:
        refund_amount_value = refund_amount
    refund_currency = (_stripe_value(stripe_refund, "currency") or booking.get("paid_currency") or "EUR").upper()

    return {
        "stripe_refund_id": _stripe_value(stripe_refund, "id"),
        "refund_amount": round_amount(float(refund_amount_value)),
        "refund_currency": refund_currency,
        "refund_status": _normalized_stripe_value(stripe_refund, "status") or "pending",
        "refunded_at": refunded_at,
        "refund_initiated_by": initiated_by,
    }


def build_email_html(
    title: str,
    body_html: str,
    cta_label: Optional[str] = None,
    cta_url: Optional[str] = None,
) -> str:
    """
    Build a responsive HTML email with a branded header (logo), body, optional CTA
    button, and a footer.  All styles are inline for maximum email-client compatibility.
    Layout is table-based so it renders correctly in Outlook.
    """
    logo_url = get_logo_url()
    current_year = datetime.now(timezone.utc).year

    cta_block = ""
    if cta_label and cta_url:
        cta_block = f"""
        <tr>
          <td align="center" style="padding: 24px 0 8px 0;">
            <a href="{cta_url}"
               style="display: inline-block; background-color: #D4AF37; color: #0A0A0A;
                      font-family: Arial, sans-serif; font-size: 15px; font-weight: bold;
                      text-decoration: none; padding: 14px 32px; border-radius: 8px;">
              {cta_label}
            </a>
          </td>
        </tr>"""

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #0A0A0A; font-family: Arial, sans-serif;">

  <!-- Outer wrapper -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0"
         style="background-color: #0A0A0A; padding: 32px 16px;">
    <tr>
      <td align="center">

        <!-- Card -->
        <table width="600" cellpadding="0" cellspacing="0" border="0"
               style="max-width: 600px; width: 100%; background-color: #141414;
                      border-radius: 12px; border: 1px solid #2A2A2A; overflow: hidden;">

          <!-- Header with logo -->
          <tr>
            <td align="center"
                style="background-color: #0A0A0A; padding: 28px 32px;
                       border-bottom: 1px solid #D4AF37;">
              <img src="{logo_url}" alt="Econnect VTC"
                   width="160" height="auto"
                   style="display: block; max-width: 160px; height: auto;" />
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding: 32px 40px 8px 40px; color: #FAFAFA;">

              <!-- Title -->
              <h1 style="margin: 0 0 24px 0; font-size: 22px; font-weight: bold;
                         color: #D4AF37; border-bottom: 1px solid #2A2A2A;
                         padding-bottom: 16px;">
                {title}
              </h1>

              <!-- Dynamic body -->
              <div style="color: #FAFAFA; font-size: 15px; line-height: 1.6;">
                {body_html}
              </div>

            </td>
          </tr>

          <!-- CTA -->
          {f'''<tr><td style="padding: 0 40px;">
            <table width="100%" cellpadding="0" cellspacing="0" border="0">
              {cta_block}
            </table>
          </td></tr>''' if cta_block else ""}

          <!-- Spacer -->
          <tr><td style="height: 32px;"></td></tr>

          <!-- Footer -->
          <tr>
            <td align="center"
                style="background-color: #0A0A0A; padding: 20px 32px;
                       border-top: 1px solid #2A2A2A;">
              <p style="margin: 0 0 4px 0; color: #D4AF37; font-size: 13px;
                        font-weight: bold; letter-spacing: 1px;">
                ECONNECT VTC
              </p>
              <p style="margin: 0 0 4px 0; color: #A1A1AA; font-size: 12px;">
                Service de transport privé premium
              </p>
              <p style="margin: 0; color: #A1A1AA; font-size: 11px;">
                &copy; {current_year} Econnect VTC. Tous droits réservés.
              </p>
            </td>
          </tr>

        </table>
        <!-- /Card -->

      </td>
    </tr>
  </table>
  <!-- /Outer wrapper -->

</body>
</html>"""


async def send_notification_email(
    to_email: str,
    subject: str,
    html_content: str,
    attachment_bytes: Optional[bytes] = None,
    attachment_filename: Optional[str] = None,
    template_key: Optional[str] = None,
    template_id: Optional[int] = None,
    template_params: Optional[dict] = None,
    attachments: Optional[List[Tuple[str, bytes]]] = None,
    sender_email: Optional[str] = None,
    sender_name: Optional[str] = None,
    reply_to: Optional[str] = None,
):
    """Send through Brevo, then retry client notifications through configured SMTP."""
    sent = await send_brevo_transactional_email(
        to_email,
        subject,
        html_content,
        attachment_bytes=attachment_bytes,
        attachment_filename=attachment_filename,
        template_key=template_key,
        template_id=template_id,
        template_params=template_params,
        attachments=attachments,
        sender_email=sender_email,
        sender_name=sender_name,
        reply_to=reply_to,
    )
    if sent or not _smtp_enabled():
        return sent

    host = os.environ["SMTP_HOST"].strip()
    username = os.environ.get("SMTP_USERNAME", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = (
        sender_email
        or os.environ.get("SMTP_FROM_EMAIL", "").strip()
        or username
        or os.environ.get("BREVO_RESERVATION_SENDER_EMAIL", "").strip()
        or os.environ.get("BREVO_SENDER_EMAIL", "").strip()
        or DEFAULT_BOOKING_ALERT_EMAIL
    )
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError:
        logger.error("SMTP_PORT must be an integer; unable to retry email to %s", to_email)
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = to_email
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content("Consultez le contenu HTML de cet email dans votre messagerie.")
    message.add_alternative(html_content, subtype="html")
    for filename, content in attachments or []:
        message.add_attachment(content, maintype="application", subtype="octet-stream", filename=filename)
    if attachment_bytes:
        message.add_attachment(
            attachment_bytes,
            maintype="application",
            subtype="octet-stream",
            filename=attachment_filename or "document.pdf",
        )

    try:
        await asyncio.to_thread(
            _send_smtp_message,
            message,
            host,
            port,
            username,
            password,
            _smtp_bool(os.environ.get("SMTP_USE_TLS")),
        )
        logger.warning("Brevo failed; email to %s delivered through SMTP fallback", to_email)
        return True
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("SMTP fallback failed for client email to %s: %s", to_email, exc)
        return False


DEFAULT_BOOKING_ALERT_EMAIL = "reservation@econnect-vtc.com"


def _smtp_enabled() -> bool:
    return bool(os.environ.get("SMTP_HOST", "").strip())


def _smtp_bool(value: Optional[str], default: bool = True) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _send_smtp_message(message: EmailMessage, host: str, port: int, username: str, password: str, use_tls: bool):
    smtp_factory = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with smtp_factory(host, port, timeout=20) as smtp:
        smtp.ehlo()
        if use_tls and port != 465:
            smtp.starttls()
            smtp.ehlo()
        if username:
            smtp.login(username, password)
        smtp.send_message(message)


async def send_booking_alert_email(subject: str, html_content: str) -> bool:
    """Send administrator alerts through SMTP, falling back to Brevo."""
    settings = await get_commission_settings()
    recipient = (
        str(settings.get("booking_alert_email") or "").strip()
        or os.environ.get("ADMIN_BOOKING_ALERT_EMAIL", "").strip()
        or DEFAULT_BOOKING_ALERT_EMAIL
    )
    async def send_by_brevo():
        return await send_notification_email(
            recipient,
            subject,
            html_content,
            sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL")
            or os.environ.get("BREVO_SENDER_EMAIL")
            or DEFAULT_BOOKING_ALERT_EMAIL,
        )
    if not _smtp_enabled():
        sent = await send_by_brevo()
        if not sent:
            logger.warning("Neither SMTP nor Brevo is available for booking alert to %s", recipient)
        return sent

    host = os.environ["SMTP_HOST"].strip()
    username = os.environ.get("SMTP_USERNAME", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = (
        os.environ.get("SMTP_FROM_EMAIL", "").strip()
        or username
        or os.environ.get("BREVO_RESERVATION_SENDER_EMAIL", "").strip()
        or DEFAULT_BOOKING_ALERT_EMAIL
    )
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError:
        logger.error("SMTP_PORT must be an integer")
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content("Consultez l'espace administration pour les détails de cette course.")
    message.add_alternative(html_content, subtype="html")

    try:
        await asyncio.to_thread(
            _send_smtp_message,
            message,
            host,
            port,
            username,
            password,
            _smtp_bool(os.environ.get("SMTP_USE_TLS")),
        )
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Failed to send booking alert by SMTP to %s: %s", recipient, exc)
        logger.warning("Retrying booking alert to %s through Brevo", recipient)
        return await send_by_brevo()
    return True


async def send_admin_booking_alert(
    booking: dict,
    event: str,
    reason: Optional[str] = None,
    actor_name: Optional[str] = None,
    payment_amount: Optional[float] = None,
) -> bool:
    reference = booking_short_reference(booking.get("id"))
    event_labels = {
        "new_booking": "Nouvelle demande de course",
        "payment_confirmed": "Paiement confirmé",
        "booking_modified": "Modification d'une course",
        "client_cancellation": "Demande d'annulation client",
        "driver_cancellation": "Retrait chauffeur — course à réaffecter",
        "admin_cancellation": "Annulation administrative de course",
        "cancellation_approved": "Annulation de course approuvée",
        "booking_completed": "Course terminée",
    }
    title = event_labels.get(event, "Alerte course")

    def admin_booking_path() -> str:
        stored_path = str(booking.get("landing_page_path") or "").strip()
        if stored_path.startswith("/"):
            return stored_path
        page_paths = {
            "paris": "/vtc-paris",
            "airport": "/vtc-aeroport-paris",
            "disneyland": "/vtc-disneyland-paris",
            "luxe": "/chauffeur-prive-luxe",
        }
        return page_paths.get(str(booking.get("landing_page") or "").strip(), "Compte client / site")

    def display_request_type() -> str:
        request_type = str(booking.get("booking_request_type") or "").strip().lower()
        if booking.get("transfer_type") == "disposition" or request_type == "mise_a_disposition":
            hours = booking.get("disposition_hours")
            hours_label = f"{float(hours):g}" if hours is not None else "durée à confirmer"
            return f"Mise à disposition ({hours_label} h)"
        if request_type in {"immediate", "immediat", "trajet_immediat"}:
            return "Trajet immédiat"
        return "Trajet"

    def amount_label(amount: Any) -> str:
        try:
            value = float(amount)
        except (TypeError, ValueError):
            return "À confirmer"
        return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " €"

    def route_short_label(address: Any) -> str:
        text = str(address or "").strip()
        postcode_city = re.search(r"\b\d{5}\s+([^,\d]+)", text)
        if postcode_city:
            return " ".join(postcode_city.group(1).split())
        parts = [part.strip() for part in text.split(",") if part.strip()]
        if len(parts) > 1:
            return " ".join((re.sub(r"^\d{5}\s+", "", parts[-2]).strip() or parts[-1]).split())
        return " ".join(parts[0].split()) if parts else "Adresse à confirmer"

    def linked_value(value: Any, href: str) -> str:
        label = html_escape(str(value or "-"))
        safe_href = html_escape(href, quote=True)
        return f'<a href="{safe_href}" style="color:#F3D67A;text-decoration:underline;">{label}</a>'

    def count_label(value: Any, default: int) -> str:
        try:
            return str(max(int(value), 0))
        except (TypeError, ValueError):
            return str(default)

    if event == "payment_confirmed":
        amount = payment_amount if payment_amount is not None else booking.get("paid_amount")
        phone = str(booking.get("client_phone") or "")
        phone_href = re.sub(r"[^\d+]", "", phone)
        payment_rows = [
            ("Référence", html_escape(reference)),
            ("Client", html_escape(str(booking.get("client_name") or "-"))),
            (
                "Téléphone",
                linked_value(phone or "-", f"tel:{phone_href}") if phone_href else "-",
            ),
            ("Montant", html_escape(amount_label(amount))),
        ]
        rows_html = "".join(
            f'<tr><td style="padding:6px 0;color:#A1A1AA;width:40%;">{label}</td>'
            f'<td style="padding:6px 0;color:#FAFAFA;">{value}</td></tr>'
            for label, value in payment_rows
        )
        html_content = build_email_html(
            title="Paiement confirmé",
            body_html=(
                f"<p>Le paiement Stripe de la course <strong>#{html_escape(reference)}</strong> est confirmé.</p>"
                f'<table cellpadding="0" cellspacing="0" border="0" width="100%">{rows_html}</table>'
            ),
        )
        return await send_booking_alert_email(
            f"Paiement confirmé - #{reference} - {amount_label(amount)}",
            html_content,
        )

    if event == "new_booking":
        payment_paid = booking.get("payment_status") == "paid"
        payment_method = normalize_payment_method_code(booking.get("payment_method"))
        payment_label = (
            "Payé"
            if payment_paid
            else "Non payé - paiement sur facture"
            if payment_method == "invoice"
            else "Non payé - en attente Stripe"
        )
        phone = str(booking.get("client_phone") or "")
        phone_href = re.sub(r"[^\d+]", "", phone)
        email = str(booking.get("client_email") or "")
        total_amount = amount_label(booking.get("estimated_price"))
        origin_parts = [admin_booking_path()]
        for label, key in (
            ("utm_source", "utm_source"),
            ("utm_campaign", "utm_campaign"),
            ("gclid", "gclid"),
        ):
            value = booking.get(key)
            if value:
                origin_parts.append(f"{label}={value}")
        rows = [
            ("Référence", html_escape(reference)),
            ("Client", html_escape(str(booking.get("client_name") or "-"))),
            ("Téléphone", linked_value(phone or "-", f"tel:{phone_href}") if phone_href else "-"),
            ("E-mail", linked_value(email or "-", f"mailto:{email}") if email else "-"),
            ("Prix total", html_escape(total_amount)),
            ("Statut de paiement", html_escape(payment_label)),
            ("Type de demande", html_escape(display_request_type())),
            (
                "Véhicule",
                html_escape(str(
                    booking.get("vehicle_category_name")
                    or booking.get("vehicle_category_id")
                    or "-"
                )),
            ),
            ("Passagers", count_label(booking.get("passenger_count"), 1)),
            ("Valises", count_label(booking.get("luggage_count"), 0)),
            ("Départ", html_escape(str(booking.get("pickup_address") or "-"))),
            ("Arrivée", html_escape(str(booking.get("dropoff_address") or "-"))),
            (
                "Prise en charge",
                html_escape(
                    f"{booking.get('pickup_date') or '-'} à {booking.get('pickup_time') or '-'}"
                ),
            ),
            ("Origine", html_escape(" · ".join(origin_parts))),
        ]
        if booking.get("notes"):
            rows.append(("Notes / demandes particulières", html_escape(str(booking.get("notes")))))
        rows_html = "".join(
            f'<tr><td style="padding:6px 0;color:#A1A1AA;width:40%;vertical-align:top;">'
            f'{label}</td><td style="padding:6px 0;color:#FAFAFA;word-break:break-word;">'
            f'{value}</td></tr>'
            for label, value in rows
        )
        subject_state = "PAYÉE" if payment_paid else "NON PAYÉE"
        pickup_label = route_short_label(booking.get("pickup_address"))
        dropoff_label = route_short_label(booking.get("dropoff_address"))
        html_content = build_email_html(
            title=title,
            body_html=(
                f"<p>Nouvelle demande <strong>#{html_escape(reference)}</strong> à traiter.</p>"
                f'<table cellpadding="0" cellspacing="0" border="0" width="100%">{rows_html}</table>'
            ),
            cta_label="Ouvrir l'administration",
            cta_url=f"{FRONTEND_URL}/fr/admin/bookings",
        )
        return await send_booking_alert_email(
            f"Nouvelle demande {subject_state} - {pickup_label} → {dropoff_label} - {total_amount}",
            html_content,
        )

    rows = [
        ("Référence", reference),
        ("Client", booking.get("client_name") or "-"),
        ("Date", booking.get("pickup_date") or "-"),
        ("Heure", booking.get("pickup_time") or "-"),
        ("Départ", booking.get("pickup_address") or "-"),
        ("Arrivée", booking.get("dropoff_address") or "-"),
    ]
    if actor_name:
        rows.append(("Auteur", actor_name))
    if reason:
        rows.append(("Motif", reason))
    rows_html = "".join(
        f'<tr><td style="padding:6px 0;color:#A1A1AA;width:40%;">'
        f'{html_escape(str(label))}</td><td style="padding:6px 0;color:#FAFAFA;">'
        f'{html_escape(str(value))}</td></tr>'
        for label, value in rows
    )
    html_content = build_email_html(
        title=title,
        body_html=(
            f"<p>Une action nécessitant votre attention concerne la course "
            f"<strong>#{html_escape(reference)}</strong>.</p>"
            f'<table cellpadding="0" cellspacing="0" border="0" width="100%">{rows_html}</table>'
        ),
        cta_label="Ouvrir l'administration",
        cta_url=f"{FRONTEND_URL}/fr/admin/bookings",
    )
    return await send_booking_alert_email(f"{title} #{reference}", html_content)


async def _notify_admin_booking_alert(
    booking: dict,
    event: str,
    reason: Optional[str] = None,
    actor_name: Optional[str] = None,
    payment_amount: Optional[float] = None,
) -> bool:
    try:
        sent = await send_admin_booking_alert(
            booking,
            event,
            reason=reason,
            actor_name=actor_name,
            payment_amount=payment_amount,
        )
        if not sent:
            logger.warning("Administrator booking alert was not sent for booking %s (%s)", booking.get("id"), event)
        return sent
    except Exception:
        logger.exception("Failed to prepare administrator booking alert for %s", booking.get("id"))
        return False


async def _notify_admin_payment_confirmation(
    booking: dict,
    payment_amount: Optional[float],
) -> bool:
    booking_id = booking.get("id")
    notification_id = (
        booking.get("stripe_payment_intent_id")
        or booking.get("stripe_checkout_session_id")
    )
    if not booking_id or not notification_id:
        return False
    if booking.get("admin_payment_confirmation_id") == notification_id:
        return False

    now = datetime.now(timezone.utc)
    token = str(uuid.uuid4())
    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "admin_payment_confirmation_id": {"$ne": notification_id},
            "$or": [
                {"admin_payment_confirmation_pending": {"$exists": False}},
                {"admin_payment_confirmation_pending.claimed_at": {"$lt": now - timedelta(minutes=10)}},
            ],
        },
        {
            "$set": {
                "admin_payment_confirmation_pending": {
                    "token": token,
                    "claimed_at": now,
                    "notification_id": notification_id,
                },
            },
        },
    )
    if result.modified_count != 1:
        return False

    sent = await _notify_admin_booking_alert(
        booking,
        "payment_confirmed",
        payment_amount=payment_amount,
    )
    if sent:
        await db.bookings.update_one(
            {
                "id": booking_id,
                "admin_payment_confirmation_pending.token": token,
            },
            {
                "$set": {"admin_payment_confirmation_id": notification_id},
                "$unset": {"admin_payment_confirmation_pending": ""},
            },
        )
    else:
        await release_booking_email(booking_id, "admin_payment_confirmation", token)
    return sent


async def claim_booking_email(booking_id: str, driver_id: str, flag: str, sent_value: Any):
    now = datetime.now(timezone.utc)
    claim_field = f"{flag}_pending"
    token = str(uuid.uuid4())
    available_claims = [
        {claim_field: {"$exists": False}},
        {f"{claim_field}.claimed_at": {"$lt": now - timedelta(minutes=10)}},
    ]
    if sent_value is not None:
        available_claims.append({f"{claim_field}.driver_id": {"$ne": driver_id}})
    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "driver_id": driver_id,
            flag: {"$ne": sent_value} if sent_value is not None else {"$exists": False},
            "$or": available_claims,
        },
        {"$set": {claim_field: {"token": token, "claimed_at": now, "driver_id": driver_id}}},
    )
    return token if result.modified_count == 1 else None


async def release_booking_email(booking_id: str, flag: str, token: Optional[str]):
    if not token:
        return
    try:
        claim_field = f"{flag}_pending"
        await db.bookings.update_one(
            {"id": booking_id, f"{claim_field}.token": token},
            {"$unset": {claim_field: ""}},
        )
    except Exception as exc:
        logger.error("Failed to release email claim for booking %s (%s)", booking_id, exc.__class__.__name__)


async def send_driver_assigned_to_client(booking: dict, driver_info: dict):
    booking_id = booking.get("id")
    driver_id = booking.get("driver_id")
    if not booking_id or not driver_id:
        return False
    client_email = booking.get("client_email")
    if not client_email and booking.get("client_id"):
        client = await db.users.find_one(
            {"id": booking["client_id"], "role": "client"},
            {"_id": 0, "email": 1},
        )
        client_email = (client or {}).get("email")
    if not client_email:
        return False
    if booking.get("client_driver_notified_driver_id") == driver_id:
        return False

    claim_token = None
    flag = "client_driver_notified_driver_id"
    try:
        existing = await db.bookings.find_one(
            {"id": booking_id}, {"_id": 0, "client_driver_notified_driver_id": 1}
        )
        if existing and existing.get("client_driver_notified_driver_id") == driver_id:
            return False
        claim_token = await claim_booking_email(booking_id, driver_id, flag, driver_id)
        if not claim_token:
            return False

        vehicle_model = " ".join(
            str(value) for value in (driver_info.get("vehicle_brand"), driver_info.get("vehicle_model"))
            if value
        ) or "-"
        params = {
            "CLIENT_NAME": booking.get("client_name") or "-",
            "BOOKING_ID": booking_short_reference(booking_id),
            "BOOKING_REFERENCE": booking_short_reference(booking_id),
            "PICKUP_DATE": booking.get("pickup_date") or "-",
            "PICKUP_TIME": booking.get("pickup_time") or "-",
            "PICKUP_ADDRESS": booking.get("pickup_address") or "-",
            "DROPOFF_ADDRESS": booking.get("dropoff_address") or "-",
            "DRIVER_NAME": driver_info.get("name") or "-",
            "DRIVER_PHONE": driver_info.get("phone") or "-",
            "VEHICLE_MODEL": vehicle_model,
            "VEHICLE_PLATE": driver_info.get("vehicle_plate") or "-",
            "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
        }
        if booking.get("fulfilled_by_admin"):
            # Internal role labels must not appear in the client-facing details.
            for key in ("DRIVER_NAME", "VEHICLE_MODEL", "VEHICLE_PLATE"):
                params[key] = re.sub(r"\badmin\w*\b", "", str(params[key]), flags=re.IGNORECASE).strip() or "-"

        rows = "".join(
            f"<tr><td>{label}</td><td>{html_escape(str(params[key]))}</td></tr>"
            for label, key in (
                ("Client", "CLIENT_NAME"), ("Référence", "BOOKING_REFERENCE"),
                ("Date", "PICKUP_DATE"), ("Heure", "PICKUP_TIME"),
                ("Départ", "PICKUP_ADDRESS"), ("Arrivée", "DROPOFF_ADDRESS"),
                ("Chauffeur", "DRIVER_NAME"), ("Téléphone", "DRIVER_PHONE"),
                ("Véhicule", "VEHICLE_MODEL"), ("Immatriculation", "VEHICLE_PLATE"),
            )
        )
        html_content = build_email_html(
            title="Votre chauffeur est assigné",
            body_html=f"<p>Votre chauffeur est prêt à vous accompagner.</p><table>{rows}</table>",
            cta_label="Voir mes réservations",
            cta_url=params["BOOKING_URL"],
        )
        sent = await send_notification_email(
            client_email,
            f"🚗 Votre chauffeur est assigné – course #{booking_short_reference(booking_id)}",
            html_content,
            sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL") or None,
            template_key=TEMPLATE_KEY_DRIVER_ASSIGNED_CLIENT,
            template_params=params,
        )
        if sent:
            await db.bookings.update_one(
                {"id": booking_id, "driver_id": driver_id, f"{flag}_pending.token": claim_token},
                {"$set": {"client_driver_notified_driver_id": driver_id}},
            )
        return sent
    except Exception as exc:
        logger.error("Failed to send driver assignment email for booking %s (%s)", booking_id, exc.__class__.__name__)
        return False
    finally:
        await release_booking_email(booking_id, flag, claim_token)


async def send_booking_notification_to_driver(driver: dict, booking: dict, client: dict, order_download_url: Optional[str] = None):
    """Send notification to driver when a booking is assigned"""
    reference = booking_short_reference(booking.get("id"))
    subject = f"🚗 Nouvelle course assignée #{reference} - {booking['pickup_date']} à {booking['pickup_time']}"

    notes_row = (
        f"<tr><td style='padding: 6px 0; color: #A1A1AA; font-size: 13px;'>Notes</td>"
        f"<td style='padding: 6px 0; color: #FAFAFA;'>{booking.get('notes', '')}</td></tr>"
        if booking.get('notes') else ""
    )

    body_html = f"""
<h2 style="margin: 0 0 12px 0; font-size: 16px; color: #FAFAFA;">Détails du client</h2>
<table cellpadding="0" cellspacing="0" border="0" width="100%"
       style="font-size: 14px; margin-bottom: 24px;">
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Nom</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{client.get('name', 'N/A')}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">Téléphone</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{client.get('phone', 'N/A')}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">Email</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{client.get('email', 'N/A')}</td>
  </tr>
</table>

<h2 style="margin: 0 0 12px 0; font-size: 16px; color: #FAFAFA;">Détails de la course</h2>
<table cellpadding="0" cellspacing="0" border="0" width="100%"
       style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Référence</td><td style="padding: 6px 0; color: #FAFAFA;">{html_escape(reference)}</td></tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA; width: 40%;">&#128197; Date</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{booking['pickup_date']}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">&#9200; Heure</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{booking['pickup_time']}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">&#128205; Départ</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{booking['pickup_address']}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">&#127937; Arrivée</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{booking['dropoff_address']}</td>
  </tr>
  <tr>
    <td style="padding: 6px 0; color: #A1A1AA;">Type</td>
    <td style="padding: 6px 0; color: #FAFAFA;">{booking['transfer_type']}</td>
  </tr>
  {notes_row}
</table>

{'<p style="color: #A1A1AA; font-size: 13px; margin: 0;">Connectez-vous à votre espace chauffeur pour confirmer.</p>' if not order_download_url else ""}
"""

    cta_label = "Télécharger le bon de commande" if order_download_url else None

    html_content = build_email_html(
        title="Nouvelle course assignée",
        body_html=body_html,
        cta_label=cta_label,
        cta_url=order_download_url,
    )
    params = {
        "CLIENT_NAME": client.get("name") or "-",
        "CLIENT_PHONE": client.get("phone") or "-",
        "CLIENT_EMAIL": client.get("email") or "-",
        "BOOKING_ID": reference,
        "BOOKING_REFERENCE": reference,
        "PICKUP_DATE": booking.get("pickup_date") or "-",
        "PICKUP_TIME": booking.get("pickup_time") or "-",
        "PICKUP_ADDRESS": booking.get("pickup_address") or "-",
        "DROPOFF_ADDRESS": booking.get("dropoff_address") or "-",
        "TRANSFER_TYPE": booking.get("transfer_type") or "-",
        "NOTES": booking.get("notes") or "-",
        "ORDER_DOWNLOAD_URL": order_download_url or "",
    }
    return await send_notification_email(
        driver["email"],
        subject,
        html_content,
        sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL") or None,
        template_key=TEMPLATE_KEY_DRIVER_ASSIGNED,
        template_params=params,
    )


async def send_driver_cancellation_to_admins(booking: dict, driver: dict, reason: str) -> int:
    sent = await send_admin_booking_alert(
        booking,
        "driver_cancellation",
        reason=reason,
        actor_name=driver.get("name"),
    )
    return 1 if sent else 0


async def send_public_booking_confirmation(booking: dict) -> bool:
    client_email = booking.get("client_email")
    if not client_email:
        return False
    price = booking.get("estimated_price")
    amount_label = f"{float(price):.2f} €" if price is not None else "À confirmer"
    payment_method = normalize_payment_method_code(booking.get("payment_method"))
    deposit_label = f"{float(price) * 0.20:.2f} €" if price is not None else "20 % du montant"
    if payment_method in {"cash", "tpe"}:
        payment_label = (
            f"Acompte de 20 % requis ({deposit_label}). "
            f"Solde à régler {'en espèces' if payment_method == 'cash' else 'par TPE'} au chauffeur."
        )
    elif payment_method == "invoice":
        payment_label = "Paiement sur facture. Aucun acompte en ligne n’est demandé."
    elif payment_method == "cb":
        payment_label = "Paiement intégral par carte bancaire à finaliser sur la page de confirmation."
    else:
        payment_label = (
            "Choisissez sur la page de confirmation : espèces ou TPE avec acompte de 20 %, "
            "carte bancaire ou paiement sur facture."
        )
    body_html = f"""
<p style="margin:0 0 12px 0;">Bonjour <strong>{html_escape(str(booking.get('client_name') or ''))}</strong>,</p>
<p style="margin:0 0 12px 0;">Votre réservation Econnect VTC est confirmée.</p>
<p style="margin:0 0 12px 0;color:#D4AF37;">{html_escape(payment_label)}</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
  <tr><td style="padding:6px 0;color:#A1A1AA;">Référence</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(booking_short_reference(booking.get('id')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Date</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_date')))} à {html_escape(str(booking.get('pickup_time')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Trajet</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_address')))} → {html_escape(str(booking.get('dropoff_address')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Prix fixe</td><td style="padding:6px 0;color:#D4AF37;">{html_escape(amount_label)}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Vol / train</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('flight_number') or booking.get('train_number') or '-'))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Valises</td><td style="padding:6px 0;color:#FAFAFA;">{int(booking.get('luggage_count') or 0)}</td></tr>
</table>
<p style="margin:0;color:#A1A1AA;">Notre équipe vous contactera si une précision est nécessaire.</p>
"""
    return await send_notification_email(
        client_email,
        f"Réservation enregistrée #{booking_short_reference(booking.get('id'))} - Econnect VTC",
        build_email_html(
            title="Réservation enregistrée",
            body_html=body_html,
            cta_label="Voir ma confirmation",
            cta_url=f"{FRONTEND_URL}/fr/booking/confirmation?booking_id={booking.get('id')}",
        ),
        template_key=TEMPLATE_KEY_BOOKING_CREATED,
        template_params={
            "CLIENT_NAME": booking.get("client_name"),
            "BOOKING_ID": booking_short_reference(booking.get("id")),
            "BOOKING_REFERENCE": booking_short_reference(booking.get("id")),
            "PICKUP_DATE": booking.get("pickup_date"),
            "PICKUP_TIME": booking.get("pickup_time"),
            "PICKUP_ADDRESS": booking.get("pickup_address"),
            "DROPOFF_ADDRESS": booking.get("dropoff_address"),
            "DISTANCE_KM": booking.get("distance_km"),
            "AMOUNT": amount_label,
            "PAYMENT_MODE": get_payment_method_label(payment_method) if payment_method else "À choisir",
            "DEPOSIT": deposit_label if payment_method in {"cash", "tpe"} else "",
            "PAYMENT_INSTRUCTIONS": payment_label,
            "FLIGHT_NUMBER": booking.get("flight_number") or "",
            "TRAIN_NUMBER": booking.get("train_number") or "",
            "LUGGAGE_COUNT": booking.get("luggage_count") or 0,
            "BOOKING_URL": f"{FRONTEND_URL}/fr/booking/confirmation?booking_id={booking.get('id')}",
        },
    )


async def send_booking_confirmation_to_client(booking: dict):
    attachments = []
    terms_params = {}
    terms_html = ""
    accepted_amount_label = None
    if booking.get("terms_accepted") is True:
        version = booking.get("terms_version")
        if not version or not booking.get("terms_accepted_at"):
            raise ValueError("Accepted booking terms evidence is incomplete or unavailable")
        try:
            terms_pdf = await _saved_booking_terms_pdf(version)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            raise ValueError("Accepted booking terms evidence is incomplete or unavailable") from exc
        settings = await get_commission_settings()
        quote_pdf, _ = await generate_and_store_document(booking, settings, "quote")
        attachments = [
            (f"devis-{booking_short_reference(booking.get('id'))}.pdf", quote_pdf),
            (f"cgv-{version}.pdf", terms_pdf),
        ]
        terms_url = f"{os.environ.get('BACKEND_URL', FRONTEND_URL).rstrip('/')}/api/booking-terms/{version}/pdf"
        def recap_amount(field: str) -> Optional[float]:
            value = booking.get(field)
            if value is None:
                return None
            try:
                amount = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid booking confirmation amount: {field}") from exc
            if isinstance(value, bool) or not math.isfinite(amount) or amount < 0:
                raise ValueError(f"Invalid booking confirmation amount: {field}")
            return round_amount(amount)

        def recap_label(amount: Optional[float]) -> str:
            return f"{amount:.2f} €" if amount is not None else "Montant indisponible"

        total_amount = recap_amount("estimated_price")
        recorded_paid_amount = recap_amount("paid_amount")
        remaining_amount = (
            round_amount(max(total_amount - recorded_paid_amount, 0.0))
            if total_amount is not None and recorded_paid_amount is not None else None
        )
        accepted_amount_label = recap_label(recorded_paid_amount)
        cancellation_summary = (
            "Vous pouvez transmettre une demande d'annulation depuis votre espace client. "
            "Elle est examinée par le professionnel ; son envoi ne déclenche pas automatiquement "
            "un remboursement. Consultez les conditions acceptées et contactez le professionnel "
            "pour les modalités applicables, sans préjudice de vos droits légaux."
        )
        terms_params = {
            "CGV_VERSION": version, "CGV_URL": terms_url,
            "TOTAL_AMOUNT": recap_label(total_amount),
            "PAID_AMOUNT": accepted_amount_label,
            "REMAINING_BALANCE": recap_label(remaining_amount),
            "CANCELLATION_SUMMARY": cancellation_summary,
        }
        terms_html = (
            f'<p>Montant total : {terms_params["TOTAL_AMOUNT"]}<br>'
            f'Montant payé : {terms_params["PAID_AMOUNT"]}<br>'
            f'Solde restant : {terms_params["REMAINING_BALANCE"]}</p>'
            f'<p>{html_escape(cancellation_summary)}</p>'
            f'<p>Les conditions générales de vente et de transport acceptées '
            f'(version {html_escape(version)}) sont jointes en PDF, avec votre devis. '
            f'<a href="{html_escape(terms_url, quote=True)}">Télécharger cette version des CGV</a>.</p>'
        )
    if accepted_amount_label is not None:
        amount_label = accepted_amount_label
    else:
        paid_amount = booking.get("paid_amount") if booking.get("paid_amount") is not None else booking.get("estimated_price")
        amount_label = f"{float(paid_amount):.2f} €" if paid_amount is not None else "Montant indisponible"
    currency = (booking.get("paid_currency") or "EUR").upper()
    subject = f"✅ Confirmation de réservation #{booking_short_reference(booking.get('id'))} - Econnect VTC"

    body_html = f"""
<p style="margin: 0 0 12px 0;">Votre paiement a bien été confirmé. Merci pour votre réservation.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Numéro</td><td style="padding: 6px 0; color: #FAFAFA;">{html_escape(booking_short_reference(booking.get('id')))}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Date</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_date')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Heure</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_time')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Départ</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_address')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Arrivée</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('dropoff_address')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Montant payé</td><td style="padding: 6px 0; color: #FAFAFA;">{amount_label} ({currency})</td></tr>
</table>
"""

    body_html += terms_html
    html_content = build_email_html(
        title="Réservation confirmée",
        body_html=body_html,
        cta_label="Voir mes réservations",
        cta_url=f"{FRONTEND_URL}/fr/client/bookings"
    )
    await send_notification_email(
        booking["client_email"],
        subject,
        html_content,
        template_key=TEMPLATE_KEY_PAYMENT_CONFIRMED,
        attachments=attachments,
        template_params={
            "CLIENT_NAME": booking.get("client_name", "Client"),
            "BOOKING_ID": booking_short_reference(booking.get("id")),
            "BOOKING_REFERENCE": booking_short_reference(booking.get("id")),
            "PICKUP_DATE": booking.get("pickup_date"),
            "PICKUP_TIME": booking.get("pickup_time"),
            "PICKUP_ADDRESS": booking.get("pickup_address"),
            "DROPOFF_ADDRESS": booking.get("dropoff_address"),
            "AMOUNT": amount_label,
            "CURRENCY": currency,
            "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
            **terms_params,
        },
    )


async def send_quote_available_to_client(booking: dict):
    booking_id = booking.get("id")
    client_email = booking.get("client_email")
    if not booking_id or not client_email or booking.get("quote_email_sent_at"):
        return False

    try:
        existing_flag = await db.bookings.find_one(
            {"id": booking_id}, {"_id": 0, "quote_email_sent_at": 1}
        )
        if existing_flag and existing_flag.get("quote_email_sent_at"):
            return False

        settings = await get_commission_settings()
        pdf_bytes, _ = await generate_and_store_document(booking, settings, "quote")
        amount_raw = booking.get("estimated_price")
        try:
            amount_label = f"{float(amount_raw):.2f} €" if amount_raw is not None else "À définir"
        except (TypeError, ValueError):
            amount_label = "À définir"

        safe_booking_id = html_escape(booking_short_reference(booking_id))
        safe_pickup_date = html_escape(str(booking.get("pickup_date", "")))
        safe_pickup_time = html_escape(str(booking.get("pickup_time", "")))
        safe_pickup_address = html_escape(str(booking.get("pickup_address", "")))
        safe_dropoff_address = html_escape(str(booking.get("dropoff_address", "")))
        safe_amount = html_escape(amount_label)
        booking_url = f"{FRONTEND_URL}/fr/client/bookings"

        body_html = f"""
<p style="margin: 0 0 12px 0;">Votre devis est prêt. Veuillez le consulter en pièce jointe et l'accepter depuis votre espace client.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Numéro</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_booking_id}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Date</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_date}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Heure</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_time}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Départ</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_address}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Arrivée</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_dropoff_address}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Montant</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_amount}</td></tr>
</table>
"""
        html_content = build_email_html(
            title="Votre devis Econnect VTC",
            body_html=body_html,
            cta_label="Voir mes réservations",
            cta_url=booking_url,
        )
        sent = await send_notification_email(
            client_email,
            f"📄 Votre devis Econnect VTC #{booking_short_reference(booking_id)}",
            html_content,
            attachment_bytes=pdf_bytes,
            attachment_filename=f"devis-{booking_short_reference(booking_id)}.pdf",
            template_key=TEMPLATE_KEY_QUOTE_AVAILABLE,
            template_params={
                "CLIENT_NAME": booking.get("client_name", "Client"),
                "BOOKING_ID": booking_short_reference(booking_id),
                "BOOKING_REFERENCE": booking_short_reference(booking_id),
                "PICKUP_DATE": booking.get("pickup_date"),
                "PICKUP_TIME": booking.get("pickup_time"),
                "PICKUP_ADDRESS": booking.get("pickup_address"),
                "DROPOFF_ADDRESS": booking.get("dropoff_address"),
                "AMOUNT": amount_label,
                "BOOKING_URL": booking_url,
            },
        )
        if sent:
            await db.bookings.update_one(
                {"id": booking_id, "quote_email_sent_at": {"$exists": False}},
                {"$set": {"quote_email_sent_at": datetime.now(timezone.utc)}},
            )
        return sent
    except Exception as exc:
        logger.error("Failed to send quote email for booking %s: %s", booking_id, exc)
        return False


async def send_booking_completed_to_client(booking: dict):
    booking_id = booking.get("id")
    client_email = booking.get("client_email")
    if not booking_id or not client_email or booking.get("completed_email_sent_at"):
        return False

    try:
        existing_flag = await db.bookings.find_one(
            {"id": booking_id}, {"_id": 0, "completed_email_sent_at": 1}
        )
        if existing_flag and existing_flag.get("completed_email_sent_at"):
            return False

        safe_booking_id = html_escape(booking_short_reference(booking_id))
        safe_pickup_date = html_escape(str(booking.get("pickup_date", "")))
        safe_pickup_time = html_escape(str(booking.get("pickup_time", "")))
        safe_pickup_address = html_escape(str(booking.get("pickup_address", "")))
        safe_dropoff_address = html_escape(str(booking.get("dropoff_address", "")))
        booking_url = f"{FRONTEND_URL}/fr/client/bookings"
        body_html = f"""
<p style="margin: 0 0 12px 0;">Merci d'avoir voyagé avec Econnect VTC. Votre course est terminée ; nous espérons que votre trajet s'est bien passé. Votre facture vous sera envoyée dans un email séparé. À très bientôt !</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Numéro</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_booking_id}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Date</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_date}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Heure</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_time}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Départ</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_address}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Arrivée</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_dropoff_address}</td></tr>
</table>
"""
        html_content = build_email_html(
            title="Merci d'avoir voyagé avec Econnect VTC",
            body_html=body_html,
            cta_label="Voir mes réservations",
            cta_url=booking_url,
        )
        sent = await send_notification_email(
            client_email,
            f"Merci d'avoir voyagé avec Econnect VTC – course #{booking_short_reference(booking_id)}",
            html_content,
            sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL") or None,
            template_key=TEMPLATE_KEY_BOOKING_COMPLETED,
            template_params={
                "CLIENT_NAME": booking.get("client_name", "Client"),
                "BOOKING_ID": booking_short_reference(booking_id),
                "BOOKING_REFERENCE": booking_short_reference(booking_id),
                "PICKUP_DATE": booking.get("pickup_date"),
                "PICKUP_TIME": booking.get("pickup_time"),
                "PICKUP_ADDRESS": booking.get("pickup_address"),
                "DROPOFF_ADDRESS": booking.get("dropoff_address"),
                "BOOKING_URL": booking_url,
            },
        )
        if sent:
            await db.bookings.update_one(
                {"id": booking_id, "completed_email_sent_at": {"$exists": False}},
                {"$set": {"completed_email_sent_at": datetime.now(timezone.utc)}},
            )
        return sent
    except Exception as exc:
        logger.error("Failed to send completion email for booking %s: %s", booking_id, exc)
        return False


async def notify_client_booking_completed(booking: dict):
    try:
        await send_booking_completed_to_client(booking)
    except Exception as exc:
        logger.error("Failed to send completion email for booking %s: %s", booking.get("id"), exc)
    try:
        await send_invoice_to_client(booking)
    except Exception as exc:
        logger.error("Failed to send invoice email for booking %s: %s", booking.get("id"), exc)


async def notify_booking_completed(booking: dict):
    for notifier in (notify_client_booking_completed, send_driver_documents):
        try:
            await notifier(booking)
        except Exception as exc:
            logger.error("Failed to send completion notifications for booking %s (%s)", booking.get("id"), exc.__class__.__name__)


async def send_driver_documents(booking: dict):
    booking_id = booking.get("id")
    driver_id = booking.get("driver_id")
    if not booking_id or not driver_id or booking.get("fulfilled_by_admin") or booking.get("driver_documents_email_sent_at"):
        return False

    claim_token = None
    flag = "driver_documents_email_sent_at"
    try:
        existing = await db.bookings.find_one(
            {"id": booking_id}, {"_id": 0, "driver_documents_email_sent_at": 1}
        )
        if existing and existing.get("driver_documents_email_sent_at"):
            return False
        driver = await db.users.find_one({"id": driver_id, "role": build_driver_role_query()})
        if not driver or not driver.get("email"):
            return False
        claim_token = await claim_booking_email(booking_id, driver_id, flag, None)
        if not claim_token:
            return False

        settings = await get_commission_settings()
        breakdown = compute_financial_breakdown(
            booking["estimated_price"],
            settings["commission_rate"],
            get_client_tva_rate_for_booking(booking),
            settings["tva_commission_rate"],
            booking.get("commission_override"),
            bool(booking.get("fulfilled_by_admin")),
        )
        reference = booking_short_reference(booking_id)
        documents = (
            ("driver", "facture-chauffeur", "Facture chauffeur"),
            ("commission", "facture-commission", "Facture de commission"),
            ("activity", "releve-activite", "Relevé d'activité"),
        )
        attachments = []
        for document_type, filename, _ in documents:
            pdf_bytes, _ = await generate_and_store_document(booking, settings, document_type)
            attachments.append((f"{filename}-{reference}.pdf", pdf_bytes))
        params = {
            "DRIVER_NAME": driver.get("name") or "-",
            "BOOKING_ID": reference,
            "BOOKING_REFERENCE": reference,
            "PICKUP_DATE": booking.get("pickup_date") or "-",
            "PICKUP_TIME": booking.get("pickup_time") or "-",
            "PICKUP_ADDRESS": booking.get("pickup_address") or "-",
            "DROPOFF_ADDRESS": booking.get("dropoff_address") or "-",
            "AMOUNT": f"{breakdown['driver_earning']:.2f} €",
            "DASHBOARD_URL": f"{FRONTEND_URL}/fr/driver",
        }
        document_list = "".join(f"<li>{label}</li>" for _, _, label in documents)
        details = "".join(
            f"<tr><td>{label}</td><td>{html_escape(str(params[key]))}</td></tr>"
            for label, key in (
                ("Référence", "BOOKING_REFERENCE"), ("Date", "PICKUP_DATE"),
                ("Heure", "PICKUP_TIME"), ("Départ", "PICKUP_ADDRESS"),
                ("Arrivée", "DROPOFF_ADDRESS"), ("Montant versé", "AMOUNT"),
            )
        )
        html_content = build_email_html(
            title="Vos documents de course",
            body_html=f"<p>Bonjour {html_escape(str(params['DRIVER_NAME']))},</p>"
                      f"<p>Veuillez trouver vos documents PDF en pièce jointe :</p><ul>{document_list}</ul>"
                      f"<table>{details}</table>",
            cta_label="Voir mon espace chauffeur",
            cta_url=params["DASHBOARD_URL"],
        )
        sent = await send_notification_email(
            driver["email"],
            f"📎 Vos documents – course #{reference}",
            html_content,
            attachments=attachments,
            template_key=TEMPLATE_KEY_DRIVER_DOCUMENTS,
            template_params=params,
        )
        if sent:
            await db.bookings.update_one(
                {"id": booking_id, "driver_documents_email_sent_at": {"$exists": False},
                 f"{flag}_pending.token": claim_token},
                {"$set": {"driver_documents_email_sent_at": datetime.now(timezone.utc)}},
            )
        return sent
    except Exception as exc:
        logger.error("Failed to send driver documents for booking %s (%s)", booking_id, exc.__class__.__name__)
        return False
    finally:
        await release_booking_email(booking_id, flag, claim_token)


async def send_invoice_to_client(booking: dict):
    booking_id = booking.get("id")
    client_email = booking.get("client_email")
    if not booking_id or not client_email:
        return False

    if booking.get("invoice_email_sent_at"):
        return False

    try:
        existing_flag = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "invoice_email_sent_at": 1})
        if existing_flag and existing_flag.get("invoice_email_sent_at"):
            return False

        settings = await get_commission_settings()
        pdf_bytes, _ = await generate_and_store_document(booking, settings, "invoice")

        amount_raw = booking.get("paid_amount") if booking.get("paid_amount") is not None else booking.get("estimated_price")
        try:
            amount_ttc = round_amount(float(amount_raw)) if amount_raw is not None else 0.0
        except (TypeError, ValueError):
            amount_ttc = 0.0

        safe_booking_id = html_escape(booking_short_reference(booking_id))
        safe_pickup_date = html_escape(str(booking.get("pickup_date", "")))
        safe_pickup_time = html_escape(str(booking.get("pickup_time", "")))
        safe_pickup_address = html_escape(str(booking.get("pickup_address", "")))
        safe_dropoff_address = html_escape(str(booking.get("dropoff_address", "")))

        body_html = f"""
<p style="margin: 0 0 12px 0;">Veuillez trouver votre facture en pièce jointe.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Numéro</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_booking_id}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Date</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_date}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Heure</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_time}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Départ</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_pickup_address}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Arrivée</td><td style="padding: 6px 0; color: #FAFAFA;">{safe_dropoff_address}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Montant TTC</td><td style="padding: 6px 0; color: #FAFAFA;">{amount_ttc:.2f} €</td></tr>
</table>
"""

        html_content = build_email_html(
            title="Votre facture Econnect VTC",
            body_html=body_html,
            cta_label="Voir mes réservations",
            cta_url=f"{FRONTEND_URL}/fr/client/bookings",
        )

        sent = await send_notification_email(
            client_email,
            f"📄 Votre facture Econnect VTC #{booking_short_reference(booking_id)}",
            html_content,
            attachment_bytes=pdf_bytes,
            attachment_filename=f"facture-{booking_short_reference(booking_id)}.pdf",
            template_key=TEMPLATE_KEY_INVOICE,
            template_params={
                "CLIENT_NAME": booking.get("client_name", "Client"),
                "BOOKING_ID": booking_short_reference(booking_id),
                "BOOKING_REFERENCE": booking_short_reference(booking_id),
                "PICKUP_DATE": booking.get("pickup_date"),
                "PICKUP_TIME": booking.get("pickup_time"),
                "PICKUP_ADDRESS": booking.get("pickup_address"),
                "DROPOFF_ADDRESS": booking.get("dropoff_address"),
                "AMOUNT": f"{amount_ttc:.2f} €",
                "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
            },
        )
        if sent:
            await db.bookings.update_one(
                {"id": booking_id, "invoice_email_sent_at": {"$exists": False}},
                {"$set": {"invoice_email_sent_at": datetime.now(timezone.utc)}},
            )
        return sent
    except Exception as exc:
        logger.error(f"Failed to send invoice email for booking {booking_id}: {exc}")
        return False


async def send_refund_confirmation_to_client(booking: dict, refund_trace: dict):
    if not booking.get("client_email"):
        return

    booking_reference = booking_short_reference(booking.get("id"))
    refund_amount = refund_trace.get("refund_amount")
    refund_currency = (refund_trace.get("refund_currency") or booking.get("paid_currency") or "EUR").upper()
    amount_label = f"{float(refund_amount):.2f} {refund_currency}" if refund_amount is not None else "Montant indisponible"
    subject = f"💸 Remboursement effectué - Réservation #{booking_reference} - Econnect VTC"
    stripe_refund_row = ""
    if refund_trace.get("stripe_refund_id"):
        stripe_refund_row = (
            "<tr><td style='padding: 6px 0; color: #A1A1AA;'>Référence Stripe</td>"
            f"<td style='padding: 6px 0; color: #FAFAFA;'>{refund_trace.get('stripe_refund_id')}</td></tr>"
        )

    body_html = f"""
<p style="margin: 0 0 12px 0;">Votre réservation a été annulée et votre remboursement Stripe a bien été déclenché.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size: 14px; margin-bottom: 16px;">
  <tr><td style="padding: 6px 0; color: #A1A1AA; width: 40%;">Numéro</td><td style="padding: 6px 0; color: #FAFAFA;">{html_escape(booking_reference)}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Date</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_date')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Heure</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_time')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Départ</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('pickup_address')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Arrivée</td><td style="padding: 6px 0; color: #FAFAFA;">{booking.get('dropoff_address')}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Montant remboursé</td><td style="padding: 6px 0; color: #FAFAFA;">{amount_label}</td></tr>
  <tr><td style="padding: 6px 0; color: #A1A1AA;">Statut</td><td style="padding: 6px 0; color: #FAFAFA;">{refund_trace.get('refund_status') or 'pending'}</td></tr>
  {stripe_refund_row}
</table>
"""

    html_content = build_email_html(
        title="Remboursement effectué",
        body_html=body_html,
        cta_label="Voir mes réservations",
        cta_url=f"{FRONTEND_URL}/fr/client/bookings"
    )
    await send_notification_email(
        booking["client_email"],
        subject,
        html_content,
        template_key=TEMPLATE_KEY_CANCELLATION,
        template_params={
            "CLIENT_NAME": booking.get("client_name", "Client"),
            "BOOKING_ID": booking_reference,
            "BOOKING_REFERENCE": booking_reference,
            "PICKUP_DATE": booking.get("pickup_date"),
            "PICKUP_TIME": booking.get("pickup_time"),
            "PICKUP_ADDRESS": booking.get("pickup_address"),
            "DROPOFF_ADDRESS": booking.get("dropoff_address"),
            "AMOUNT": amount_label,
            "REFUND_STATUS": refund_trace.get("refund_status") or "pending",
            "REFUND_CURRENCY": refund_currency,
            "STRIPE_REFUND_ID": refund_trace.get("stripe_refund_id"),
            "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
        },
    )


async def send_cancellation_confirmation_to_client(booking: dict, reason: str = None, refund_trace: dict = None) -> bool:
    client_email = booking.get("client_email")
    if not client_email:
        return False
    reference = booking_short_reference(booking.get("id"))
    refund_status = (refund_trace or {}).get("refund_status") or "not_required"
    refund_amount = (refund_trace or {}).get("refund_amount")
    amount_label = (
        f"{float(refund_amount):.2f} {(refund_trace or {}).get('refund_currency', 'EUR').upper()}"
        if refund_amount is not None
        else "Sans remboursement Stripe"
    )
    body_html = f"""
<p style="margin:0 0 12px 0;">Votre course <strong>#{html_escape(reference)}</strong> a été annulée.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
  <tr><td style="padding:6px 0;color:#A1A1AA;width:40%;">Date</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_date', '')))} à {html_escape(str(booking.get('pickup_time', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Départ</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Arrivée</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('dropoff_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Remboursement</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(amount_label)} ({html_escape(str(refund_status))})</td></tr>
</table>
{f"<p style='margin:0 0 12px 0;'>Motif : {html_escape(reason)}</p>" if reason else ""}
"""
    html_content = build_email_html(
        title="Course annulée",
        body_html=body_html,
        cta_label="Voir mes réservations",
        cta_url=f"{FRONTEND_URL}/fr/client/bookings",
    )
    return await send_notification_email(
        client_email,
        f"Course annulée - Réservation #{reference} - Econnect VTC",
        html_content,
        template_key=TEMPLATE_KEY_CANCELLATION,
        template_params={
            "CLIENT_NAME": booking.get("client_name", "Client"),
            "BOOKING_ID": reference,
            "BOOKING_REFERENCE": reference,
            "PICKUP_DATE": booking.get("pickup_date"),
            "PICKUP_TIME": booking.get("pickup_time"),
            "PICKUP_ADDRESS": booking.get("pickup_address"),
            "DROPOFF_ADDRESS": booking.get("dropoff_address"),
            "AMOUNT": amount_label,
            "REFUND_STATUS": str(refund_status),
            "REFUND_CURRENCY": (refund_trace or {}).get("refund_currency") or "EUR",
            "STRIPE_REFUND_ID": (refund_trace or {}).get("stripe_refund_id"),
            "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
        },
    )


async def send_cancellation_confirmation_to_driver(booking: dict, reason: str = None) -> bool:
    driver_id = booking.get("driver_id")
    if not driver_id:
        return False
    driver = await db.users.find_one({
        "id": driver_id,
        "$or": [{"role": "driver"}, {"role": "chauffeur"}],
    })
    if not driver:
        driver = await db.users.find_one({"id": driver_id})
    if not driver or not driver.get("email"):
        return False
    reference = booking_short_reference(booking.get("id"))
    body_html = f"""
<p style="margin:0 0 12px 0;">La course <strong>#{html_escape(reference)}</strong> qui vous était assignée vient d'être annulée.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
  <tr><td style="padding:6px 0;color:#A1A1AA;width:40%;">Date</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_date', '')))} à {html_escape(str(booking.get('pickup_time', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Départ</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Arrivée</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('dropoff_address', '')))}</td></tr>
</table>
{f"<p style='margin:0 0 12px 0;'>Motif : {html_escape(reason)}</p>" if reason else ""}
"""
    html_content = build_email_html(
        title="Course annulée",
        body_html=body_html,
        cta_label="Voir mon espace chauffeur",
        cta_url=f"{FRONTEND_URL}/fr/driver",
    )
    return await send_notification_email(
        driver["email"],
        f"Course annulée - Réservation #{reference}",
        html_content,
        sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL") or None,
        template_key=TEMPLATE_KEY_CANCELLATION_DRIVER,
        template_params={
            "CLIENT_NAME": booking.get("driver_name") or driver.get("name") or "Chauffeur",
            "BOOKING_ID": reference,
            "BOOKING_REFERENCE": reference,
            "PICKUP_DATE": booking.get("pickup_date"),
            "PICKUP_TIME": booking.get("pickup_time"),
            "PICKUP_ADDRESS": booking.get("pickup_address"),
            "DROPOFF_ADDRESS": booking.get("dropoff_address"),
            "AMOUNT": "Course annulée",
            "REFUND_STATUS": "cancelled",
            "REFUND_CURRENCY": "EUR",
            "STRIPE_REFUND_ID": None,
            "BOOKING_URL": f"{FRONTEND_URL}/fr/driver",
        },
    )


async def send_reassignment_notice_to_client(booking: dict, reason: str = None) -> bool:
    client_email = booking.get("client_email")
    if not client_email:
        return False
    reference = booking_short_reference(booking.get("id"))
    body_html = f"""
<p style="margin:0 0 12px 0;">Le chauffeur précédemment affecté à la course <strong>#{html_escape(reference)}</strong> ne peut plus assurer cette course.</p>
<p style="margin:0 0 12px 0;">Notre équipe va affecter un nouveau chauffeur. Votre réservation reste confirmée.</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
  <tr><td style="padding:6px 0;color:#A1A1AA;width:40%;">Date</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_date', '')))} à {html_escape(str(booking.get('pickup_time', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Départ</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Arrivée</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('dropoff_address', '')))}</td></tr>
</table>
{f"<p style='margin:0 0 12px 0;'>Motif chauffeur : {html_escape(reason)}</p>" if reason else ""}
"""
    html_content = build_email_html(
        title="Chauffeur à remplacer",
        body_html=body_html,
        cta_label="Suivre ma réservation",
        cta_url=f"{FRONTEND_URL}/fr/client/bookings",
    )
    return await send_notification_email(
        client_email,
        f"Chauffeur indisponible - Réservation #{reference}",
        html_content,
        sender_email=os.environ.get("BREVO_RESERVATION_SENDER_EMAIL") or None,
    )

# ==================== AUTH ROUTES ====================

from fastapi import HTTPException
# Validate password strength
@api_router.post("/auth/register")
async def register(user: UserCreate):
    VALID_ROLES = {"client", "chauffeur"}
    if user.role not in VALID_ROLES:
        raise HTTPException(
            status_code=400,
            detail="Le rôle doit être 'client' ou 'chauffeur'"
        )

    vehicle_model = (user.vehicle_model or "").strip()
    vehicle_plate = (user.vehicle_plate or "").strip()
    if user.role == "chauffeur" and (not vehicle_model or not vehicle_plate):
        raise HTTPException(
            status_code=400,
            detail="Le modèle du véhicule et son numéro d'immatriculation sont obligatoires pour les chauffeurs",
        )

    password_error = validate_password_strength(user.password)
    if password_error:
        raise HTTPException(
            status_code=400,
            detail=password_error
        )

    email = user.email.strip().lower()

    existing = await db.users.find_one({"email": email})
    if existing:
        raise HTTPException(status_code=400, detail="Email déjà utilisé")

    # Map registration roles to internal stored roles
    ROLE_MAP = {"client": "client", "chauffeur": "driver"}
    stored_role = ROLE_MAP[user.role]

    user_id = str(uuid.uuid4())
    user_doc = {
        "id": user_id,
        "email": email,
        "name": user.name.strip(),
        "phone": user.phone.strip() if user.phone else None,
        "password_hash": hash_password(user.password),
        "role": stored_role,
        **(
            {"vehicle_model": vehicle_model, "vehicle_plate": vehicle_plate, "is_available": True}
            if stored_role == "driver"
            else {}
        ),
        "email_verified": False,
        "created_at": datetime.now(timezone.utc),
    }

    await db.users.insert_one(user_doc)
    activation_email_sent = await _create_and_send_activation_token(user_id, user_doc["email"], user_doc["name"])

    return {
        "message": (
            "Compte créé. Veuillez consulter votre email pour activer votre compte."
            if activation_email_sent
            else "Compte créé, mais l'email d'activation n'a pas pu être envoyé pour le moment."
        ),
        "email": user_doc["email"],
        "activation_email_sent": activation_email_sent,
    }

@api_router.post("/auth/login")
async def login(credentials: UserLogin, response: Response):
    user = await db.users.find_one({"email": credentials.email.lower()})
    if not user:
        raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect")

    if not verify_password(credentials.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect")

    # Block login for accounts with unverified email (admins and drivers seeded by admin are exempt)
    if user.get("role") == "client" and not user.get("email_verified", False):
        raise HTTPException(
            status_code=403,
            detail=(
                "Votre adresse email n'a pas encore été vérifiée. "
                "Veuillez consulter votre boîte de réception et cliquer sur le lien d'activation."
            ),
        )

    access_token = create_access_token(user["id"], user["email"], user["role"])
    refresh_token = create_refresh_token(user["id"])

    response.set_cookie(key="access_token", value=access_token, httponly=True, secure=False, samesite="lax", max_age=86400, path="/")
    response.set_cookie(key="refresh_token", value=refresh_token, httponly=True, secure=False, samesite="lax", max_age=604800, path="/")

    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "phone": user.get("phone"),
        "role": user["role"]
    }

@api_router.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie(key="access_token", path="/")
    response.delete_cookie(key="refresh_token", path="/")
    return {"message": "Déconnecté avec succès"}

@api_router.get("/auth/me")
async def get_me(request: Request):
    user = await get_current_user(request)
    return user

@api_router.post("/auth/forgot-password")
async def forgot_password(data: PasswordResetRequest):
    """Request a password reset. Always returns success to avoid email enumeration."""
    user = await db.users.find_one({"email": data.email.lower()})
    if user:
        # Invalidate existing unused tokens for this user
        await db.password_reset_tokens.update_many(
            {"user_id": user["id"], "used": False},
            {"$set": {"used": True}}
        )

        raw_token = secrets.token_urlsafe(32)
        # Store a SHA-256 hash as a fast lookup key (sufficient for high-entropy random tokens)
        token_lookup_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        token_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        await db.password_reset_tokens.insert_one({
            "id": token_id,
            "user_id": user["id"],
            "token_hash": token_lookup_hash,
            "expires_at": now + timedelta(hours=24),
            "used": False,
            "created_at": now
        })

        frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000")
        reset_link = f"{frontend_url}/reset-password?token={raw_token}"

        reset_body = """
<p style="margin: 0 0 16px 0;">Bonjour,</p>
<p style="margin: 0 0 16px 0;">Vous avez demandé la réinitialisation de votre mot de passe Econnect VTC.</p>
<p style="margin: 0 0 24px 0;">Cliquez sur le bouton ci-dessous pour créer un nouveau mot de passe :</p>
<p style="margin: 24px 0 8px 0; color: #A1A1AA; font-size: 13px;">
  Ce lien est valide pendant <strong style="color: #FAFAFA;">24 heures</strong>.
</p>
<p style="margin: 0; color: #A1A1AA; font-size: 13px;">
  Si vous n'avez pas demandé cette réinitialisation, ignorez cet email.
</p>
"""
        html_content = build_email_html(
            title="Réinitialisation de votre mot de passe",
            body_html=reset_body,
            cta_label="Réinitialiser mon mot de passe",
            cta_url=reset_link,
        )
        await send_notification_email(
            user["email"],
            "Réinitialisation de votre mot de passe - Econnect VTC",
            html_content,
            template_key=TEMPLATE_KEY_PASSWORD_RESET,
            template_params={
                "CLIENT_NAME": user.get("name", "Client"),
                "RESET_URL": reset_link,
                "RESET_EXPIRY_HOURS": 24,
            },
        )
        logger.info(f"Password reset token generated for user {user['id']}")

    return {"message": "Si cet email existe, un lien de réinitialisation a été envoyé."}

def _hash_reset_token(token: str) -> str:
    """Return the SHA-256 hex digest of a raw reset token for indexed lookup."""
    return hashlib.sha256(token.encode()).hexdigest()

async def _find_reset_token_record(token: str) -> Optional[dict]:
    """Return the unexpired, unused token document for *token*, or None."""
    lookup_hash = _hash_reset_token(token)
    record = await db.password_reset_tokens.find_one(
        {"token_hash": lookup_hash, "used": False}
    )
    if record is None:
        return None
    expires_at = record["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) >= expires_at:
        return None
    return record

@api_router.get("/auth/verify-reset-token/{token}")
async def verify_reset_token(token: str):
    """Check whether a password-reset token is still valid (does not consume it)."""
    record = await _find_reset_token_record(token)
    if record is None:
        raise HTTPException(status_code=400, detail="Token invalide ou expiré")
    return {"valid": True}

@api_router.post("/auth/reset-password")
async def reset_password(data: PasswordResetConfirm):
    """Reset the user password using a valid token."""
    pwd_error = validate_password_strength(data.new_password)
    if pwd_error:
        raise HTTPException(status_code=400, detail=pwd_error)

    record = await _find_reset_token_record(data.token)
    if record is None:
        raise HTTPException(status_code=400, detail="Token invalide ou expiré")

    new_hash = hash_password(data.new_password)
    await db.users.update_one(
        {"id": record["user_id"]},
        {"$set": {"password_hash": new_hash}}
    )
    await db.password_reset_tokens.update_one(
        {"id": record["id"]},
        {"$set": {"used": True}}
    )
    logger.info(f"Password reset successful for user {record['user_id']}")
    return {"message": "Mot de passe réinitialisé avec succès"}

# ==================== EMAIL VERIFICATION HELPERS ====================

_ACTIVATION_TOKEN_TTL_HOURS = 24
_RESEND_COOLDOWN_MINUTES = 5

def _hash_verification_token(token: str) -> str:
    """Return the SHA-256 hex digest of a raw activation token."""
    return hashlib.sha256(token.encode()).hexdigest()

async def _find_verification_token_record(token: str) -> Optional[dict]:
    """Return the unexpired, unused activation token document or None."""
    lookup_hash = _hash_verification_token(token)
    record = await db.email_verification_tokens.find_one(
        {"token_hash": lookup_hash, "used": False}
    )
    if record is None:
        return None
    expires_at = record["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) >= expires_at:
        return None
    return record

async def _create_and_send_activation_token(user_id: str, user_email: str, user_name: str) -> bool:
    """Generate an activation token, store its hash, and send the activation email."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_verification_token(raw_token)
    activation_code = f"{secrets.randbelow(1_000_000):06d}"
    now = datetime.now(timezone.utc)
    await db.email_verification_tokens.insert_one({
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "token_hash": token_hash,
        "code_hash": _hash_verification_token(activation_code),
        "expires_at": now + timedelta(hours=_ACTIVATION_TOKEN_TTL_HOURS),
        "used": False,
        "created_at": now,
    })

    activation_link = f"{FRONTEND_URL}/fr/activate-email?token={raw_token}"
    body_html = f"""
<p style="margin: 0 0 16px 0;">Bonjour {html_escape(user_name)},</p>
<p style="margin: 0 0 16px 0;">Merci de vous être inscrit(e) sur Econnect VTC.</p>
<p style="margin: 0 0 24px 0;">Cliquez sur le bouton ci-dessous pour activer votre compte :</p>
<p style="margin:0 0 24px 0;font-size:24px;font-weight:700;letter-spacing:6px;color:#D4AF37;">{activation_code}</p>
<p style="margin: 24px 0 8px 0; color: #A1A1AA; font-size: 13px;">
  Ce lien est valide pendant <strong style="color: #FAFAFA;">{_ACTIVATION_TOKEN_TTL_HOURS} heures</strong>.
</p>
<p style="margin: 0; color: #A1A1AA; font-size: 13px;">
  Si vous n'avez pas créé de compte, ignorez cet email.
</p>
"""
    html_content = build_email_html(
        title="Activez votre compte Econnect VTC",
        body_html=body_html,
        cta_label="Activer mon compte",
        cta_url=activation_link,
    )
    sent = await send_notification_email(
        user_email,
        "Activez votre compte Econnect VTC",
        html_content,
        template_key=TEMPLATE_KEY_ACCOUNT_ACTIVATION,
        template_params={
            "CLIENT_NAME": user_name,
            "ACTIVATION_URL": activation_link,
            "ACTIVATION_CODE": activation_code,
            "ACTIVATION_EXPIRY_HOURS": _ACTIVATION_TOKEN_TTL_HOURS,
        },
    )
    if not sent:
        logger.warning(f"Activation email not sent for user {user_id} (email service not configured)")
    return sent

# ==================== EMAIL VERIFICATION ROUTES ====================

class ResendActivationRequest(BaseModel):
    email: EmailStr


class ActivationCodeRequest(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")


async def _enforce_activation_code_limits(email: str, request: Optional[Request]) -> None:
    collection = getattr(db, "activation_code_limits", None)
    if collection is None or request is None:
        return
    now = datetime.now(timezone.utc)
    timestamp = int(now.timestamp())
    identity = request.client.host if request.client else "unknown"
    identity_hash = hashlib.sha256(f"{JWT_SECRET}:{email.lower()}:{identity}".encode()).hexdigest()
    minute_bucket = timestamp // 60
    hour_bucket = timestamp // 3600
    for scope, bucket, window, limit in (
        ("minute", minute_bucket, 60, 5),
        ("hour", hour_bucket, 3600, 20),
    ):
        counter_id = f"{scope}:{identity_hash}:{bucket}"
        counter = await collection.find_one_and_update(
            {"_id": counter_id},
            {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": now + timedelta(seconds=window + 60)}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if counter and counter.get("count", 0) > limit:
            raise HTTPException(
                status_code=429,
                detail="Trop de tentatives. Réessayez plus tard.",
                headers={"Retry-After": str(window - timestamp % window)},
            )


async def _activate_user_account(user: dict, record: dict, response: Response) -> dict:
    await db.users.update_one(
        {"id": user["id"]},
        {"$set": {"email_verified": True}}
    )
    await db.email_verification_tokens.update_one(
        {"id": record["id"]},
        {"$set": {"used": True}}
    )
    bookings = getattr(db, "bookings", None)
    if bookings is not None:
        await bookings.update_many(
            {
                "client_id": None,
                "client_email": {"$regex": f"^{re.escape(user['email'])}$", "$options": "i"},
            },
            {"$set": {"client_id": user["id"]}},
        )
    access_token = create_access_token(user["id"], user["email"], user["role"])
    refresh_token = create_refresh_token(user["id"])
    response.set_cookie(key="access_token", value=access_token, httponly=True, secure=False, samesite="lax", max_age=86400, path="/")
    response.set_cookie(key="refresh_token", value=refresh_token, httponly=True, secure=False, samesite="lax", max_age=604800, path="/")
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "phone": user.get("phone"),
        "role": user["role"],
    }

@api_router.get("/auth/activate-email")
async def activate_email(token: str, response: Response):
    """Activate a user account via the email activation token."""
    record = await _find_verification_token_record(token)
    if record is None:
        raise HTTPException(status_code=400, detail="Lien d'activation invalide ou expiré")

    user = await db.users.find_one({"id": record["user_id"]})
    if user is None:
        raise HTTPException(status_code=400, detail="Lien d'activation invalide ou expiré")

    logger.info(f"Email verified for user {user['id']}")
    return await _activate_user_account(user, record, response)


@api_router.post("/auth/activate-email-code")
async def activate_email_code(
    payload: ActivationCodeRequest,
    response: Response,
    request: Request,
):
    await _enforce_activation_code_limits(str(payload.email), request)
    user = await db.users.find_one(
        {"email": {"$regex": f"^{re.escape(str(payload.email))}$", "$options": "i"}}
    )
    if not user:
        raise HTTPException(status_code=400, detail="Email ou code d’activation invalide.")
    record = await db.email_verification_tokens.find_one({
        "user_id": user["id"],
        "code_hash": _hash_verification_token(payload.code),
        "used": False,
        "expires_at": {"$gt": datetime.now(timezone.utc)},
    }, sort=[("created_at", -1)])
    if not record:
        raise HTTPException(status_code=400, detail="Email ou code d’activation invalide.")
    return await _activate_user_account(user, record, response)

@api_router.post("/auth/resend-activation")
async def resend_activation(data: ResendActivationRequest):
    """Resend the activation email. Always returns a generic response to avoid email enumeration."""
    generic_response = {"message": "Si cet email existe et n'est pas encore vérifié, un nouveau lien a été envoyé."}

    user = await db.users.find_one({"email": data.email.lower()})
    if not user:
        return generic_response

    if user.get("email_verified", False):
        return generic_response

    # Rate-limiting: refuse if a token was already created within the cooldown window
    now = datetime.now(timezone.utc)
    cooldown_cutoff = now - timedelta(minutes=_RESEND_COOLDOWN_MINUTES)
    recent = await db.email_verification_tokens.find_one(
        {"user_id": user["id"], "used": False, "created_at": {"$gte": cooldown_cutoff}},
        sort=[("created_at", -1)],
    )
    if recent:
        return generic_response

    # Invalidate existing unused tokens before creating a new one
    await db.email_verification_tokens.update_many(
        {"user_id": user["id"], "used": False},
        {"$set": {"used": True}},
    )
    await _create_and_send_activation_token(user["id"], user["email"], user.get("name", ""))
    logger.info(f"Activation email resent for user {user['id']}")
    return generic_response

# ==================== CLIENT ROUTES ====================

@api_router.get("/booking-terms")
async def get_booking_terms(response: Response):
    response.headers["Cache-Control"] = "no-store"
    published = await LegalDocuments(db).current_terms()
    if published is not None:
        return {
            "enabled": booking_terms_enabled(True),
            **{key: published[key] for key in ("version", "title", "sections")},
        }
    return {
        "enabled": False,
        **TERMS_DOCUMENTS[CURRENT_TERMS_VERSION].model_dump(mode="json"),
    }


@api_router.get("/admin/legal-documents")
async def list_admin_legal_documents(request: Request):
    await require_admin(request)
    return await LegalDocuments(db).list_drafts()


@api_router.put("/admin/legal-documents/{kind}/draft")
async def save_admin_legal_document(kind: str, body: DraftUpdate, request: Request):
    await require_admin(request)
    return await LegalDocuments(db).save_draft(kind, body)


@api_router.post("/admin/legal-documents/{kind}/publish")
async def publish_admin_legal_document(kind: str, body: PublishRequest, request: Request):
    user = await require_admin(request)
    return await LegalDocuments(db).publish(kind, body, user["id"])


@api_router.get("/admin/legal-documents/{kind}/versions/{version}")
async def get_admin_legal_document_version(kind: str, version: str, request: Request):
    await require_admin(request)
    return await LegalDocuments(db).get_published(kind, version, admin=True)


@api_router.get("/legal-documents/{kind}")
async def get_public_legal_document(kind: str, response: Response, version: Optional[str] = None):
    response.headers["Cache-Control"] = "no-store"
    if kind == "terms" and version in TERMS_DOCUMENTS:
        return {
            "kind": "terms", "published_at": None,
            **TERMS_DOCUMENTS[version].model_dump(mode="json"),
        }
    try:
        return await LegalDocuments(db).get_published(kind, version)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
        raise


@api_router.get("/legal-documents/{kind}/{version}/pdf")
async def download_public_legal_document_pdf(kind: str, version: str):
    if kind == "terms" and version in TERMS_DOCUMENTS:
        return Response(
            content=generate_booking_terms_pdf(version),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="terms-{version}.pdf"'},
        )
    document = await LegalDocuments(db).get_published(kind, version)
    return Response(
        content=generate_legal_document_pdf(document),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{kind}-{document["version"]}.pdf"'},
    )


async def _saved_booking_terms_pdf(version: str) -> bytes:
    # Legacy evidence remains readable without reclassifying the old draft as published.
    if version in TERMS_DOCUMENTS:
        return generate_booking_terms_pdf(version)
    document = await LegalDocuments(db).get_published("terms", version)
    return generate_legal_document_pdf(document)


@api_router.get("/booking-terms/{version}/pdf")
async def download_booking_terms_pdf(version: str):
    return Response(
        content=await _saved_booking_terms_pdf(version),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="cgv-{version}.pdf"'},
    )


async def _record_booking_terms_consent(booking: BookingCreate) -> dict:
    published = await LegalDocuments(db).current_terms()
    if not booking_terms_enabled(published is not None):
        return {"terms_accepted": False, "terms_version": None, "terms_accepted_at": None}
    errors = []
    if booking.terms_accepted is not True:
        errors.append({
            "loc": ["body", "terms_accepted"], "type": "value_error",
            "msg": "Vous devez accepter les conditions générales de vente et de transport.",
        })
    if booking.terms_version != published["version"]:
        errors.append({
            "loc": ["body", "terms_version"], "type": "value_error",
            "msg": "La version des CGV a changé. Veuillez consulter et accepter la version actuelle.",
        })
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    return {
        "terms_accepted": True,
        "terms_version": published["version"],
        "terms_accepted_at": datetime.now(timezone.utc),
    }


def _build_client_booking_doc(
    user: dict, booking: BookingCreate, vehicle_category_name: Optional[str],
    terms_consent: Optional[dict] = None,
) -> dict:
    payment_method = normalize_payment_method_code(getattr(booking, "payment_method", None))
    return {
        "id": str(uuid.uuid4()),
        **(terms_consent or {}),
        "client_id": user["id"],
        "client_name": user["name"],
        "client_email": user["email"],
        "client_phone": user.get("phone"),
        "pickup_address": booking.pickup_address,
        "dropoff_address": booking.dropoff_address,
        "pickup_lat": booking.pickup_lat,
        "pickup_lng": booking.pickup_lng,
        "dropoff_lat": booking.dropoff_lat,
        "dropoff_lng": booking.dropoff_lng,
        "pickup_postcode": booking.pickup_postcode,
        "dropoff_postcode": booking.dropoff_postcode,
        "pickup_location_kind": booking.pickup_location_kind,
        "dropoff_location_kind": booking.dropoff_location_kind,
        "pickup_date": booking.pickup_date,
        "pickup_time": booking.pickup_time,
        "transfer_type": booking.transfer_type,
        "vehicle_category_id": booking.vehicle_category_id,
        "vehicle_category_name": vehicle_category_name,
        "distance_km": booking.distance_km,
        "duration_minutes": booking.duration_minutes,
        "estimated_price": booking.estimated_price,
        "notes": booking.notes,
        "disposition_hours": booking.disposition_hours,
        "flight_number": booking.flight_number,
        "train_number": booking.train_number,
        "luggage_count": booking.luggage_count,
        "passenger_count": booking.passenger_count,
        "baby_seat_count": booking.baby_seat_count,
        "adult_count": booking.adult_count,
        "child_count": booking.child_count,
        "infant_count": booking.infant_count,
        "booster_seat_count": booking.booster_seat_count,
        "status": "DRAFT",
        "payment_status": "pending",
        "payment_method": payment_method,
        "payment_mode": "deposit" if payment_method in {"virement", "cash", "tpe"} else "immediate",
        "payment_completed_at": None,
        "stripe_checkout_session_id": None,
        "stripe_payment_intent_id": None,
        "paid_amount": None,
        "paid_currency": None,
        "manual_payments": [],
        "driver_id": None,
        "driver_name": None,
        "driver_display_name": None,
        "commission_override": None,
        "fulfilled_by_admin": None,
        "cancellation_reason": None,
        "driver_cancellation_reason": None,
        "cancellation_previous_status": None,
        "refund_amount": None,
        "refunded_at": None,
        "stripe_refund_id": None,
        "refund_status": None,
        "refund_currency": None,
        "refund_initiated_by": None,
        "created_at": datetime.now(timezone.utc),
        "assigned_at": None
    }


def _build_guest_booking_doc(
    booking: PublicBookingCreate, vehicle_category_name: str, estimated_price: float,
    terms_consent: dict,
) -> dict:
    payment_method = normalize_payment_method_code(booking.payment_method)
    if payment_method not in {None, "cb", "cash", "tpe", "invoice"}:
        raise HTTPException(status_code=422, detail="Mode de paiement public invalide.")
    return {
        **_build_client_booking_doc(
            {
                "id": None,
                "name": booking.client_name.strip(),
                "email": booking.client_email,
                "phone": booking.client_phone.strip(),
            },
            booking,
            vehicle_category_name,
            terms_consent,
        ),
        "client_id": None,
        "estimated_price": estimated_price,
        "payment_method": payment_method,
        "payment_mode": (
            "immediate"
            if payment_method == "cb"
            else "deposit" if payment_method in {"cash", "tpe"} else "deferred"
        ),
        "landing_page": booking.landing_page,
        "landing_page_path": booking.landing_page_path,
        "booking_request_type": booking.booking_request_type,
        "utm_source": booking.utm_source,
        "utm_campaign": booking.utm_campaign,
        "gclid": booking.gclid,
        "source": "ads_landing" if booking.landing_page else "website_guest",
    }


async def resolve_vehicle_category_name(category_ref: Optional[str]) -> Optional[str]:
    category = await resolve_vehicle_category_document(category_ref)
    if category and category.get("name"):
        return category["name"]
    normalized_ref = str(category_ref or "").strip()
    return normalized_ref or None


async def _resolve_client_booking_price(booking: BookingCreate) -> float:
    pickup_zone = _transfer_zone(
        booking.pickup_address, booking.pickup_lat, booking.pickup_lng, booking.pickup_postcode
    )
    dropoff_zone = _transfer_zone(
        booking.dropoff_address, booking.dropoff_lat, booking.dropoff_lng, booking.dropoff_postcode
    )
    fixed_route = (
        frozenset((pickup_zone, dropoff_zone))
        if pickup_zone and dropoff_zone and pickup_zone != dropoff_zone
        else None
    )
    if not booking.vehicle_category_id:
        supplied_price = booking.estimated_price
        if not isinstance(supplied_price, (int, float)) or float(supplied_price) <= 0:
            raise HTTPException(status_code=400, detail="Le montant estimé est requis pour le paiement")
        return round_amount(float(supplied_price))
    if booking.transfer_type != "simple" or fixed_route is None:
        supplied_price = booking.estimated_price
        if not isinstance(supplied_price, (int, float)) or float(supplied_price) <= 0:
            raise HTTPException(status_code=400, detail="Le montant estimé est requis pour le paiement")
        return round_amount(float(supplied_price))
    fixed_fares = await get_fixed_transfer_fares()
    if fixed_route not in fixed_fares:
        supplied_price = booking.estimated_price
        if not isinstance(supplied_price, (int, float)) or float(supplied_price) <= 0:
            raise HTTPException(status_code=400, detail="Le montant estimé est requis pour le paiement")
        return round_amount(float(supplied_price))
    if booking.distance_km is None:
        raise HTTPException(status_code=422, detail="La distance du trajet est requise.")
    estimates = await calculate_price_estimates(
        distance_km=booking.distance_km or 0,
        duration_minutes=booking.duration_minutes or 0,
        transfer_type=booking.transfer_type,
        disposition_hours=booking.disposition_hours,
        pickup_address=booking.pickup_address,
        dropoff_address=booking.dropoff_address,
        pickup_lat=booking.pickup_lat,
        pickup_lng=booking.pickup_lng,
        dropoff_lat=booking.dropoff_lat,
        dropoff_lng=booking.dropoff_lng,
        pickup_postcode=booking.pickup_postcode,
        dropoff_postcode=booking.dropoff_postcode,
    )
    selected = next(
        (estimate for estimate in estimates if estimate.category_id == booking.vehicle_category_id),
        None,
    )
    if selected is None:
        raise HTTPException(
            status_code=422,
            detail="La gamme de véhicule sélectionnée n'est plus disponible.",
        )
    return selected.final_price


@api_router.post("/bookings", response_model=BookingResponse)
async def create_booking(booking: BookingCreate, request: Request):
    terms_consent = await _record_booking_terms_consent(booking)
    user = await get_current_user(request)
    require_booking_coordinates(booking)

    vehicle_category_name = await resolve_vehicle_category_name(booking.vehicle_category_id)

    booking_doc = _build_client_booking_doc(user, booking, vehicle_category_name, terms_consent)

    await db.bookings.insert_one(booking_doc)
    booking_doc.pop("_id", None)
    await _notify_admin_booking_alert(booking_doc, "new_booking")
    return BookingResponse(**booking_doc)


@api_router.post("/bookings/checkout", response_model=BookingCheckoutResponse)
async def create_booking_checkout(booking: BookingCheckoutCreate, request: Request):
    terms_consent = await _record_booking_terms_consent(booking)
    _ensure_stripe_configured()
    user = await get_current_user(request)
    require_booking_coordinates(booking)

    estimated_price = await _resolve_client_booking_price(booking)
    booking.estimated_price = estimated_price
    payment_method = normalize_payment_method_code(booking.payment_method) or "cb"

    vehicle_category_name = await resolve_vehicle_category_name(booking.vehicle_category_id)

    booking_doc = _build_client_booking_doc(user, booking, vehicle_category_name, terms_consent)
    await db.bookings.insert_one(booking_doc)

    charge_amount = _get_checkout_charge_amount(estimated_price, payment_method)
    unit_amount = int(round(charge_amount * 100))
    success_url = _safe_frontend_url(
        booking.success_path,
        "/fr/booking/confirmation",
        [("booking_id", booking_doc["id"]), ("session_id", "{CHECKOUT_SESSION_ID}")]
    )
    cancel_url = _safe_frontend_url(
        booking.cancel_path,
        "/fr/booking/cancel",
        [("booking_id", booking_doc["id"])]
    )

    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "quantity": 1,
                "price_data": {
                    "currency": "eur",
                    "unit_amount": unit_amount,
                    "product_data": {
                        "name": f"Réservation VTC #{booking_short_reference(booking_doc['id'])}",
                        "description": f"{booking_doc['pickup_address']} → {booking_doc['dropoff_address']}"
                    },
                }
            }],
            customer_email=user["email"],
            metadata={
                "booking_id": booking_doc["id"],
                "client_id": user["id"],
                "payment_method": payment_method,
                "payment_scope": "deposit" if _is_deposit_payment_method(payment_method) else "full",
            },
            success_url=success_url,
            cancel_url=cancel_url,
        )
    except Exception as exc:
        await db.bookings.update_one(
            {"id": booking_doc["id"]},
            {"$set": {"payment_status": "failed"}}
        )
        logger.error(
            "Failed to create client Stripe checkout for %s (%s, code=%s): %s",
            booking_doc["id"],
            type(exc).__name__,
            getattr(exc, "code", None),
            exc,
        )
        raise HTTPException(status_code=502, detail=stripe_checkout_error_detail(exc))

    await db.bookings.update_one(
        {"id": booking_doc["id"]},
        {"$set": {"stripe_checkout_session_id": _stripe_value(session, "id")}}
    )
    await _notify_admin_booking_alert(booking_doc, "new_booking")

    return BookingCheckoutResponse(
        booking_id=booking_doc["id"],
        checkout_url=_stripe_value(session, "url"),
        session_id=_stripe_value(session, "id"),
        publishable_key=STRIPE_PUBLISHABLE_KEY
    )


def _validate_public_pickup_schedule(pickup_date: str, pickup_time: str, now: Optional[datetime] = None) -> None:
    try:
        pickup_at = datetime.strptime(
            f"{pickup_date} {pickup_time}",
            "%d/%m/%Y %H:%M",
        ).replace(tzinfo=ZoneInfo("Europe/Paris"))
    except ValueError:
        raise HTTPException(status_code=422, detail="La date ou l'heure de prise en charge est invalide.")
    current = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Europe/Paris"))
    if pickup_at <= current:
        raise HTTPException(status_code=422, detail="Choisissez une date et une heure de prise en charge futures.")


def booking_location_is(address: Optional[str], kind: Optional[str], location_type: str) -> bool:
    text = unicodedata.normalize(
        "NFKD",
        str(address or ""),
    ).encode("ASCII", "ignore").decode("ASCII").lower()
    normalized_kind = str(kind or "").strip().lower().replace("-", "_")
    is_street_address = bool(re.match(
        r"^(rue|avenue|boulevard|route|chemin|impasse|allee|place|voie)\b",
        text,
    ))

    if location_type == "airport":
        airport_kinds = {"airport", "aerodrome", "aeroway"}
        airport_terms = (
            "aeroport", "airport", "charles de gaulle", "cdg",
            "orly", "beauvais", "roissy", "aerodrome",
        )
        return normalized_kind in airport_kinds or (
            not is_street_address and any(term in text for term in airport_terms)
        )

    if location_type == "station":
        station_kinds = {"railway_station", "train_station"}
        station_terms = (
            "gare ", " gare", "train station", "railway station",
            "gare de ", "station ferroviaire",
        )
        return normalized_kind in station_kinds or (
            not is_street_address and any(term in text for term in station_terms)
        )

    return False


async def _prepare_public_booking(
    booking: PublicBookingCreate,
    terms_consent: dict,
) -> tuple[dict, PriceEstimate]:
    require_booking_coordinates(booking)
    _validate_public_pickup_schedule(booking.pickup_date, booking.pickup_time)
    if not booking.vehicle_category_id:
        raise HTTPException(status_code=422, detail="Sélectionnez une gamme de véhicule.")
    if booking.transfer_type == "disposition":
        if booking.disposition_hours is None or booking.disposition_hours <= 0:
            raise HTTPException(status_code=422, detail="La durée de mise à disposition est requise.")
        distance_km = 0.0
        duration_minutes = round(booking.disposition_hours * 60, 2)
    else:
        route = await calculate_map_route(MapRouteRequest(
            pickup=MapPosition(lat=booking.pickup_lat, lng=booking.pickup_lng),
            dropoff=MapPosition(lat=booking.dropoff_lat, lng=booking.dropoff_lng),
        ))
        route_result = route["routes"][0]
        distance_km = round(route_result["distance"] / 1000, 3)
        duration_minutes = round(route_result["duration"] / 60, 2)
    estimates = await calculate_price_estimates(
        distance_km=distance_km,
        duration_minutes=duration_minutes,
        transfer_type=booking.transfer_type,
        pickup_address=booking.pickup_address,
        dropoff_address=booking.dropoff_address,
        pickup_lat=booking.pickup_lat,
        pickup_lng=booking.pickup_lng,
        dropoff_lat=booking.dropoff_lat,
        dropoff_lng=booking.dropoff_lng,
        pickup_postcode=booking.pickup_postcode,
        dropoff_postcode=booking.dropoff_postcode,
        disposition_hours=booking.disposition_hours,
        landing_page=booking.landing_page,
    )
    category = await resolve_vehicle_category_document(
        booking.vehicle_category_id,
        active_only=True,
    )
    if not category:
        raise HTTPException(status_code=422, detail="La gamme de véhicule sélectionnée n'est plus disponible.")
    serialized_category = serialize_vehicle_category(category)
    category_keys = _vehicle_category_reference_keys(category.get("name"))
    category_keys.update(_vehicle_category_reference_keys(category.get("display_name")))
    selected = next(
        (
            item
            for item in estimates
            if (
                item.category_id == serialized_category.id
                or _vehicle_category_reference_keys(item.category_name).intersection(category_keys)
            )
        ),
        None,
    )
    if selected is None:
        raise HTTPException(status_code=422, detail="La gamme de véhicule sélectionnée n'est plus disponible.")

    max_passengers = category.get("max_passengers")
    if max_passengers and booking.passenger_count > int(max_passengers):
        raise HTTPException(
            status_code=422,
            detail=f"Cette gamme accueille au maximum {int(max_passengers)} passagers.",
        )
    max_luggage = category.get("max_luggage")
    if max_luggage is not None and booking.luggage_count > int(max_luggage):
        raise HTTPException(
            status_code=422,
            detail=f"Cette gamme accepte au maximum {int(max_luggage)} valises.",
        )

    booking.distance_km = distance_km
    booking.duration_minutes = duration_minutes
    booking.vehicle_category_id = serialized_category.id
    booking_doc = _build_guest_booking_doc(
        booking,
        category.get("name"),
        selected.final_price,
        terms_consent,
    )
    return booking_doc, selected


async def _enforce_public_booking_limits(request: Request) -> None:
    now = datetime.now(timezone.utc)
    timestamp = int(now.timestamp())
    identity = request.client.host if request.client else "unknown"
    identity_hash = hashlib.sha256(f"{JWT_SECRET}:public-booking:{identity}".encode()).hexdigest()
    limits = (
        ("public-booking-minute", identity_hash, 60, 5),
        ("public-booking-day", identity_hash, 86400, 30),
        ("public-booking-global-day", "all", 86400, 2000),
    )
    for scope, value, window, limit in limits:
        bucket = timestamp // window
        counter_id = f"{scope}:{value}:{bucket}"
        try:
            await db.public_booking_limits.update_one(
                {"_id": counter_id},
                {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": now + timedelta(days=2)}},
                upsert=True,
            )
            counter = await db.public_booking_limits.find_one({"_id": counter_id}, {"count": 1})
        except PyMongoError:
            logger.error("Public booking limiter unavailable")
            raise HTTPException(status_code=503, detail="Protection des réservations indisponible. Réessayez.")
        if not counter or counter.get("count", 0) > limit:
            retry = window - timestamp % window
            raise HTTPException(
                status_code=429,
                detail="Trop de réservations. Réessayez plus tard.",
                headers={"Retry-After": str(retry)},
            )


@api_router.post("/public/bookings", response_model=PublicBookingResponse)
async def create_public_booking(booking: PublicBookingCreate, request: Request):
    await _enforce_public_booking_limits(request)
    terms_consent = await _record_booking_terms_consent(booking)
    booking_doc, _ = await _prepare_public_booking(booking, terms_consent)
    booking_doc.pop("_id", None)
    booking_doc["status"] = "QUOTE_ACCEPTED"
    await db.bookings.insert_one(booking_doc)
    await _notify_admin_booking_alert(booking_doc, "new_booking")
    try:
        client_email_sent = await send_public_booking_confirmation(booking_doc)
        if not client_email_sent:
            logger.error("Client booking confirmation email was not sent for %s", booking_doc["id"])
    except Exception as exc:
        logger.error("Failed to send public booking confirmation for %s: %s", booking_doc["id"], exc)
    return PublicBookingResponse(
        booking_id=booking_doc["id"],
        booking=BookingResponse(**booking_doc),
    )


@api_router.get("/public/bookings/{booking_id}", response_model=BookingResponse)
async def get_public_booking(booking_id: str):
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation publique introuvable")
    enrich_booking_payment_tracking(booking)
    return BookingResponse(**booking)


@api_router.post("/public/bookings/{booking_id}/payment-method", response_model=BookingResponse)
async def choose_public_payment_method(booking_id: str, payload: PublicPaymentMethodRequest):
    payment_method = normalize_payment_method_code(payload.payment_method)
    if payment_method not in {"cash", "tpe", "invoice"}:
        raise HTTPException(status_code=422, detail="Choisissez espèces, TPE ou paiement sur facture.")
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation publique introuvable")
    if booking.get("payment_status") in {"paid", "partially_paid"}:
        raise HTTPException(status_code=409, detail="Cette réservation a déjà un paiement en cours ou terminé.")
    if booking.get("stripe_checkout_session_id"):
        raise HTTPException(
            status_code=409,
            detail="Une session Stripe existe déjà pour cette réservation. Reprenez ou annulez ce paiement avant de changer de mode.",
        )
    update = {
        "payment_method": payment_method,
        "payment_mode": "deposit" if payment_method in {"cash", "tpe"} else "deferred",
        "status": "QUOTE_ACCEPTED",
        "updated_at": datetime.now(timezone.utc),
    }
    await db.bookings.update_one({"id": booking_id}, {"$set": update})
    updated = {**booking, **update}
    client_email_sent = await send_public_booking_confirmation(updated)
    if not client_email_sent:
        logger.error("Client payment instructions were not sent for public booking %s", booking_id)
    enrich_booking_payment_tracking(updated)
    return BookingResponse(**updated)


@api_router.post("/public/bookings/{booking_id}/checkout", response_model=BookingCheckoutResponse)
async def create_public_booking_checkout(booking_id: str, payload: PublicBookingCheckoutRequest):
    _ensure_stripe_configured()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation publique introuvable")
    if booking.get("payment_status") in {"paid", "partially_paid"}:
        raise HTTPException(status_code=409, detail="Le paiement initial est déjà finalisé.")
    existing_session_id = booking.get("stripe_checkout_session_id")
    if existing_session_id:
        try:
            existing_session = stripe.checkout.Session.retrieve(existing_session_id)
        except Exception as exc:
            logger.warning("Failed to retrieve public Stripe checkout %s: %s", existing_session_id, exc)
            raise HTTPException(status_code=502, detail="Impossible de vérifier le paiement Stripe existant.")
        if _normalized_stripe_value(existing_session, "status") == "open":
            existing_metadata = _stripe_value(existing_session, "metadata") or {}
            existing_method = normalize_payment_method_code(existing_metadata.get("payment_method"))
            existing_scope = _stripe_value(existing_metadata, "payment_scope")
            expected_method = normalize_payment_method_code(booking.get("payment_method")) or "cb"
            expected_scope = "deposit" if _is_deposit_payment_method(expected_method) else "full"
            if existing_method != expected_method or existing_scope != expected_scope:
                raise HTTPException(
                    status_code=409,
                    detail="La session Stripe ne correspond plus au mode de paiement choisi.",
                )
            existing_url = _stripe_value(existing_session, "url")
            if existing_url:
                return BookingCheckoutResponse(
                    booking_id=booking_id,
                    checkout_url=existing_url,
                    session_id=existing_session_id,
                    publishable_key=STRIPE_PUBLISHABLE_KEY,
                )
        if _is_paid_checkout_session(existing_session):
            updated, _ = await _mark_booking_paid(existing_session)
            if updated and updated.get("payment_status") in {"paid", "partially_paid"}:
                raise HTTPException(status_code=409, detail="Le paiement initial est déjà finalisé.")
    try:
        amount = round_amount(float(booking["estimated_price"]))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Le montant de la réservation est indisponible.")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Le montant de la réservation est invalide.")
    payment_method = normalize_payment_method_code(booking.get("payment_method")) or "cb"
    if payment_method == "invoice":
        raise HTTPException(status_code=409, detail="Le paiement sur facture ne nécessite pas de paiement Stripe.")
    if payment_method not in {"cb", "cash", "tpe"}:
        raise HTTPException(status_code=422, detail="Mode de paiement Stripe invalide.")
    charge_amount = _get_checkout_charge_amount(amount, payment_method)
    payment_scope = "deposit" if _is_deposit_payment_method(payment_method) else "full"
    if booking.get("payment_method") != payment_method:
        await db.bookings.update_one(
            {"id": booking_id},
            {
                "$set": {
                    "payment_method": payment_method,
                    "payment_mode": "deposit" if payment_scope == "deposit" else "immediate",
                }
            },
        )

    try:
        idempotency_suffix = (
            f"expired-{existing_session_id}"
            if existing_session_id
            else f"attempt-{booking.get('stripe_checkout_attempt', 1)}"
        )
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "quantity": 1,
                "price_data": {
                    "currency": "eur",
                    "unit_amount": int(round(charge_amount * 100)),
                    "product_data": {
                        "name": (
                            f"Acompte 20 % – réservation VTC #{booking_short_reference(booking_id)}"
                            if payment_scope == "deposit"
                            else f"Réservation VTC #{booking_short_reference(booking_id)}"
                        ),
                        "description": (
                            f"Solde à régler {'en espèces' if payment_method == 'cash' else 'par TPE'} au chauffeur : "
                            f"{max(0, amount - charge_amount):.2f} €"
                            if payment_scope == "deposit"
                            else f"{booking['pickup_address']} → {booking['dropoff_address']}"
                        ),
                    },
                },
            }],
            customer_email=booking.get("client_email"),
            metadata={
                "booking_id": booking_id,
                "client_id": "",
                "payment_method": payment_method,
                "payment_scope": payment_scope,
                "source": booking.get("source") or "website_guest",
            },
            success_url=_safe_frontend_url(
                payload.success_path,
                "/fr/booking/confirmation",
                [("booking_id", booking_id), ("session_id", "{CHECKOUT_SESSION_ID}")],
            ),
            cancel_url=_safe_frontend_url(
                payload.cancel_path,
                "/fr/booking/confirmation",
                [("booking_id", booking_id)],
            ),
            idempotency_key=f"public-booking:{booking_id}:{idempotency_suffix}",
        )
    except Exception as exc:
        logger.error(
            "Failed to create public Stripe checkout for %s (%s, code=%s): %s",
            booking_id,
            type(exc).__name__,
            getattr(exc, "code", None),
            exc,
        )
        raise HTTPException(status_code=502, detail=stripe_checkout_error_detail(exc))

    session_id = _stripe_value(session, "id")
    checkout_url = _stripe_value(session, "url")
    if not session_id or not checkout_url:
        raise HTTPException(status_code=502, detail="Stripe n’a pas retourné de session valide.")
    session_store_result = await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": {
            "payment_method": payment_method,
            "payment_mode": "deposit" if payment_scope == "deposit" else "immediate",
            "stripe_checkout_session_id": session_id,
        }},
    )
    if session_store_result.modified_count != 1:
        try:
            stripe.checkout.Session.expire(session_id)
        except Exception as exc:
            logger.error("Failed to expire checkout for deleted booking %s: %s", booking_id, exc)
        raise HTTPException(status_code=409, detail="Cette réservation a été supprimée pendant la création du paiement.")
    return BookingCheckoutResponse(
        booking_id=booking_id,
        checkout_url=checkout_url,
        session_id=session_id,
        publishable_key=STRIPE_PUBLISHABLE_KEY,
    )

@api_router.post("/bookings/{booking_id}/checkout/resume", response_model=BookingCheckoutResponse)
async def resume_booking_checkout(
    booking_id: str,
    payload: BookingCheckoutResumeRequest,
    request: Request,
):
    _ensure_stripe_configured()
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")
    is_claimed_guest_booking = (
        booking.get("source") in {"ads_landing", "website_guest"}
        and normalize_booking_status(booking.get("status")) == "QUOTE_ACCEPTED"
    )
    if (
        normalize_booking_status(booking.get("status")) not in {"DRAFT", "QUOTE_ACCEPTED"}
        or normalize_payment_status_code(booking.get("payment_status")) != "pending"
        or (normalize_booking_status(booking.get("status")) == "QUOTE_ACCEPTED" and not is_claimed_guest_booking)
    ):
        raise HTTPException(status_code=409, detail="Cette réservation ne nécessite plus de paiement initial")

    try:
        estimated_price = round_amount(float(booking.get("estimated_price")))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Le montant estimé de la réservation est indisponible")
    if estimated_price <= 0:
        raise HTTPException(status_code=400, detail="Le montant estimé de la réservation est invalide")

    existing_session_id = booking.get("stripe_checkout_session_id")
    if existing_session_id:
        try:
            existing_session = stripe.checkout.Session.retrieve(existing_session_id)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Impossible de vérifier la session Stripe: {exc}")

        existing_status = _normalized_stripe_value(existing_session, "status")
        if existing_status == "complete":
            updated_booking, _ = await _mark_booking_paid(existing_session)
            if updated_booking and updated_booking.get("payment_status") in {"paid", "partially_paid"}:
                raise HTTPException(status_code=409, detail="Le paiement initial a déjà été finalisé")
        if existing_status == "open":
            checkout_url = _stripe_value(existing_session, "url")
            if checkout_url:
                return BookingCheckoutResponse(
                    booking_id=booking_id,
                    checkout_url=checkout_url,
                    session_id=existing_session_id,
                    publishable_key=STRIPE_PUBLISHABLE_KEY,
                )

        if existing_status != "expired":
            raise HTTPException(status_code=409, detail="La session de paiement ne peut pas être reprise")

    payment_method = normalize_payment_method_code(booking.get("payment_method")) or "cb"
    charge_amount = _get_checkout_charge_amount(estimated_price, payment_method)
    success_url = _safe_frontend_url(
        payload.success_path,
        "/fr/booking/confirmation",
        [("booking_id", booking_id), ("session_id", "{CHECKOUT_SESSION_ID}")],
    )
    cancel_url = _safe_frontend_url(
        payload.cancel_path,
        "/fr/booking/cancel",
        [("booking_id", booking_id)],
    )
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "quantity": 1,
                "price_data": {
                    "currency": "eur",
                    "unit_amount": int(round(charge_amount * 100)),
                    "product_data": {
                        "name": f"Réservation VTC #{booking_short_reference(booking_id)}",
                        "description": f"{booking.get('pickup_address')} → {booking.get('dropoff_address')}",
                    },
                },
            }],
            customer_email=user["email"],
            metadata={
                "booking_id": booking_id,
                "client_id": user["id"],
                "payment_method": payment_method,
                "payment_scope": "deposit" if _is_deposit_payment_method(payment_method) else "full",
            },
            success_url=success_url,
            cancel_url=cancel_url,
            idempotency_key=f"booking-resume-{booking_id}-{existing_session_id or 'initial'}",
        )
    except Exception as exc:
        logger.error(
            "Failed to resume Stripe checkout for %s (%s, code=%s): %s",
            booking_id,
            type(exc).__name__,
            getattr(exc, "code", None),
            exc,
        )
        raise HTTPException(status_code=502, detail=stripe_checkout_error_detail(exc))

    session_id = _stripe_value(session, "id")
    checkout_url = _stripe_value(session, "url")
    if not session_id or not checkout_url:
        raise HTTPException(status_code=502, detail="Stripe n'a pas retourné une session de paiement valide")

    session_store_result = await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": {"stripe_checkout_session_id": session_id}},
    )
    if session_store_result.modified_count != 1:
        try:
            stripe.checkout.Session.expire(session_id)
        except Exception as exc:
            logger.error("Failed to expire resumed checkout for deleted booking %s: %s", booking_id, exc)
        raise HTTPException(status_code=409, detail="Cette réservation a été supprimée pendant la création du paiement.")
    return BookingCheckoutResponse(
        booking_id=booking_id,
        checkout_url=checkout_url,
        session_id=session_id,
        publishable_key=STRIPE_PUBLISHABLE_KEY,
    )

@api_router.get("/bookings/my", response_model=List[BookingResponse])
async def get_my_bookings(request: Request):
    user = await get_current_user(request)
    bookings = await db.bookings.find(
        {"client_id": user["id"], "admin_deleted_at": {"$exists": False}},
        {"_id": 0},
    ).sort("created_at", -1).to_list(100)
    for booking in bookings:
        enrich_booking_payment_tracking(booking)
    return [BookingResponse(**b) for b in bookings]

@api_router.get("/bookings/{booking_id}", response_model=BookingResponse)
async def get_booking_detail_client(booking_id: str, request: Request):
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")
    enrich_booking_payment_tracking(booking)
    return BookingResponse(**booking)


def _is_paid_checkout_session(session: dict) -> bool:
    return _normalized_stripe_value(session, "payment_status") == "paid"


def _stripe_amount_to_float(amount) -> Optional[float]:
    if isinstance(amount, (int, float)):
        return round(float(amount) / 100, 2)
    return None


def _is_deposit_payment_method(payment_method: Optional[str]) -> bool:
    return normalize_payment_method_code(payment_method) in {"virement", "cash", "tpe"}


def _get_checkout_charge_amount(total_amount: float, payment_method: Optional[str]) -> float:
    if _is_deposit_payment_method(payment_method):
        return round_amount(total_amount * 0.20)
    return round_amount(total_amount)


async def _mark_booking_paid(session: dict) -> Tuple[Optional[dict], bool]:
    metadata = _stripe_value(session, "metadata") or {}
    booking_id = _stripe_value(metadata, "booking_id")
    if not booking_id:
        return None, False

    if not _is_paid_checkout_session(session):
        booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        return booking, False

    payment_intent_id = _stripe_value(session, "payment_intent")
    paid_amount = _stripe_amount_to_float(_stripe_value(session, "amount_total"))
    for _ in range(3):
        booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        if not booking or booking.get("admin_deleted_at"):
            return None, False

        if booking.get("payment_status") == "paid":
            await _notify_admin_payment_confirmation(booking, paid_amount)
            return booking, False
        if (
            payment_intent_id
            and booking.get("stripe_payment_intent_id") == payment_intent_id
            and booking.get("payment_status") == "partially_paid"
        ):
            await _notify_admin_payment_confirmation(booking, paid_amount)
            return booking, False

        estimated_price = booking.get("estimated_price")
        try:
            resolved_estimated_price = round_amount(float(estimated_price)) if estimated_price is not None else None
        except (TypeError, ValueError):
            resolved_estimated_price = None
        current_paid_amount = resolve_client_paid_amount(booking) or 0.0
        cumulative_paid_amount = round_amount(current_paid_amount + (paid_amount or 0.0))
        if resolved_estimated_price is not None:
            cumulative_paid_amount = min(cumulative_paid_amount, resolved_estimated_price)

        stripe_payment_scope = _stripe_value(metadata, "payment_scope")
        is_deposit_payment = (
            stripe_payment_scope == "deposit"
            if stripe_payment_scope in {"deposit", "full"}
            else _is_deposit_payment_method(booking.get("payment_method"))
        )
        payment_status = "paid"
        stored_paid_amount = cumulative_paid_amount
        payment_completed_at = datetime.now(timezone.utc)
        if (
            is_deposit_payment
            and cumulative_paid_amount is not None
            and resolved_estimated_price is not None
            and cumulative_paid_amount < resolved_estimated_price
        ):
            payment_status = "partially_paid"
            payment_completed_at = None

        update_result = await db.bookings.update_one(
            {
                "id": booking_id,
                "payment_status": booking.get("payment_status"),
                "paid_amount": booking.get("paid_amount"),
                "stripe_payment_intent_id": booking.get("stripe_payment_intent_id"),
            },
            {"$set": {
                "payment_status": payment_status,
                "status": "QUOTE_ACCEPTED",
                "payment_completed_at": payment_completed_at,
                "stripe_checkout_session_id": _stripe_value(session, "id"),
                "stripe_payment_intent_id": payment_intent_id,
                "paid_amount": stored_paid_amount,
                "paid_currency": (_stripe_value(session, "currency") or "eur").upper(),
            }}
        )
        booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        if update_result.modified_count == 0:
            continue

        enrich_booking_payment_tracking(booking)

        if booking:
            await _notify_admin_payment_confirmation(booking, paid_amount)
        if booking and booking.get("client_email"):
            try:
                await send_booking_confirmation_to_client(booking)
            except Exception as exc:
                logger.error(
                    "Failed to send booking payment confirmation for %s: %s",
                    booking_id,
                    exc,
                )
        return booking, True

    latest_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if latest_booking:
        enrich_booking_payment_tracking(latest_booking)
    return latest_booking, False


@api_router.post("/bookings/{booking_id}/confirm-payment", response_model=BookingPaymentConfirmationResponse)
async def confirm_booking_payment(
    booking_id: str,
    payload: BookingPaymentConfirmationRequest,
    request: Request
):
    _ensure_stripe_configured()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id"):
        user = await get_current_user(request)
        if booking.get("client_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")
    elif booking.get("stripe_checkout_session_id") != payload.session_id:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")

    try:
        session = stripe.checkout.Session.retrieve(payload.session_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Impossible de vérifier le paiement Stripe: {exc}")

    session_booking_id = _stripe_value(_stripe_value(session, "metadata") or {}, "booking_id")
    if session_booking_id != booking_id:
        raise HTTPException(status_code=400, detail="La session Stripe ne correspond pas à cette réservation")

    stored_session_id = booking.get("stripe_checkout_session_id")
    if not stored_session_id:
        raise HTTPException(status_code=409, detail="Session de paiement introuvable pour cette réservation")
    if stored_session_id != _stripe_value(session, "id"):
        raise HTTPException(status_code=400, detail="La session Stripe ne correspond pas à cette réservation")

    updated_booking, _ = await _mark_booking_paid(session)
    resolved_booking = updated_booking or await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not resolved_booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    enrich_booking_payment_tracking(resolved_booking)

    return BookingPaymentConfirmationResponse(
        verified=resolved_booking.get("payment_status") == "paid",
        payment_status=resolved_booking.get("payment_status") or _stripe_value(session, "payment_status"),
        booking=BookingResponse(**resolved_booking)
    )


async def _handle_checkout_session_completed(session: dict):
    if (_stripe_value(session, "metadata") or {}).get("payment_scope") == "supplementary":
        await reconcile_checkout(db, session)
        return
    await _mark_booking_paid(session)


async def _handle_checkout_session_expired(session: dict) -> None:
    booking_id = (_stripe_value(session, "metadata") or {}).get("booking_id")
    session_id = _stripe_value(session, "id")
    if not booking_id or not session_id:
        return
    await db.bookings.update_one(
        {
            "id": booking_id,
            "source": {"$in": ["ads_landing", "website_guest"]},
            "payment_status": "pending",
            "stripe_checkout_session_id": session_id,
        },
        {
            "$unset": {"stripe_checkout_session_id": ""},
            "$inc": {"stripe_checkout_attempt": 1},
        },
    )


async def _handle_stripe_refund_webhook(refund: dict) -> None:
    payment_intent_id = _stripe_value(refund, "payment_intent")
    refund_id = _stripe_value(refund, "id")
    if not payment_intent_id or not refund_id:
        return

    booking = await db.bookings.find_one(
        {
            "stripe_payment_intent_id": payment_intent_id,
            "admin_deleted_at": {"$exists": False},
        },
        {"_id": 0},
    )
    if not booking:
        return

    event_refund_amount = _stripe_amount_to_float(_stripe_value(refund, "amount"))
    if event_refund_amount is None:
        return
    event_refund_status = _normalized_stripe_value(refund, "status") or "pending"

    refund_records = [refund]
    try:
        refund_list = stripe.Refund.list(payment_intent=payment_intent_id, limit=100)
        listed_refunds = _stripe_value(refund_list, "data")
        if listed_refunds:
            refund_records = list(listed_refunds)
            if not any(_stripe_value(item, "id") == refund_id for item in refund_records):
                refund_records.append(refund)
    except stripe.error.StripeError as exc:
        logger.warning(
            f"Unable to aggregate Stripe refunds for booking {booking['id']}: {exc}"
        )

    refund_amount = round_amount(sum(
        _stripe_amount_to_float(_stripe_value(item, "amount")) or 0.0
        for item in refund_records
        if _normalized_stripe_value(item, "status") == "succeeded"
    ))
    successful_refund = next(
        (
            item
            for item in refund_records
            if _normalized_stripe_value(item, "status") == "succeeded"
        ),
        None,
    )
    refund_status = (
        "succeeded"
        if successful_refund
        else event_refund_status
    )
    refunded_at = datetime.now(timezone.utc)
    created = _stripe_value(refund, "created")
    if created:
        refunded_at = datetime.fromtimestamp(float(created), tz=timezone.utc)

    update_data = {
        "stripe_refund_id": refund_id,
        "refund_amount": refund_amount if refund_status == "succeeded" else event_refund_amount,
        "refund_currency": (
            _stripe_value(refund, "currency") or booking.get("paid_currency") or "EUR"
        ).upper(),
        "refund_status": refund_status,
        "refunded_at": refunded_at,
        "refund_initiated_by": "stripe_webhook",
    }
    if refund_status == "succeeded":
        update_data["payment_status"] = (
            _resolve_refund_payment_status(booking, refund_amount)
            or booking.get("payment_status")
        )

    result = await db.bookings.update_one(
        {
            "id": booking["id"],
            "stripe_payment_intent_id": payment_intent_id,
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": update_data},
    )
    if result.matched_count != 1:
        return

@api_router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    _ensure_stripe_configured()
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Webhook Stripe non configuré")

    payload = await request.body()
    signature = request.headers.get("stripe-signature")
    try:
        event = stripe.Webhook.construct_event(payload, signature, STRIPE_WEBHOOK_SECRET)
    except ValueError:
        raise HTTPException(status_code=400, detail="Payload webhook invalide")
    except stripe.error.SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Signature webhook Stripe invalide")

    event_type = _stripe_value(event, "type")
    event_data = _stripe_value(event, "data") or {}
    event_object = _stripe_value(event_data, "object", {})

    if event_type in {"refund.created", "refund.updated"}:
        await _handle_stripe_refund_webhook(event_object)
    elif event_type in {
        "checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.expired",
    }:
        if (_stripe_value(event_object, "metadata") or {}).get("payment_scope") == "supplementary":
            await reconcile_checkout(db, event_object)
        elif event_type == "checkout.session.expired":
            await _handle_checkout_session_expired(event_object)
        else:
            await _handle_checkout_session_completed(event_object)

    return {"received": True}

@api_router.post("/bookings/{booking_id}/cancel-request")
async def request_booking_cancellation(booking_id: str, payload: BookingCancelRequest, request: Request):
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")

    if normalize_booking_status(booking.get("status")) not in ["DRAFT", "ASSIGNED"]:
        raise HTTPException(status_code=400, detail="Cette réservation ne peut pas être annulée")

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "status": booking["status"],
            "driver_id": booking.get("driver_id"),
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": {
            "status": "cancellation_requested",
            "cancellation_reason": payload.cancellation_reason,
            "cancellation_previous_status": booking.get("status")
        }}
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Rechargez avant de réessayer.")
    await log_booking_status_transition(
        booking_id, booking.get("status"), "cancellation_requested", user.get("id")
    )
    await _notify_admin_booking_alert(
        {**booking, "status": "cancellation_requested"},
        "client_cancellation",
        reason=payload.cancellation_reason,
        actor_name=user.get("name") or user.get("email"),
    )
    return {"message": "Demande d'annulation envoyée"}

@api_router.put("/bookings/{booking_id}", response_model=BookingResponse)
async def update_booking(booking_id: str, payload: dict, request: Request):
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé")
    status = normalize_booking_status(booking.get("status"))
    if status not in EDITABLE_STATUSES:
        raise HTTPException(status_code=400, detail="Impossible de modifier cette réservation")
    allowed_fields = ["pickup_address", "dropoff_address", "pickup_date", "pickup_time", "notes", *BookingCoordinates.model_fields]
    update_data = {k: v for k, v in payload.items() if k in allowed_fields}
    update_data = validate_booking_location_update(booking, update_data)
    for key in ("pickup_address", "dropoff_address", "pickup_date", "pickup_time", "notes"):
        if key in update_data and (not isinstance(update_data[key], str) or len(update_data[key]) > 2000
                                   or (key != "notes" and not update_data[key].strip())):
            raise HTTPException(422, "Texte de réservation invalide.")
    if status == "IN_PROGRESS" or booking.get("waiting"):
        if any(key in update_data and update_data[key] != booking.get(key)
               for key in ("pickup_address", "pickup_lat", "pickup_lng", "pickup_date", "pickup_time")):
            raise HTTPException(422, "Après l’arrivée du chauffeur, seuls la destination et les commentaires peuvent changer.")
    route_fields = ("pickup_address", "dropoff_address", "pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng")
    changed = any(key in update_data and update_data[key] != booking.get(key) for key in route_fields)
    if changed:
        await enforce_map_limits(db, None, user["id"], JWT_SECRET, include_public=False)
        merged = {**booking, **update_data}
        route = await calculate_map_route(MapRouteRequest(
            pickup=MapPosition(lat=merged["pickup_lat"], lng=merged["pickup_lng"]),
            dropoff=MapPosition(lat=merged["dropoff_lat"], lng=merged["dropoff_lng"]),
        ))
        route = route["routes"][0]
        update_data.update(distance_km=round(route["distance"] / 1000, 3), duration_minutes=round(route["duration"] / 60, 2))
        estimates = await estimate_price(
            distance_km=update_data["distance_km"], duration_minutes=update_data["duration_minutes"],
            transfer_type=booking["transfer_type"], disposition_hours=booking.get("disposition_hours"),
        )
        estimate = next((item for item in estimates if item.category_id == booking.get("vehicle_category_id")), None)
        if estimate is None:
            raise HTTPException(422, "Catégorie ou tarif indisponible : contactez l’administration.")
        update_data["route_change"] = {
            "id": uuid.uuid4().hex, "changed_at": datetime.now(timezone.utc), "changed_by": user["id"],
            "previous_route": {key: booking.get(key) for key in (*route_fields, "distance_km", "duration_minutes")},
            "new_route": {key: update_data.get(key, booking.get(key)) for key in (*route_fields, "distance_km", "duration_minutes")},
            "initial_price": booking.get("estimated_price"), "suggested_total": estimate.final_price,
            "suggested_supplement": max(0, round(estimate.final_price - (booking.get("estimated_price") or 0), 2)),
            "review": None, "estimate_notice": "Estimation indicative du trajet complet, pas un prix final ni un supplément automatique.",
        }
    elif any(key in update_data and update_data[key] != booking.get(key) for key in ("distance_km", "duration_minutes")):
        # Metrics are derived from the route, never edited separately by the passenger.
        update_data.pop("distance_km", None)
        update_data.pop("duration_minutes", None)
    revision = booking.get("route_revision", 0)
    query = {"id": booking_id, "client_id": user["id"], "status": booking["status"],
             "driver_id": booking.get("driver_id"), "waiting": booking.get("waiting"),
             "route_change": booking.get("route_change"),
             "admin_deleted_at": {"$exists": False},
             "$or": [{"route_revision": revision}, {"route_revision": {"$exists": False}}] if revision == 0 else [{"route_revision": revision}]}
    update = {"$set": update_data, "$inc": {"route_revision": 1}}
    if changed and booking.get("route_change"):
        update["$push"] = {"route_change_history": {"$each": [booking["route_change"]], "$slice": -100}}
    result = await db.bookings.update_one(query, update)
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Rechargez avant de réessayer.")
    updated_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if update_data:
        asyncio.create_task(
            _notify_admin_booking_alert(
                updated_booking or {**booking, **update_data},
                "booking_modified",
                reason=", ".join(key for key in update_data if key not in {"route_change"}),
                actor_name=user.get("name") or user.get("email"),
            )
        )
    return updated_booking


@api_router.get("/admin/waiting-rules")
async def get_waiting_rules(request: Request):
    await require_admin(request)
    return (await BookingOperations(db).rules()).model_dump(mode="json")


@api_router.put("/admin/waiting-rules")
async def save_waiting_rules(body: WaitingRules, request: Request):
    admin = await require_admin(request)
    result = await db.operational_settings.update_one(
        {"_id": "waiting"}, {"$set": {"rules": body.model_dump(mode="json"), "updated_by": admin["id"],
                                     "updated_at": datetime.now(timezone.utc)}}, upsert=True,
    )
    if getattr(result, "matched_count", 1) == 0 and getattr(result, "upserted_id", None) is None:
        raise HTTPException(409, "Barème d’attente non enregistré. Rechargez avant de réessayer.")
    return body.model_dump(mode="json")


@api_router.post("/bookings/{booking_id}/arrive")
async def arrive_at_booking(booking_id: str, request: Request):
    user, booking = await _get_course_for_user(booking_id, request)
    if user.get("role") not in {"driver", "admin"} or booking.get("driver_id") != user["id"]:
        raise HTTPException(403, "Seul le chauffeur affecté peut signaler son arrivée.")
    return await BookingOperations(db).arrive(booking, user["id"])


@api_router.post("/admin/bookings/{booking_id}/operations/{operation_id}/review")
async def review_booking_operation(booking_id: str, operation_id: str, body: OperationReview, request: Request):
    admin = await require_admin(request)
    return await BookingOperations(db).review(booking_id, operation_id, body, admin["id"])


async def _get_course_for_user(course_id: str, request: Request) -> Tuple[dict, dict]:
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": course_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Course non trouvée")

    role = user.get("role")
    if role == "admin":
        return user, booking
    if role == "driver" and booking.get("driver_id") == user.get("id"):
        return user, booking
    if role == "client" and booking.get("client_id") == user.get("id"):
        return user, booking

    raise HTTPException(status_code=403, detail="Accès refusé à cette course")


@api_router.patch("/courses/{course_id}/status", response_model=CourseStatusUpdateResponse)
async def update_course_status(course_id: str, payload: BookingStatusUpdate, request: Request):
    user, booking = await _get_course_for_user(course_id, request)
    previous_status = normalize_booking_status(booking.get("status"))
    next_status = normalize_booking_status(payload.status)

    role = user.get("role")
    if role != "admin":
        can_client_accept_quote = (
            role == "client"
            and next_status == "QUOTE_ACCEPTED"
            and previous_status == "QUOTE_SENT"
            and booking.get("client_id") == user.get("id")
        )
        if not can_client_accept_quote:
            raise HTTPException(status_code=403, detail="Seul l'administrateur peut effectuer cette transition")

    validate_booking_status_transition(previous_status, next_status)
    result = await db.bookings.update_one({
        "id": course_id, "status": booking["status"], "driver_id": booking.get("driver_id"),
        "waiting": booking.get("waiting"),
    }, {"$set": {
        "status": next_status, **(stop_waiting_fields(booking) if next_status != "ASSIGNED" else {}),
    }})
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Rechargez avant de réessayer.")
    await log_booking_status_transition(course_id, previous_status, next_status, user.get("id"))

    if next_status == "COMPLETED" and previous_status != "COMPLETED":
        updated_booking = await db.bookings.find_one({"id": course_id}, {"_id": 0})
        if updated_booking:
            try:
                await notify_booking_completed(updated_booking)
            except Exception as exc:
                logger.error("Failed to notify client for completed booking %s: %s", course_id, exc)
            await _notify_admin_booking_alert(
                updated_booking, "booking_completed",
                actor_name=user.get("name") or user.get("email"),
            )

    return CourseStatusUpdateResponse(message="Statut mis à jour", status=next_status)


@api_router.post("/courses/{course_id}/quote", response_model=CourseDocumentResponse)
async def create_course_quote(course_id: str, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": course_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Course non trouvée")

    current_status = normalize_booking_status(booking.get("status"))
    if current_status not in {"DRAFT", "QUOTE_SENT"}:
        raise HTTPException(status_code=400, detail="Le devis ne peut être généré que tant qu'il n'est pas accepté")

    settings = await get_commission_settings()
    await generate_and_store_document(booking, settings, "quote")
    document = await create_course_document(
        booking,
        "quote",
        "sent",
        created_by=admin.get("id"),
        url=f"/api/admin/quotes/{course_id}/pdf",
    )
    quote_update = {"$set": {"status": "QUOTE_SENT"}}
    if current_status == "DRAFT":
        quote_update["$unset"] = {"quote_email_sent_at": ""}
    await db.bookings.update_one({"id": course_id}, quote_update)
    await log_booking_status_transition(course_id, current_status, "QUOTE_SENT", admin.get("id"))
    if booking.get("client_email"):
        try:
            await send_quote_available_to_client(booking)
        except Exception as exc:
            logger.error("Failed to send quote email for booking %s: %s", course_id, exc)
    return CourseDocumentResponse(**document)


@api_router.post("/courses/{course_id}/order-form", response_model=CourseDocumentResponse)
async def create_course_order_form(course_id: str, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": course_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Course non trouvée")

    current_status = normalize_booking_status(booking.get("status"))
    if not status_at_or_after(current_status, "QUOTE_ACCEPTED"):
        raise HTTPException(status_code=400, detail="Le bon de commande nécessite un devis accepté")

    settings = await get_commission_settings()
    await generate_and_store_document(booking, settings, "order")
    document = await create_course_document(
        booking,
        "order_form",
        "issued",
        created_by=admin.get("id"),
        url=f"/api/driver/bookings/{course_id}/order-pdf",
    )

    if current_status == "QUOTE_ACCEPTED":
        await db.bookings.update_one({"id": course_id}, {"$set": {"status": "ORDER_ISSUED"}})
        await log_booking_status_transition(course_id, current_status, "ORDER_ISSUED", admin.get("id"))
    return CourseDocumentResponse(**document)


@api_router.post("/courses/{course_id}/invoice", response_model=CourseDocumentResponse)
async def create_course_invoice(course_id: str, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": course_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Course non trouvée")

    current_status = normalize_booking_status(booking.get("status"))
    ensure_client_invoice_available(booking)

    settings = await get_commission_settings()
    await generate_and_store_document(booking, settings, "invoice")
    document = await create_course_document(
        booking,
        "invoice",
        "issued",
        created_by=admin.get("id"),
        url=f"/api/client/invoices/{course_id}/pdf",
    )

    if current_status == "COMPLETED":
        await db.bookings.update_one({"id": course_id}, {"$set": {"status": "INVOICED"}})
        await log_booking_status_transition(course_id, current_status, "INVOICED", admin.get("id"))
    return CourseDocumentResponse(**document)


@api_router.get("/courses/{course_id}/documents", response_model=List[CourseDocumentResponse])
async def get_course_documents(course_id: str, request: Request):
    await _get_course_for_user(course_id, request)
    documents = await db.course_documents.find({"course_id": course_id}, {"_id": 0}).sort("updated_at", -1).to_list(100)
    return [CourseDocumentResponse(**doc) for doc in documents]

@api_router.get("/bookings/{booking_id}/comments")
async def get_booking_comments(booking_id: str, request: Request):
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Not found")
    role = user.get("role")
    if role == "client" and booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Access denied")
    if role == "driver" and booking.get("driver_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Access denied")
    comments = await db.booking_comments.find({"booking_id": booking_id}, {"_id": 0}).sort("created_at", 1).to_list(200)
    return comments

@api_router.post("/bookings/{booking_id}/comments")
async def add_booking_comment(booking_id: str, payload: dict, request: Request):
    user = await get_current_user(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Not found")
    role = user.get("role")
    if role == "client" and booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Access denied")
    if role == "driver" and booking.get("driver_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Access denied")
    comment_text = payload.get("comment", "").strip()
    if not comment_text:
        raise HTTPException(status_code=400, detail="Empty comment")
    comment = {
        "id": str(uuid.uuid4()),
        "booking_id": booking_id,
        "author_id": user["id"],
        "author_name": user.get("name", "Unknown"),
        "author_role": role,
        "comment": comment_text,
        "created_at": datetime.utcnow().isoformat()
    }
    await db.booking_comments.insert_one(comment)
    comment.pop("_id", None)
    return comment

# ==================== DRIVER ROUTES ====================

@api_router.get("/driver/bookings", response_model=List[BookingResponse])
async def get_driver_bookings(request: Request):
    user = await require_driver(request)
    bookings = await db.bookings.find(
        {
            "driver_id": user["id"],
            "status": {"$in": ["ASSIGNED", "IN_PROGRESS", "COMPLETED", "INVOICED", "PAID"]},
            "admin_deleted_at": {"$exists": False},
        },
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    return [BookingResponse(**b) for b in bookings]

@api_router.get("/driver/bookings/{booking_id}", response_model=BookingResponse)
async def get_driver_booking_detail(booking_id: str, request: Request):
    driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")
    return BookingResponse(**booking)

@api_router.get("/driver/bookings/{booking_id}/order-pdf")
async def download_driver_booking_order_pdf(booking_id: str, request: Request, token: Optional[str] = None):
    driver = None
    if token:
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        except jwt.PyJWTError:
            raise HTTPException(status_code=401, detail="Lien du bon de commande expiré ou invalide")
        if payload.get("type") != "driver_order_download" or payload.get("booking_id") != booking_id:
            raise HTTPException(status_code=403, detail="Lien de bon de commande invalide")
        driver = {"id": payload.get("driver_id")}
    else:
        driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if not driver.get("id") or booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à ce bon de commande")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "order")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=bon-de-commande-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.put("/driver/bookings/{booking_id}/status")
async def update_booking_status_driver(booking_id: str, status_update: BookingStatusUpdate, request: Request):
    user = await require_driver(request)

    booking = await db.bookings.find_one({
        "id": booking_id,
        "driver_id": user["id"],
        "admin_deleted_at": {"$exists": False},
    })
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    previous_status = booking.get("status")
    next_status = normalize_booking_status(status_update.status)
    validate_booking_status_transition(previous_status, next_status)

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "driver_id": user["id"],
            "status": previous_status,
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": {"status": next_status, **(stop_waiting_fields(booking) if next_status != "ASSIGNED" else {})}}
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course ou son affectation a changé. Actualisez la liste.")
    await log_booking_status_transition(booking_id, previous_status, next_status, user.get("id"))

    if next_status == "COMPLETED" and normalize_booking_status(previous_status) != "COMPLETED":
        updated_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        if updated_booking:
            try:
                await notify_booking_completed(updated_booking)
            except Exception as exc:
                logger.error("Failed to notify client for completed booking %s: %s", booking_id, exc)
            await _notify_admin_booking_alert(
                updated_booking, "booking_completed",
                actor_name=user.get("name") or user.get("email"),
            )

    return {"message": "Statut mis à jour", "status": next_status}

@api_router.put("/driver/availability")
async def update_driver_availability(request: Request, is_available: bool = True):
    user = await require_driver(request) 
    await db.users.update_one({"id": user["id"]}, {"$set": {"is_available": is_available}})
    return {"message": "Disponibilité mise à jour", "is_available": is_available}

@api_router.put("/driver/bookings/{booking_id}/cancel")
async def cancel_booking_driver(booking_id: str, payload: DriverCancellationRequest, request: Request):
    driver = await require_driver(request)

    booking = await db.bookings.find_one({"id": booking_id})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette réservation")

    if normalize_booking_status(booking.get("status")) != "ASSIGNED":
        raise HTTPException(status_code=400, detail="Vous ne pouvez annuler que les courses assignées non démarrées")

    update_data = {
        "status": booking.get("pre_assignment_status") if booking.get("pre_assignment_status") in {"QUOTE_ACCEPTED", "ORDER_ISSUED"} else "QUOTE_ACCEPTED",
        "driver_id": None,
        "driver_name": None,
        "driver_display_name": None,
        "pre_assignment_status": None,
        "assigned_at": None,
        "driver_cancellation_reason": payload.cancellation_reason,
        "cancellation_previous_status": booking.get("status")
    }
    if booking.get("waiting"):
        raise HTTPException(409, "L’attente a commencé. Contactez l’administrateur pour un remplacement.")

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "driver_id": driver["id"],
            "status": booking["status"],
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": update_data},
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course ou son affectation a changé. Actualisez la liste.")

    try:
        await send_driver_cancellation_to_admins(booking, driver, payload.cancellation_reason)
    except Exception as exc:
        logger.error("Failed to notify admins about driver cancellation for booking %s: %s", booking_id, exc)
    try:
        await send_cancellation_confirmation_to_driver(booking, payload.cancellation_reason)
    except Exception as exc:
        logger.error("Failed to notify withdrawn driver about cancellation for booking %s: %s", booking_id, exc)
    try:
        await send_reassignment_notice_to_client(booking, payload.cancellation_reason)
    except Exception as exc:
        logger.error("Failed to notify client about driver reassignment for booking %s: %s", booking_id, exc)
    return {
        "message": "Vous vous êtes retiré de cette course. Elle sera réassignée.",
        "status": update_data["status"],
        "driver_cancellation_reason": payload.cancellation_reason,
    }

# ==================== ADMIN ROUTES ====================

@api_router.get("/admin/stats", response_model=StatsResponse)
async def get_admin_stats(request: Request):
    await require_admin(request)

    active_booking = {"admin_deleted_at": {"$exists": False}}
    total_bookings = await db.bookings.count_documents(active_booking)
    pending_bookings = await db.bookings.count_documents({
        **active_booking,
        "status": "DRAFT",
        "$or": [
            {"payment_status": {"$exists": False}},
            {"payment_status": {"$ne": "pending"}},
        ]
    })
    assigned_bookings = await db.bookings.count_documents({
        **active_booking,
        "status": build_status_match_query("ASSIGNED"),
    })
    completed_bookings = await db.bookings.count_documents({
        **active_booking,
        "status": build_status_match_query("COMPLETED"),
    })
    total_clients = await db.users.count_documents({"role": "client"})
    total_drivers = await db.users.count_documents({"role": build_driver_role_query()})
    available_drivers = await db.users.count_documents({"role": build_driver_role_query(), "is_available": True})

    return StatsResponse(
        total_bookings=total_bookings,
        pending_bookings=pending_bookings,
        assigned_bookings=assigned_bookings,
        completed_bookings=completed_bookings,
        total_clients=total_clients,
        total_drivers=total_drivers,
        available_drivers=available_drivers
    )

@api_router.get("/admin/bookings", response_model=List[AdminBookingResponse])
async def get_all_bookings(request: Request, status: Optional[str] = None, include_unpaid_pending: bool = False):
    await require_admin(request)

    query = {"admin_deleted_at": {"$exists": False}}
    normalized_status = normalize_booking_status(status) if status else None
    if normalized_status:
        query["status"] = build_status_match_query(normalized_status)
    if not include_unpaid_pending:
        # Admin operational view: only courses in operational workflow (devis validé et après).
        if normalized_status in {"DRAFT", "QUOTE_SENT"}:
            query["status"] = "__none__"
        elif not normalized_status:
            query["status"] = {"$nin": ["DRAFT", "QUOTE_SENT"]}

    booking_count = await db.bookings.count_documents(query)
    bookings = await db.bookings.find(query, {"_id": 0}).sort("created_at", -1).to_list(
        max(1, booking_count)
    )
    for booking in bookings:
        booking["status"] = normalize_booking_status(booking.get("status")) or "DRAFT"
        enrich_booking_payment_tracking(booking)
    return [AdminBookingResponse(**b) for b in bookings]

@api_router.get("/admin/bookings/{booking_id}", response_model=AdminBookingResponse)
async def get_admin_booking_detail(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    booking["status"] = normalize_booking_status(booking.get("status")) or "DRAFT"
    enrich_booking_payment_tracking(booking)
    return AdminBookingResponse(**booking)


@api_router.get("/admin/bookings/{booking_id}/status-history")
async def get_admin_booking_status_history(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"_id": 0, "id": 1},
    )
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    history = await db.booking_status_history.find(
        {"course_id": booking_id},
        {"_id": 0},
    ).sort("changed_at", -1).to_list(200)
    return history


@api_router.delete("/admin/bookings/{booking_id}")
async def delete_admin_booking(booking_id: str, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    session_id = booking.get("stripe_checkout_session_id")
    if session_id:
        _ensure_stripe_configured()
        try:
            stripe_session = stripe.checkout.Session.retrieve(session_id)
            stripe_status = _normalized_stripe_value(stripe_session, "status")
            if _is_paid_checkout_session(stripe_session):
                pass
            elif stripe_status == "open":
                stripe.checkout.Session.expire(session_id)
            elif stripe_status != "expired":
                raise HTTPException(
                    status_code=409,
                    detail="Cette session Stripe est encore en traitement. Réessayez après sa finalisation.",
                )
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Failed to expire Stripe session before deleting booking %s: %s", booking_id, exc)
            raise HTTPException(
                status_code=409,
                detail="Impossible de sécuriser la session Stripe. La course n’a pas été supprimée.",
            )

    expected = {
        "id": booking_id,
        "status": booking.get("status"),
        "payment_status": booking.get("payment_status"),
        "stripe_checkout_session_id": booking.get("stripe_checkout_session_id"),
        "admin_deleted_at": {"$exists": False},
    }
    now = datetime.now(timezone.utc)
    result = await db.bookings.update_one(
        expected,
        {
            "$set": {
                "admin_deleted_at": now,
                "admin_deleted_by": admin.get("id") or admin.get("email"),
                "admin_deleted_reason": "Suppression manuelle depuis la liste des courses",
            },
        },
    )
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="La course a changé. Actualisez puis réessayez.")
    logger.warning(
        "Booking %s hidden by administrator %s",
        booking_id,
        admin.get("id") or admin.get("email") or "unknown",
    )
    return {"message": "Course retirée de la liste"}


@api_router.post("/admin/bookings/{booking_id}/assign-self")
async def admin_assign_self(booking_id: str, request: Request, body: AdminAssignSelfRequest = None):
    """Admin assigns themselves to a booking and marks it as fulfilled_by_admin (no commission)."""
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if normalize_booking_status(booking.get("status")) not in ["QUOTE_ACCEPTED", "ORDER_ISSUED"]:
        raise HTTPException(status_code=400, detail="L'auto-affectation admin est possible uniquement après validation du devis")

    assigned_at = datetime.now(timezone.utc)
    driver_display_name_input = body.driver_display_name if body else ""
    driver_display_name = (
        driver_display_name_input.strip()
        if isinstance(driver_display_name_input, str) and driver_display_name_input.strip()
        else admin["name"]
    )
    update_fields = {
        "driver_id": admin["id"],
        "driver_name": admin["name"],
        "driver_display_name": driver_display_name,
        "status": "ASSIGNED",
        "pre_assignment_status": normalize_booking_status(booking.get("status")),
        "assigned_at": assigned_at,
        "fulfilled_by_admin": True,
        "commission_override": 0.0,
    }

    if body is not None and body.vehicle_id:
        vehicle = await db.admin_vehicles.find_one({"id": body.vehicle_id})
        if vehicle:
            update_fields["admin_vehicle_plate"] = vehicle["plate"]
            update_fields["admin_vehicle_model"] = vehicle["model"]
            update_fields["admin_vehicle_brand"] = vehicle["brand"]

    await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": update_fields}
    )
    await log_booking_status_transition(
        booking_id, booking.get("status"), "ASSIGNED", admin.get("id")
    )
    updated = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    await send_driver_assigned_to_client(updated, {
        "name": updated.get("driver_display_name") or admin.get("name"),
        "phone": admin.get("phone"),
        "email": admin.get("email"),
        "vehicle_brand": updated.get("admin_vehicle_brand"),
        "vehicle_model": updated.get("admin_vehicle_model"),
        "vehicle_plate": updated.get("admin_vehicle_plate"),
    })
    return BookingResponse(**updated)


@api_router.put("/admin/bookings/{booking_id}/status")
async def update_booking_status_admin(booking_id: str, status_update: BookingStatusUpdate, request: Request):
    admin = await require_admin(request)

    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    if booking.get("driver_id") != admin["id"] or booking.get("fulfilled_by_admin") is not True:
        raise HTTPException(
            status_code=403,
            detail="Seul l'admin affecté à cette course peut la démarrer ou la clôturer",
        )

    previous_status = booking.get("status")
    next_status = normalize_booking_status(status_update.status)
    validate_booking_status_transition(previous_status, next_status)

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "driver_id": admin["id"],
            "status": previous_status,
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": {"status": next_status, **(stop_waiting_fields(booking) if next_status != "ASSIGNED" else {})}}
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Rechargez avant de réessayer.")
    await log_booking_status_transition(booking_id, previous_status, next_status, admin.get("id"))

    if next_status == "COMPLETED" and normalize_booking_status(previous_status) != "COMPLETED":
        updated_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        if updated_booking:
            try:
                await notify_booking_completed(updated_booking)
            except Exception as exc:
                logger.error("Failed to notify client for completed booking %s: %s", booking_id, exc)
            await _notify_admin_booking_alert(
                updated_booking, "booking_completed",
                actor_name=admin.get("name") or admin.get("email"),
            )

    return {"message": "Statut mis à jour", "status": next_status}

async def _send_admin_booking_notification(booking: dict, is_guest: bool, payment_mode: str) -> None:
    """Send booking notification or guest invitation when admin creates a booking."""
    try:
        client_email = booking.get("client_email")
        client_name = booking.get("client_name", "Client")
        if not client_email:
            return

        price_label = f"{float(booking['estimated_price']):.2f} €" if booking.get("estimated_price") is not None else "À définir"
        distance_label = f"{float(booking['distance_km']):.1f} km" if booking.get("distance_km") is not None else "-"

        trip_rows = f"""
  <tr><td style="padding:6px 0;color:#A1A1AA;">Référence</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(booking_short_reference(booking.get('id')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Date</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_date', '')))} à {html_escape(str(booking.get('pickup_time', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Départ</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('pickup_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Arrivée</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(str(booking.get('dropoff_address', '')))}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Distance</td><td style="padding:6px 0;color:#FAFAFA;">{html_escape(distance_label)}</td></tr>
  <tr><td style="padding:6px 0;color:#A1A1AA;">Prix estimé</td><td style="padding:6px 0;color:#D4AF37;">{html_escape(price_label)}</td></tr>
"""

        if is_guest:
            subject = f"Invitation Econnect VTC - Course #{booking_short_reference(booking.get('id'))} réservée en votre nom"
            register_url = f"{FRONTEND_URL}/fr/register"
            body_html = f"""
<p style="margin:0 0 12px 0;">Bonjour <strong>{html_escape(client_name)}</strong>,</p>
<p style="margin:0 0 12px 0;">Une course a été réservée en votre nom par notre équipe :</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
{trip_rows}
</table>
<p style="margin:0 0 12px 0;">Pour consulter et valider cette course, créez votre compte Econnect VTC en cliquant sur le bouton ci-dessous.</p>
<p style="margin:0 0 12px 0;font-size:13px;color:#A1A1AA;">
  Après inscription, connectez-vous avec l'adresse email <strong>{html_escape(client_email)}</strong> pour retrouver votre course.
</p>
"""
            html_content = build_email_html(
                title="Course réservée - Créez votre compte",
                body_html=body_html,
                cta_label="Créer mon compte Econnect VTC",
                cta_url=register_url,
            )
            await send_notification_email(
                client_email,
                subject,
                html_content,
                template_key=TEMPLATE_KEY_ADMIN_MESSAGE,
                template_params={
                    "CLIENT_NAME": client_name,
                    "CLIENT_EMAIL": client_email,
                    "BOOKING_ID": booking_short_reference(booking.get("id")),
                    "BOOKING_REFERENCE": booking_short_reference(booking.get("id")),
                    "PICKUP_DATE": booking.get("pickup_date"),
                    "PICKUP_TIME": booking.get("pickup_time"),
                    "PICKUP_ADDRESS": booking.get("pickup_address"),
                    "DROPOFF_ADDRESS": booking.get("dropoff_address"),
                    "DISTANCE_KM": distance_label,
                    "AMOUNT": price_label,
                    "REGISTER_URL": register_url,
                },
            )
        else:
            pickup_date = html_escape(str(booking.get('pickup_date', '')))
            pickup_time = html_escape(str(booking.get('pickup_time', '')))
            subject = f"Nouvelle course créée #{booking_short_reference(booking.get('id'))} - {pickup_date} à {pickup_time}"
            payment_note = (
                '<p style="margin:0 0 12px 0;color:#D4AF37;">Le règlement sera demandé ultérieurement par votre conseiller.</p>'
                if payment_mode == "deferred"
                else '<p style="margin:0 0 12px 0;">Votre conseiller vous contactera pour le règlement.</p>'
            )
            body_html = f"""
<p style="margin:0 0 12px 0;">Bonjour <strong>{html_escape(client_name)}</strong>,</p>
<p style="margin:0 0 12px 0;">Une course a été créée pour vous :</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;margin-bottom:16px;">
{trip_rows}
</table>
{payment_note}
"""
            html_content = build_email_html(
                title="Nouvelle course créée",
                body_html=body_html,
                cta_label="Voir mes réservations",
                cta_url=f"{FRONTEND_URL}/fr/client/bookings",
            )
            await send_notification_email(
                client_email,
                subject,
                html_content,
                template_key=TEMPLATE_KEY_BOOKING_CREATED,
                template_params={
                    "CLIENT_NAME": client_name,
                    "BOOKING_ID": booking_short_reference(booking.get("id")),
                    "BOOKING_REFERENCE": booking_short_reference(booking.get("id")),
                    "PICKUP_DATE": booking.get("pickup_date"),
                    "PICKUP_TIME": booking.get("pickup_time"),
                    "PICKUP_ADDRESS": booking.get("pickup_address"),
                    "DROPOFF_ADDRESS": booking.get("dropoff_address"),
                    "DISTANCE_KM": distance_label,
                    "AMOUNT": price_label,
                    "PAYMENT_MODE": payment_mode,
                    "BOOKING_URL": f"{FRONTEND_URL}/fr/client/bookings",
                },
            )
    except Exception as exc:
        logger.error("_send_admin_booking_notification failed: %s", exc)


@api_router.post("/admin/bookings", response_model=BookingResponse)
async def create_admin_booking(booking: AdminBookingCreate, request: Request):
    await require_admin(request)
    require_booking_coordinates(booking)

    # Look up client by email to link client_id
    existing_client = await db.users.find_one({"email": booking.client_email, "role": "client"})
    client_id = existing_client["id"] if existing_client else None
    is_guest = client_id is None

    vehicle_category_name = None
    if booking.vehicle_category_id:
        category = await resolve_vehicle_category_document(
            booking.vehicle_category_id,
            active_only=True,
        )
        if category:
            vehicle_category_name = category["name"]
            booking.vehicle_category_id = vehicle_category_reference_id(category)

    payment_mode = booking.payment_mode or "deferred"
    payment_method = normalize_payment_method_code(booking.payment_method)
    payment_status = normalize_payment_status_code(booking.payment_status) or "pending"
    payment_completed_at = datetime.now(timezone.utc) if payment_status == "paid" else None

    booking_doc = {
        "id": str(uuid.uuid4()),
        "client_id": client_id,
        "client_name": booking.client_name,
        "client_email": booking.client_email,
        "client_phone": booking.client_phone,
        "pickup_address": booking.pickup_address,
        "dropoff_address": booking.dropoff_address,
        "pickup_lat": booking.pickup_lat,
        "pickup_lng": booking.pickup_lng,
        "dropoff_lat": booking.dropoff_lat,
        "dropoff_lng": booking.dropoff_lng,
        "pickup_date": booking.pickup_date,
        "pickup_time": booking.pickup_time,
        "transfer_type": booking.transfer_type,
        "vehicle_category_id": booking.vehicle_category_id,
        "vehicle_category_name": vehicle_category_name,
        "distance_km": booking.distance_km,
        "duration_minutes": booking.duration_minutes,
        "estimated_price": booking.estimated_price,
        "notes": booking.notes,
        "disposition_hours": booking.disposition_hours,
        "passenger_count": booking.passenger_count,
        "baby_seat_count": booking.baby_seat_count,
        "adult_count": booking.adult_count,
        "child_count": booking.child_count,
        "infant_count": booking.infant_count,
        "booster_seat_count": booking.booster_seat_count,
        "status": "QUOTE_ACCEPTED",
        "payment_status": payment_status,
        "payment_method": payment_method,
        "payment_mode": payment_mode,
        "payment_completed_at": payment_completed_at,
        "stripe_checkout_session_id": None,
        "stripe_payment_intent_id": None,
        "paid_amount": booking.estimated_price if payment_status == "paid" else None,
        "paid_currency": "eur" if payment_status == "paid" else None,
        "manual_payments": [],
        "driver_id": None,
        "driver_name": None,
        "driver_display_name": None,
        "commission_override": None,
        "fulfilled_by_admin": None,
        "cancellation_reason": None,
        "driver_cancellation_reason": None,
        "cancellation_previous_status": None,
        "refund_amount": None,
        "refunded_at": None,
        "stripe_refund_id": None,
        "refund_status": None,
        "refund_currency": None,
        "refund_initiated_by": None,
        "created_at": datetime.now(timezone.utc),
        "assigned_at": None
    }

    await db.bookings.insert_one(booking_doc)
    booking_doc.pop("_id", None)
    await _notify_admin_booking_alert(
        booking_doc,
        "new_booking",
        actor_name="Administration",
    )

    # Send notification email to client
    asyncio.create_task(
        _send_admin_booking_notification(booking_doc, is_guest=is_guest, payment_mode=payment_mode)
    )

    enrich_booking_payment_tracking(booking_doc)
    return BookingResponse(**booking_doc)

@api_router.put("/admin/bookings/{booking_id}/assign")
async def assign_booking_to_driver(booking_id: str, assign_data: AssignBooking, request: Request):
    admin = await require_admin(request)

    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    status = normalize_booking_status(booking.get("status"))
    replacing = assign_data.expected_driver_id is not None
    if replacing:
        if booking.get("waiting"):
            raise HTTPException(409, "L’attente a commencé : contactez le chauffeur avant de modifier cette course.")
        if status != "ASSIGNED" or booking.get("driver_id") != assign_data.expected_driver_id or booking.get("fulfilled_by_admin"):
            raise HTTPException(409, "L’affectation a changé ou la course ne peut plus être réaffectée.")
        if assign_data.driver_id == assign_data.expected_driver_id:
            raise HTTPException(400, "Choisissez un autre chauffeur.")
    elif status not in {"QUOTE_ACCEPTED", "ORDER_ISSUED"}:
        raise HTTPException(status_code=400, detail="La course doit être validée (devis accepté) avant assignation")

    driver = await db.users.find_one({"id": assign_data.driver_id, "role": build_driver_role_query()})
    if not driver:
        raise HTTPException(status_code=404, detail="Chauffeur non trouvé")
    if not driver.get("is_available", True):
        raise HTTPException(409, "Ce chauffeur n’est plus disponible.")

    update_fields = {
        "driver_id": driver["id"],
        "driver_name": driver["name"],
        "driver_display_name": driver["name"],
        "status": "ASSIGNED",
        "assigned_at": datetime.now(timezone.utc),
    }
    if not replacing:
        update_fields["pre_assignment_status"] = status
    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "status": booking["status"],
            "driver_id": booking.get("driver_id"),
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": update_fields},
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course ou son affectation a changé. Actualisez la liste.")
    await log_booking_status_transition(
        booking_id, booking.get("status"), "ASSIGNED", admin.get("id")
    )
    updated_booking = {**booking, **update_fields}
    try:
        settings = await get_commission_settings()
        await generate_and_store_document(updated_booking, settings, "order")
    except (HTTPException, OSError, PyMongoError, RuntimeError, ValueError):
        logger.exception("Could not prepare order document after assignment for booking %s", booking_id)
        return {
            "message": "Affectation enregistrée, mais le bon de commande et les notifications n’ont pas pu être préparés.",
            "driver_name": driver["name"],
            "warning": True,
        }

    # Get client info
    client = {}
    if booking.get("client_id"):
        client = await db.users.find_one({"id": booking.get("client_id")}) or {}
    client = {
        **client,
        "name": client.get("name") or booking.get("client_name"),
        "phone": client.get("phone") or booking.get("client_phone"),
        "email": client.get("email") or booking.get("client_email"),
    }
    order_download_url = driver_order_download_url(booking_id, driver["id"], str(request.base_url))

    # Send email notification to driver
    client_email_sent = await send_driver_assigned_to_client(updated_booking, driver)
    driver_email_sent = await send_booking_notification_to_driver(
        driver, updated_booking, client, order_download_url
    )

    return {
        "message": "Chauffeur remplacé avec succès" if replacing else "Course assignée avec succès",
        "driver_name": driver["name"],
        "client_email_sent": client_email_sent,
        "driver_email_sent": driver_email_sent,
        "email_warning": not (client_email_sent and driver_email_sent),
    }

@api_router.put("/admin/bookings/{booking_id}/receive")
async def receive_booking(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if normalize_booking_status(booking.get("status")) != "DRAFT":
        raise HTTPException(status_code=400, detail="Seules les courses en brouillon peuvent être réceptionnées")

    await db.bookings.update_one({"id": booking_id}, {"$set": {"status": "QUOTE_ACCEPTED"}})
    return {"message": "Course validée", "status": "QUOTE_ACCEPTED"}

@api_router.put("/admin/bookings/{booking_id}/commission")
async def update_booking_commission(booking_id: str, payload: BookingCommissionUpdate, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("financial_snapshot"):
        raise HTTPException(409, "Commission figée sur facture émise ; utilisez un document correctif")

    await db.bookings.update_one(
        {"id": booking_id},
        {"$set": {"commission_override": payload.commission_override}}
    )
    return {"message": "Commission ajustée", "commission_override": payload.commission_override}

@api_router.get("/admin/bookings/{booking_id}/charge-draft")
async def get_admin_charge_draft(booking_id: str, request: Request):
    await require_admin(request)
    if not await db.bookings.find_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"_id": 0, "id": 1},
    ):
        raise HTTPException(404, "Réservation non trouvée")
    return await ChargeDrafts(db.charge_drafts).get(booking_id)


@api_router.put("/admin/bookings/{booking_id}/charge-draft")
async def save_admin_charge_draft(booking_id: str, payload: ChargeDraftUpdate, request: Request):
    admin = await require_admin(request)
    if not await db.bookings.find_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"_id": 0, "id": 1},
    ):
        raise HTTPException(404, "Réservation non trouvée")
    return await ChargeDrafts(db.charge_drafts).save(booking_id, payload, admin["id"])


@api_router.get("/admin/billing-capabilities")
async def get_admin_billing_capabilities(request: Request):
    await require_admin(request)
    return await billing_capabilities(db)


async def require_supplementary_booking(booking_id: str) -> dict:
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(404, "Réservation non trouvée")
    return booking


@api_router.get("/admin/bookings/{booking_id}/supplementary-invoices")
async def get_admin_supplementary_invoices(booking_id: str, request: Request):
    await require_admin(request)
    booking = await require_supplementary_booking(booking_id)
    state = await SupplementaryLedger(db.charge_drafts).state(booking_id)
    original = await db.invoices.find_one(
        {"booking_id": booking_id, "type": "invoice"},
        {"_id": 0, "client_name": 1, "client": 1, "charge_snapshot.client": 1},
    )
    archived_client = (
        ((original or {}).get("charge_snapshot") or {}).get("client")
        or (original or {}).get("client")
        or {}
    )
    state["billing_client"] = {
        "name": archived_client.get("name") or (original or {}).get("client_name") or booking.get("client_name") or "",
        "address": (
            archived_client.get("address")
            or booking.get("client_billing_address")
            or booking.get("billing_address")
            or booking.get("client_address")
            or ""
        ),
    }
    return state


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices")
async def issue_admin_supplementary_invoice(booking_id: str, payload: SupplementaryIssue, request: Request):
    admin = await require_admin(request)
    booking = await require_supplementary_booking(booking_id)
    settings = await get_commission_settings()
    fulfilled_by_admin = bool(booking.get("fulfilled_by_admin"))
    if fulfilled_by_admin:
        issuer = {
            "name": settings.get("company_name"), "address": settings.get("company_address"),
            "siret": settings.get("company_siret"),
            "vat_number": settings.get("company_vat_number") or settings.get("company_tva_number"),
        }
    else:
        driver = await get_document_driver_profile(booking)
        if not driver:
            raise HTTPException(422, "Affectez un chauffeur avec ses coordonnées de facturation complètes")
        # A partner's legal identity must never fall back to the operator's.
        issuer = {
            "name": driver.get("company_name") or driver.get("name"),
            "address": driver.get("company_address") or driver.get("address"),
            "siret": driver.get("company_siret"),
            "vat_number": driver.get("company_vat_number") or driver.get("company_tva_number"),
        }
    return await issue_supplementary_invoice(
        db, booking_id, revision=payload.revision, request_id=str(payload.request_id),
        issuer=issuer, client=payload.client.model_dump(), due_date=payload.due_date.isoformat(),
        actor_id=admin["id"], commission_rate=Decimal(str(settings["commission_rate"])),
        driver_id=None if fulfilled_by_admin else booking.get("driver_id"),
        fulfilled_by_admin=fulfilled_by_admin, booking_reference=booking_short_reference(booking_id),
        operator={"name": settings.get("company_name"), "address": settings.get("company_address"),
                  "siret": settings.get("company_siret"), "vat_number": settings.get("company_vat_number")},
        commission_vat_rate=Decimal(str(settings["tva_commission_rate"])),
    )


@api_router.post("/admin/bookings/{booking_id}/initial-invoice-with-charges")
async def issue_admin_initial_with_charges(booking_id: str, payload: InitialChargeIssue, request: Request):
    admin = await require_admin(request)
    booking = await require_supplementary_booking(booking_id)
    settings = await get_commission_settings()
    operator = {"name": settings.get("company_name"), "address": settings.get("company_address"),
                "siret": settings.get("company_siret"), "vat_number": settings.get("company_vat_number")}
    if booking.get("fulfilled_by_admin") or payload.operator_only:
        issuer = operator
    else:
        driver = await get_document_driver_profile(booking)
        if not driver:
            raise HTTPException(422, "Coordonnées de facturation du chauffeur manquantes")
        issuer = {"name": driver.get("company_name") or driver.get("name"),
                  "address": driver.get("company_address") or driver.get("address"),
                  "siret": driver.get("company_siret"), "vat_number": driver.get("company_vat_number")}
    base = compute_financial_breakdown(
        booking.get("estimated_price") or 0, settings["commission_rate"], get_client_tva_rate_for_booking(booking),
        settings["tva_commission_rate"], booking.get("commission_override"), bool(booking.get("fulfilled_by_admin")),
    )
    return await issue_initial_with_charges(
        db, booking_id, payload, admin["id"], issuer=issuer, operator=operator,
        commission_rate=Decimal(str(settings["commission_rate"])),
        commission_vat_rate=Decimal(str(settings["tva_commission_rate"])),
        client_vat_rate=Decimal(str(get_client_tva_rate_for_booking(booking))), base_breakdown=base,
        expected_booking=booking,
    )


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/credit")
async def credit_admin_supplementary(booking_id: str, invoice_id: str, payload: CreditRequest, request: Request):
    admin = await require_admin(request)
    await require_supplementary_booking(booking_id)
    return await credit_invoice(db, booking_id, invoice_id, payload, admin["id"])


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/refund/{payment_id}")
async def refund_admin_supplementary(
    booking_id: str, invoice_id: str, payment_id: str, payload: BillingRequest, request: Request,
):
    admin = await require_admin(request)
    await require_supplementary_booking(booking_id)
    invoice = await invoice_record(db, booking_id, invoice_id)
    payment = next((item for item in invoice["payments"] if item["request_id"] == payment_id), None)
    if payment and payment.get("payment_intent"):
        _ensure_stripe_configured()
    return await refund_payment(db, booking_id, invoice_id, payment_id, payload.request_id, admin["id"], stripe_api=stripe)


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/email/{kind}")
async def email_admin_supplementary(booking_id: str, invoice_id: str, kind: str, request: Request):
    await require_admin(request)
    booking = await require_supplementary_booking(booking_id)
    return await send_billing_email(
        db, booking_id, invoice_id, recipient=booking.get("client_email"), send=send_notification_email, kind=kind,
    )


class BillingEmailResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sent: bool
    evidence: str = Field(min_length=5, max_length=600)


class BillingCheckoutResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=4, max_length=255, pattern=r"^cs_[A-Za-z0-9_]+$")


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/resolve-checkout")
async def resolve_admin_billing_checkout(
    booking_id: str, invoice_id: str, payload: BillingCheckoutResolution, request: Request,
):
    await require_admin(request)
    await require_supplementary_booking(booking_id)
    _ensure_stripe_configured()
    return await resolve_checkout(db, booking_id, invoice_id, payload.session_id, stripe)


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/email/{kind}/resolve")
async def resolve_admin_billing_email(
    booking_id: str, invoice_id: str, kind: str, payload: BillingEmailResolution, request: Request,
):
    admin = await require_admin(request)
    await require_supplementary_booking(booking_id)
    if kind not in {"invoice", "credit"}:
        raise HTTPException(422, "Type de courriel invalide")
    field = "email" if kind == "invoice" else "credit_email"
    def resolve(invoice):
        state = invoice.get(field, {})
        if state.get("status") not in {"sending", "unknown"}:
            raise HTTPException(409, "Aucun envoi incertain à résoudre")
        if state.get("status") == "sending":
            started = state["started_at"]
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - started < timedelta(minutes=30):
                raise HTTPException(409, "Envoi encore en cours ; attendez avant la vérification manuelle")
        invoice.setdefault("email_resolutions", []).append({
            "kind": kind, "previous": dict(state), "sent": payload.sent, "evidence": payload.evidence,
            "resolved_by": admin["id"], "resolved_at": datetime.now(timezone.utc),
        })
        state.update(status="sent" if payload.sent else "retry_allowed")
        return {"status": state["status"]}
    return await change_invoice(db, booking_id, invoice_id, resolve)


async def authorized_billing_invoice(booking_id, invoice_id, request):
    user = await get_current_user(request)
    booking = await require_supplementary_booking(booking_id)
    invoice = await invoice_record(db, booking_id, invoice_id)
    role = user.get("role")
    if role == "admin":
        return user, booking, invoice
    if role == "client" and booking.get("client_id") == user["id"]:
        return user, booking, invoice
    if role in {"driver", "chauffeur"} and invoice.get("driver_id") == user["id"]:
        return {**user, "role": "driver"}, booking, invoice
    raise HTTPException(403, "Accès refusé à cette facture")


@api_router.get("/billing/bookings/{booking_id}/invoices")
async def list_client_supplementary(booking_id: str, request: Request):
    user = await get_current_user(request)
    booking = await require_supplementary_booking(booking_id)
    if user.get("role") != "client" or booking.get("client_id") != user["id"]:
        raise HTTPException(403, "Accès client requis pour cette réservation")
    invoices = await SupplementaryLedger(db.charge_drafts).list_issued(booking_id)
    return [public_invoice(invoice, "client") for invoice in invoices]


@api_router.get("/billing/bookings/{booking_id}/invoices/{invoice_id}/documents/{kind}")
async def download_billing_document(booking_id: str, invoice_id: str, kind: str, request: Request):
    user, _, invoice = await authorized_billing_invoice(booking_id, invoice_id, request)
    allowed = {"invoice", "credit"} if user["role"] == "client" else {"driver", "commission", "commission-credit"} if user["role"] == "driver" else {"invoice", "credit", "driver", "commission", "commission-credit"}
    if kind not in allowed:
        raise HTTPException(403, "Document non accessible à ce compte")
    if kind == "invoice":
        if invoice.get("is_initial"):
            initial = await db.invoices.find_one({"id": invoice_id, "booking_id": booking_id})
            pdf = initial["pdf_snapshot"]
        else:
            pdf = await SupplementaryLedger(db.charge_drafts).get_pdf(booking_id, invoice_id)
    else:
        document = await db.billing_documents.find_one({"_id": f"{invoice_id}:{kind}"})
        if not document:
            raise HTTPException(404, "Document archivé introuvable")
        pdf = document["pdf"]
    return Response(content=pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{kind}-{invoice["invoice_number"]}.pdf"',
    })


@api_router.post("/billing/bookings/{booking_id}/invoices/{invoice_id}/checkout")
async def create_supplementary_checkout(booking_id: str, invoice_id: str, payload: BillingRequest, request: Request):
    user, booking, _ = await authorized_billing_invoice(booking_id, invoice_id, request)
    if user["role"] != "client":
        raise HTTPException(403, "Paiement réservé au client de la facture")
    _ensure_stripe_configured()
    return await checkout_invoice(
        db, booking_id, invoice_id, payload.request_id, stripe_api=stripe,
        frontend_url=FRONTEND_URL, client_email=booking.get("client_email"),
    )


@api_router.post("/billing/bookings/{booking_id}/invoices/{invoice_id}/sync-payment")
async def sync_supplementary_checkout(booking_id: str, invoice_id: str, request: Request):
    user, _, _ = await authorized_billing_invoice(booking_id, invoice_id, request)
    if user["role"] not in {"client", "admin"}:
        raise HTTPException(403, "Vérification réservée au client ou à l’administrateur")
    _ensure_stripe_configured()
    invoice = await sync_checkout(db, booking_id, invoice_id, stripe)
    return invoice if user["role"] == "admin" else public_invoice(invoice, "client")


@api_router.get("/admin/financial/supplementary")
async def admin_supplementary_report(request: Request, driver_id: Optional[str] = None):
    await require_admin(request)
    return await supplementary_report(db, driver_id=driver_id)


@api_router.get("/driver/supplementary-invoices")
async def driver_supplementary_report(request: Request):
    driver = await require_driver(request)
    report = await supplementary_report(db, driver_id=driver["id"])
    async for initial in db.invoices.find(
        {"type": "invoice", "charge_snapshot.driver_id": driver["id"]}, {"pdf_snapshot": 0},
    ):
        report["invoices"].append({**initial["charge_snapshot"], "is_initial": True, "paid_cents": 0})
    return {"totals": {key: report["totals"][key] for key in ("driver_cents", "commission_cents")},
            "invoices": [public_invoice(invoice, "driver") for invoice in report["invoices"]]}


@api_router.post("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/payments")
async def record_admin_supplementary_payment(
    booking_id: str, invoice_id: str, payload: SupplementaryPayment, request: Request,
):
    admin = await require_admin(request)
    await require_supplementary_booking(booking_id)
    return await SupplementaryLedger(db.charge_drafts).record_payment(
        booking_id, invoice_id, revision=payload.revision, request_id=str(payload.request_id),
        amount_cents=payload.amount_cents, actor_id=admin["id"],
    )


@api_router.get("/admin/bookings/{booking_id}/supplementary-invoices/{invoice_id}/pdf")
async def download_admin_supplementary_pdf(booking_id: str, invoice_id: str, request: Request):
    await require_admin(request)
    await require_supplementary_booking(booking_id)
    pdf = await SupplementaryLedger(db.charge_drafts).get_pdf(booking_id, invoice_id)
    return Response(
        content=pdf, media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=facture-complementaire.pdf"},
    )


@api_router.post("/admin/bookings/{booking_id}/payment-received", response_model=BookingResponse)
async def record_admin_booking_payment(booking_id: str, payload: BookingManualPaymentUpdate, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if payload.amount <= 0:
        raise HTTPException(status_code=400, detail="Le montant reçu doit être supérieur à 0")
    if normalize_booking_status(booking.get("status")) not in {"COMPLETED", "INVOICED", "PAID"}:
        raise HTTPException(status_code=400, detail="Le paiement client ne peut être enregistré qu'après une course terminée")

    try:
        total_amount = round_amount(float(booking.get("estimated_price")))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Le total de la facture client est indisponible")
    if total_amount <= 0:
        raise HTTPException(status_code=400, detail="Le total de la facture client est invalide")

    current_paid_amount = resolve_client_paid_amount(booking) or 0.0
    received_amount = round_amount(float(payload.amount))
    if received_amount <= 0:
        raise HTTPException(status_code=400, detail="Le montant reçu doit être supérieur à 0")

    new_paid_amount = round_amount(current_paid_amount + received_amount)
    if new_paid_amount > total_amount:
        raise HTTPException(status_code=400, detail=f"Le paiement dépasse le solde restant ({round_amount(total_amount - current_paid_amount):.2f} €)")

    paid_at = datetime.now(timezone.utc)
    payment_status = "paid" if new_paid_amount >= total_amount else "partially_paid"
    manual_payments = normalize_manual_payments(booking.get("manual_payments"))
    note = payload.note.strip() if isinstance(payload.note, str) and payload.note.strip() else None
    manual_payments.append({
        "amount": received_amount,
        "paid_at": paid_at,
        "admin_id": admin.get("id"),
        "admin_name": admin.get("name"),
        "admin_email": admin.get("email"),
        "note": note,
    })

    update_data = {
        "paid_amount": total_amount if payment_status == "paid" else new_paid_amount,
        "paid_currency": booking.get("paid_currency") or "EUR",
        "payment_status": payment_status,
        "payment_completed_at": paid_at if payment_status == "paid" else None,
        "manual_payments": manual_payments,
    }
    payment_update = await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": update_data},
    )
    if payment_update.matched_count != 1:
        raise HTTPException(status_code=409, detail="La course a changé. Actualisez puis réessayez.")

    updated_booking = {**booking, **update_data}
    enrich_booking_payment_tracking(updated_booking)
    return BookingResponse(**updated_booking)

@api_router.put("/admin/bookings/{booking_id}/cancellation")
async def handle_booking_cancellation(booking_id: str, payload: BookingCancellationDecision, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if normalize_booking_status(booking.get("status")) != "cancellation_requested":
        raise HTTPException(status_code=400, detail="Cette réservation n'a pas de demande d'annulation en attente")

    if payload.approved:
        await require_cancellation_billing_choice(booking, payload.retain_supplementary_invoices)
        refund_trace = await _refund_booking_payment(
            booking=booking,
            amount=payload.refund_amount,
            initiated_by="admin_decision"
        )
        resolved_payment_status = booking.get("payment_status")
        if refund_trace.get("refund_status") == "succeeded":
            resolved_payment_status = _resolve_refund_payment_status(booking, refund_trace.get("refund_amount")) or booking.get("payment_status")
        result = await db.bookings.update_one(
            {
                "id": booking_id,
                "status": booking["status"],
                "waiting": booking.get("waiting"),
                "admin_deleted_at": {"$exists": False},
            },
            {"$set": {
                "status": "cancelled",
                **stop_waiting_fields(booking),
                "refund_amount": refund_trace.get("refund_amount"),
                "refunded_at": refund_trace.get("refunded_at"),
                "stripe_refund_id": refund_trace.get("stripe_refund_id"),
                "refund_status": refund_trace.get("refund_status"),
                "refund_currency": refund_trace.get("refund_currency"),
                "refund_initiated_by": refund_trace.get("refund_initiated_by"),
                "payment_status": resolved_payment_status,
            }}
        )
        if result.matched_count != 1:
            raise HTTPException(409, "La course a changé. Vérifiez le statut du remboursement avant de réessayer.")
        await log_booking_status_transition(
            booking_id, booking.get("status"), "cancelled", admin.get("id")
        )
        if refund_trace.get("refund_status") == "succeeded":
            try:
                await send_refund_confirmation_to_client(booking, refund_trace)
            except Exception as exc:
                logger.error(f"Failed to send refund email for booking {booking_id}: {exc}")
        else:
            try:
                await send_cancellation_confirmation_to_client(booking, payload.cancellation_reason if hasattr(payload, "cancellation_reason") else None, refund_trace)
            except Exception as exc:
                logger.error(f"Failed to send cancellation email for booking {booking_id}: {exc}")
        if booking.get("driver_id"):
            try:
                await send_cancellation_confirmation_to_driver(booking, payload.cancellation_reason if hasattr(payload, "cancellation_reason") else None)
            except Exception as exc:
                logger.error(f"Failed to send driver cancellation email for booking {booking_id}: {exc}")
        await _notify_admin_booking_alert(
            {**booking, "status": "cancelled"},
            "cancellation_approved",
            reason=payload.cancellation_reason if hasattr(payload, "cancellation_reason") else None,
            actor_name=admin.get("name") or admin.get("email"),
        )
        return {"message": "Annulation approuvée", "status": "cancelled", "refund": refund_trace, "processed_by": admin.get("id")}

    fallback_status = normalize_booking_status(booking.get("cancellation_previous_status"))
    if fallback_status not in ["DRAFT", "QUOTE_ACCEPTED", "ORDER_ISSUED", "ASSIGNED"]:
        fallback_status = "ASSIGNED" if booking.get("driver_id") else "QUOTE_ACCEPTED"

    await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": {
            "status": fallback_status,
            "refund_amount": None,
            "refunded_at": None,
            "stripe_refund_id": None,
            "refund_status": None,
            "refund_currency": None,
            "refund_initiated_by": None
        }}
    )
    await log_booking_status_transition(
        booking_id, booking.get("status"), fallback_status, admin.get("id")
    )
    return {"message": "Annulation refusée", "status": fallback_status}

@api_router.put("/admin/bookings/{booking_id}/cancel")
async def cancel_booking_admin(booking_id: str, payload: AdminCancellationRequest, request: Request):
    admin = await require_admin(request)

    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    if normalize_booking_status(booking.get("status")) not in ["DRAFT", "QUOTE_SENT", "QUOTE_ACCEPTED", "ORDER_ISSUED", "ASSIGNED"]:
        raise HTTPException(status_code=400, detail="Cette réservation ne peut pas être annulée")

    await require_cancellation_billing_choice(booking, payload.retain_supplementary_invoices)
    refund_trace = await _refund_booking_payment(
        booking=booking,
        amount=payload.refund_amount,
        initiated_by=f"admin:{admin.get('id')}" if admin.get("id") else "admin"
    )
    resolved_payment_status = booking.get("payment_status")
    if refund_trace.get("refund_status") == "succeeded":
        resolved_payment_status = _resolve_refund_payment_status(booking, refund_trace.get("refund_amount")) or booking.get("payment_status")

    update_data = {
        "status": "cancelled",
        **stop_waiting_fields(booking),
        "cancellation_reason": payload.cancellation_reason,
        "driver_id": None,
        "driver_name": None,
        "driver_display_name": None,
        "assigned_at": None,
        "cancellation_previous_status": booking.get("status"),
        "refund_amount": refund_trace.get("refund_amount"),
        "refunded_at": refund_trace.get("refunded_at"),
        "stripe_refund_id": refund_trace.get("stripe_refund_id"),
        "refund_status": refund_trace.get("refund_status"),
        "refund_currency": refund_trace.get("refund_currency"),
        "refund_initiated_by": refund_trace.get("refund_initiated_by"),
        "payment_status": resolved_payment_status
    }

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "status": booking["status"],
            "driver_id": booking.get("driver_id"),
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": update_data},
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Vérifiez le statut du remboursement avant de réessayer.")
    await log_booking_status_transition(
        booking_id, booking.get("status"), "cancelled", admin.get("id")
    )

    if refund_trace.get("refund_status") == "succeeded":
        try:
            await send_refund_confirmation_to_client(booking, refund_trace)
        except Exception as exc:
            logger.error(f"Failed to send refund email for booking {booking_id}: {exc}")
    else:
        try:
            await send_cancellation_confirmation_to_client(booking, payload.cancellation_reason, refund_trace)
        except Exception as exc:
            logger.error(f"Failed to send cancellation email for booking {booking_id}: {exc}")
    if booking.get("driver_id"):
        try:
            await send_cancellation_confirmation_to_driver(booking, payload.cancellation_reason)
        except Exception as exc:
            logger.error(f"Failed to send driver cancellation email for booking {booking_id}: {exc}")
    await _notify_admin_booking_alert(
        {**booking, "status": "cancelled", **update_data},
        "admin_cancellation",
        reason=payload.cancellation_reason,
        actor_name=admin.get("name") or admin.get("email"),
    )

    return {"message": "Course annulée par l'administration", "status": "cancelled", "refund": refund_trace}


async def require_cancellation_billing_choice(booking, retain):
    if not booking.get("has_supplementary_invoices"):
        return
    invoices = await SupplementaryLedger(db.charge_drafts).list_issued(booking["id"])
    if any(invoice.get("active_operation") for invoice in invoices):
        raise HTTPException(409, "Réconciliez les opérations complémentaires en cours avant l’annulation")
    if any(not invoice.get("credit") for invoice in invoices) and not retain:
        raise HTTPException(
            409, "Des factures complémentaires restent émises. Émettez leurs avoirs ou confirmez explicitement leur maintien ; le remboursement de course ne les rembourse pas.",
        )

@api_router.put("/admin/bookings/{booking_id}/status")
async def update_booking_status_admin(booking_id: str, status_update: BookingStatusUpdate, request: Request):
    admin = await require_admin(request)

    booking = await db.bookings.find_one({"id": booking_id})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    previous_status = booking.get("status")
    next_status = normalize_booking_status(status_update.status)
    validate_booking_status_transition(previous_status, next_status)

    result = await db.bookings.update_one(
        {
            "id": booking_id,
            "status": booking["status"],
            "driver_id": booking.get("driver_id"),
            "waiting": booking.get("waiting"),
            "admin_deleted_at": {"$exists": False},
        },
        {"$set": {"status": next_status, **(stop_waiting_fields(booking) if next_status != "ASSIGNED" else {})}}
    )
    if result.matched_count != 1:
        raise HTTPException(409, "La course a changé. Rechargez avant de réessayer.")
    await log_booking_status_transition(booking_id, previous_status, next_status, admin.get("id"))

    if next_status == "COMPLETED" and normalize_booking_status(previous_status) != "COMPLETED":
        updated_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        if updated_booking:
            try:
                await notify_booking_completed(updated_booking)
            except Exception as exc:
                logger.error("Failed to notify client for completed booking %s: %s", booking_id, exc)

    return {"message": "Statut mis à jour", "status": next_status}

@api_router.put("/admin/bookings/{booking_id}")
async def admin_update_booking(booking_id: str, payload: dict, request: Request):
    admin = await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    allowed_fields = [
        "pickup_address",
        "dropoff_address",
        "pickup_date",
        "pickup_time",
        "notes",
        "transfer_type",
        "estimated_price",
        "vehicle_category_id",
        "payment_method",
        "payment_status",
        *BookingCoordinates.model_fields,
    ]
    update_data = {k: v for k, v in payload.items() if k in allowed_fields}
    if (booking.get("financial_snapshot") and "estimated_price" in update_data
            and update_data["estimated_price"] != booking.get("estimated_price")):
        raise HTTPException(409, "Montant figé sur facture émise ; utilisez un document correctif")
    update_data = validate_booking_location_update(booking, update_data)
    if "payment_method" in update_data:
        update_data["payment_method"] = normalize_payment_method_code(update_data.get("payment_method"))
    if "payment_status" in update_data:
        normalized_payment_status = normalize_payment_status_code(update_data.get("payment_status")) or "pending"
        update_data["payment_status"] = normalized_payment_status
        resolved_estimated_price = update_data.get("estimated_price", booking.get("estimated_price"))
        if normalized_payment_status == "paid":
            update_data["payment_completed_at"] = datetime.now(timezone.utc)
            update_data["paid_amount"] = resolved_estimated_price
            update_data["paid_currency"] = "eur"
        elif normalized_payment_status == "partially_paid":
            existing_paid_amount = resolve_client_paid_amount(booking)
            try:
                resolved_estimated_price_value = round_amount(float(resolved_estimated_price)) if resolved_estimated_price is not None else None
            except (TypeError, ValueError):
                resolved_estimated_price_value = None
            if existing_paid_amount is None or existing_paid_amount <= 0:
                raise HTTPException(status_code=400, detail="Utilisez « Paiement reçu » pour enregistrer un montant partiel")
            if resolved_estimated_price_value is not None and existing_paid_amount >= resolved_estimated_price_value:
                raise HTTPException(status_code=400, detail="Le montant payé couvre déjà la totalité de la facture")
            update_data["payment_completed_at"] = None
            update_data["paid_amount"] = existing_paid_amount
            update_data["paid_currency"] = booking.get("paid_currency") or "eur"
        else:
            existing_manual_payments = normalize_manual_payments(booking.get("manual_payments"))
            if existing_manual_payments:
                raise HTTPException(status_code=400, detail="Impossible de repasser à « À payer » après un paiement reçu")
            update_data["payment_completed_at"] = None
            update_data["paid_amount"] = None
            update_data["paid_currency"] = None
    update_result = await db.bookings.update_one(
        {"id": booking_id, "admin_deleted_at": {"$exists": False}},
        {"$set": update_data},
    )
    if update_result.matched_count != 1:
        raise HTTPException(status_code=409, detail="La course a changé. Actualisez puis réessayez.")
    updated_booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    enrich_booking_payment_tracking(updated_booking)
    if update_data:
        await _notify_admin_booking_alert(
            updated_booking, "booking_modified",
            reason=", ".join(key for key in update_data),
            actor_name=admin.get("name") or admin.get("email"),
        )
    return updated_booking

@api_router.get("/admin/disposition-rates")
async def get_disposition_rates(request: Request):
    await require_admin(request)
    return await db.disposition_rates.find({}, {"_id": 0}).sort([("vehicle_category_name", 1), ("duration_hours", 1)]).to_list(1000)

@api_router.post("/admin/disposition-rates")
async def create_disposition_rate(payload: dict, request: Request):
    await require_admin(request)
    rate = {
        "id": str(uuid.uuid4()),
        "vehicle_category_name": payload.get("vehicle_category_name"),
        "duration_hours": float(payload.get("duration_hours", 1)),
        "price": float(payload.get("price", 0)),
        "is_active": payload.get("is_active", True)
    }
    await db.disposition_rates.insert_one(rate)
    rate.pop("_id", None)
    return rate

@api_router.put("/admin/disposition-rates/{rate_id}")
async def update_disposition_rate(rate_id: str, payload: dict, request: Request):
    await require_admin(request)
    allowed_fields = ["vehicle_category_name", "duration_hours", "price", "is_active"]
    update_data = {k: v for k, v in payload.items() if k in allowed_fields}
    await db.disposition_rates.update_one({"id": rate_id}, {"$set": update_data})
    return await db.disposition_rates.find_one({"id": rate_id}, {"_id": 0})

@api_router.delete("/admin/disposition-rates/{rate_id}")
async def delete_disposition_rate(rate_id: str, request: Request):
    await require_admin(request)
    await db.disposition_rates.delete_one({"id": rate_id})
    return {"message": "Deleted"}

@api_router.get("/disposition-rates")
async def get_public_disposition_rates():
    return await db.disposition_rates.find({"is_active": True}, {"_id": 0}).sort([("vehicle_category_name", 1), ("duration_hours", 1)]).to_list(1000)

@api_router.get("/admin/drivers", response_model=List[DriverResponse])
async def get_all_drivers(request: Request):
    await require_admin(request)
    raw_drivers = await db.users.find({"role": build_driver_role_query()}, {"_id": 0, "password_hash": 0}).to_list(100)
    drivers: List[DriverResponse] = []
    for raw_driver in raw_drivers:
        try:
            normalized_driver = normalize_driver_document(raw_driver)
        except Exception as exc:
            logger.warning("Skipping malformed driver %s: %s", raw_driver.get("id"), exc)
            continue

        if normalized_driver is None:
            logger.warning("Skipping incomplete driver document %s", raw_driver.get("id"))
            continue
        drivers.append(normalized_driver)

    return drivers

@api_router.post("/admin/drivers", response_model=DriverResponse)
async def create_driver(driver_data: DriverCreate, request: Request):
    await require_admin(request)

    # Check if email exists
    existing = await db.users.find_one({"email": driver_data.email.lower()})
    if existing:
        raise HTTPException(status_code=400, detail="Email déjà utilisé")

    driver_id = str(uuid.uuid4())
    driver_doc = {
        "id": driver_id,
        "email": driver_data.email.lower(),
        "name": driver_data.name,
        "phone": driver_data.phone,
        "password_hash": hash_password(driver_data.password),
        "role": "driver",
        "vehicle_model": driver_data.vehicle_model,
        "vehicle_plate": driver_data.vehicle_plate,
        "is_available": True,
        "email_verified": True,
        "created_at": datetime.now(timezone.utc)
    }

    await db.users.insert_one(driver_doc)
    driver_doc.pop("_id", None)
    driver_doc.pop("password_hash", None)

    return DriverResponse(**driver_doc)

@api_router.delete("/admin/drivers/{driver_id}")
async def delete_driver(driver_id: str, request: Request):
    await require_admin(request)

    result = await db.users.delete_one({"id": driver_id, "role": build_driver_role_query()})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Chauffeur non trouvé")

    return {"message": "Chauffeur supprimé"}

@api_router.get("/admin/clients", response_model=List[UserResponse])
async def get_all_clients(request: Request):
    await require_admin(request)

    clients = await db.users.find({"role": "client"}, {"_id": 0, "password_hash": 0}).to_list(100)
    return [UserResponse(**c) for c in clients]

# ==================== VEHICLE CATEGORIES ROUTES ====================

@api_router.get("/vehicle-categories", response_model=List[VehicleCategory])
async def get_vehicle_categories():
    """Get all active vehicle categories (public endpoint)"""
    await ensure_default_vehicle_categories()
    categories = await db.vehicle_categories.find({"is_active": True}, {"_id": 0}).sort("order", 1).to_list(100)
    serialized_categories = []
    for category in categories:
        try:
            serialized_categories.append(serialize_vehicle_category(category))
        except Exception as exc:
            logger.warning("Skipping malformed vehicle category %s: %s", category.get("id"), exc)
    logger.debug(
        "Public vehicle categories response metadata: %s",
        [
            {
                "name": category.name,
                "has_wifi": category.has_wifi,
                "max_passengers": category.max_passengers,
                "max_luggage": category.max_luggage,
            }
            for category in serialized_categories
        ],
    )
    return serialized_categories

@api_router.get("/admin/vehicle-categories", response_model=List[VehicleCategory])
async def get_all_vehicle_categories(request: Request):
    """Get all vehicle categories including inactive (admin only)"""
    await require_admin(request)
    await ensure_default_vehicle_categories()
    categories = await db.vehicle_categories.find({}, {"_id": 0}).sort("order", 1).to_list(100)
    serialized_categories = []
    for category in categories:
        try:
            serialized_categories.append(serialize_vehicle_category(category))
        except Exception as exc:
            logger.warning("Skipping malformed admin vehicle category %s: %s", category.get("id"), exc)
    return serialized_categories

@api_router.post("/admin/vehicle-categories", response_model=VehicleCategory)
async def create_vehicle_category(category: VehicleCategoryCreate, request: Request):
    await require_admin(request)

    category_id = str(uuid.uuid4())
    category_doc = {
        "id": category_id,
        "name": category.name,
        "display_name": category.display_name,
        "description": category.description,
        "price_per_km": category.price_per_km,
        "min_fare": category.min_fare,
        "has_wifi": category.has_wifi,
        "max_passengers": category.max_passengers,
        "max_luggage": category.max_luggage,
        "image_url": category.image_url,
        "is_active": True,
        "order": category.order
    }

    await db.vehicle_categories.insert_one(category_doc)
    category_doc.pop("_id", None)
    return VehicleCategory(**category_doc)

@api_router.put("/admin/vehicle-categories/{category_id}", response_model=VehicleCategory)
async def update_vehicle_category(category_id: str, category: VehicleCategoryUpdate, request: Request):
    await require_admin(request)

    existing = await db.vehicle_categories.find_one({"id": category_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Catégorie non trouvée")

    update_data = category.model_dump(exclude_unset=True)
    nullable_fields = {
        "display_name",
        "has_wifi",
        "max_passengers",
        "max_luggage",
        "image_url",
    }
    invalid_null_fields = [
        field
        for field, value in update_data.items()
        if value is None and field not in nullable_fields
    ]
    if invalid_null_fields:
        raise HTTPException(422, "Les champs obligatoires ne peuvent pas être vidés.")
    if update_data:
        await db.vehicle_categories.update_one({"id": category_id}, {"$set": update_data})
        if "image_url" in update_data and existing.get("image_url") != update_data["image_url"]:
            await delete_unreferenced_vehicle_image(existing.get("image_url"))

    updated = await db.vehicle_categories.find_one({"id": category_id}, {"_id": 0})
    return VehicleCategory(**updated)

def get_uploaded_vehicle_image_filename(image_url: Optional[str]) -> Optional[str]:
    path = unquote(urlsplit(str(image_url or "")).path)
    prefix = "/uploads/vehicle-categories/"
    if not path.startswith(prefix):
        return None

    filename = path.removeprefix(prefix)
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|png|webp)", filename):
        return None
    return filename

async def delete_unreferenced_vehicle_image(image_url: Optional[str]) -> bool:
    filename = get_uploaded_vehicle_image_filename(image_url)
    if not filename:
        return False

    categories = db.vehicle_categories.find(
        {"image_url": {"$ne": None}},
        {"image_url": 1},
    )
    async for category in categories:
        if get_uploaded_vehicle_image_filename(category.get("image_url")) == filename:
            return False

    target = VEHICLE_CATEGORY_UPLOADS_DIR / filename
    if target.parent.resolve() != VEHICLE_CATEGORY_UPLOADS_DIR.resolve() or not target.is_file():
        return False
    try:
        target.unlink()
    except OSError:
        logger.warning("Unable to delete uploaded vehicle image %s", target)
        return False
    return True

@api_router.post("/admin/vehicle-categories/images")
async def upload_vehicle_category_image(request: Request, file: UploadFile = File(...)):
    await require_admin(request)

    extension_by_type = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
    }
    extension = extension_by_type.get(file.content_type)
    if not extension:
        raise HTTPException(415, "Format d’image non pris en charge. Utilisez JPG, PNG ou WebP.")

    content = await file.read()
    if not content:
        raise HTTPException(422, "Le fichier image est vide.")
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "L’image ne doit pas dépasser 5 Mo.")
    valid_signature = (
        (extension == ".jpg" and content.startswith(b"\xff\xd8\xff"))
        or (extension == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"))
        or (
            extension == ".webp"
            and content.startswith(b"RIFF")
            and content[8:12] == b"WEBP"
        )
    )
    if not valid_signature:
        raise HTTPException(422, "Le contenu du fichier ne correspond pas à une image valide.")

    filename = f"{uuid.uuid4().hex}{extension}"
    destination = VEHICLE_CATEGORY_UPLOADS_DIR / filename
    destination.write_bytes(content)
    public_base = os.environ.get("BACKEND_URL", str(request.base_url)).rstrip("/")
    return {"url": f"{public_base}/uploads/vehicle-categories/{filename}"}

@api_router.delete("/admin/vehicle-categories/images")
async def delete_unassigned_vehicle_category_image(
    payload: UploadedVehicleImageDelete,
    request: Request,
):
    await require_admin(request)
    deleted = await delete_unreferenced_vehicle_image(payload.url)
    return {"deleted": deleted}

@api_router.delete("/admin/vehicle-categories/{category_id}")
async def delete_vehicle_category(category_id: str, request: Request):
    await require_admin(request)

    category = await db.vehicle_categories.find_one({"id": category_id}, {"_id": 0})
    if not category:
        raise HTTPException(status_code=404, detail="Catégorie non trouvée")

    result = await db.vehicle_categories.delete_one({"id": category_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Catégorie non trouvée")

    await delete_unreferenced_vehicle_image(category.get("image_url"))
    return {"message": "Catégorie supprimée"}

FIXED_TRANSFER_FARES_SCHEMA_VERSION = 2

DEFAULT_FIXED_TRANSFER_FARES = {
    frozenset(("paris", "cdg")): {"Berline": 70.0, "Van": 110.0},
    frozenset(("paris", "orly")): {"Berline": 45.0, "Van": 110.0},
    frozenset(("paris", "beauvais")): {"Berline": 150.0, "Van": 250.0},
    frozenset(("paris", "disneyland")): {"Berline": 70.0, "Van": 110.0},
    frozenset(("cdg", "disneyland")): {"Berline": 70.0, "Van": 110.0},
    frozenset(("orly", "disneyland")): {"Berline": 70.0, "Van": 110.0},
}


def _landing_fare_card(route: str, route_zones: tuple[str, str]):
    fares = DEFAULT_FIXED_TRANSFER_FARES[frozenset(route_zones)]
    return {
        "route": route,
        "price": f"{fares['Berline']:.0f} €",
        "detail": f"Van 7 places : {fares['Van']:.0f} €",
    }


LANDING_PAGE_DEFAULTS = {
    "paris": {
        "key": "paris",
        "highlighted_title": "Prix fixe garanti",
        "description": "Chauffeur privé à Paris, réservation en ligne sans compte. Calculez votre prix avant de réserver.",
        "seo_title": "VTC Paris : prix fixe et chauffeur privé | Econnect VTC",
        "seo_description": "Réservez votre VTC à Paris avec un prix fixe annoncé à l’avance. Transferts Orly et CDG, paiement CB et chauffeur professionnel.",
        "price_cards": [
            _landing_fare_card("Paris ↔ Orly", ("paris", "orly")),
            _landing_fare_card("Paris ↔ CDG", ("paris", "cdg")),
            _landing_fare_card("Paris ↔ Disneyland", ("paris", "disneyland")),
        ],
    },
    "airport": {
        "key": "airport",
        "highlighted_title": "Prix fixe dès 45 €",
        "description": "CDG 70 €, Orly 45 €, Beauvais 150 €. Pancarte, suivi de vol et 60 minutes d’attente offertes.",
        "seo_title": "VTC aéroport Paris : CDG, Orly, Beauvais | Econnect VTC",
        "seo_description": "Transfert VTC aéroport depuis Paris vers Orly, CDG et Beauvais. Accueil avec pancarte, suivi de vol et prix fixe.",
        "price_cards": [
            _landing_fare_card("Paris ↔ Orly", ("paris", "orly")),
            _landing_fare_card("Paris ↔ CDG", ("paris", "cdg")),
            _landing_fare_card("Paris ↔ Beauvais", ("paris", "beauvais")),
        ],
    },
    "disneyland": {
        "key": "disneyland",
        "highlighted_title": "Prix fixe dès 70 €",
        "description": "Paris, CDG ou Orly ↔ Disneyland : 70 € en berline, 110 € en Van 7 places, dans les deux sens.",
        "seo_title": "Transfert Disneyland Paris : prix fixe 70 € | Econnect VTC",
        "seo_description": "Transfert VTC Disneyland Paris vers Paris, CDG ou Orly. Prix fixe de 70 € en berline et 110 € en Van 7 places.",
        "price_cards": [
            _landing_fare_card("Disneyland ↔ Paris", ("paris", "disneyland")),
            _landing_fare_card("Disneyland ↔ CDG", ("cdg", "disneyland")),
            _landing_fare_card("Disneyland ↔ Orly", ("orly", "disneyland")),
        ],
    },
    "luxe": {
        "key": "luxe",
        "highlighted_title": "L’excellence du chauffeur privé",
        "description": "Comfort Premium, Prestige, Prestige SUV et Van. Prix fixe, chauffeur en costume et suivi de vol.",
        "seo_title": "Chauffeur Privé Luxe Paris | Comfort, Prestige, SUV et Van - Econnect VTC",
        "seo_description": "Chauffeur privé luxe à Paris avec les gammes Comfort Premium, Prestige, Prestige SUV et Van. Transfert aéroport VIP, business, mariage et mise à disposition.",
        "price_cards": [
            {
                "route": "Paris ↔ CDG",
                "price": "260 €",
                "detail": "Comfort Premium : 203,20 € · Prestige : 260 € · Van 7 places : 235 €",
            },
            {
                "route": "Paris ↔ Orly",
                "price": "245 €",
                "detail": "Comfort Premium : 189 € · Prestige : 245 € · Van 7 places : 220 €",
            },
            {
                "route": "Paris ↔ Disneyland",
                "price": "275 €",
                "detail": "Comfort Premium : 219 € · Prestige : 275 € · Van 7 places : 250 €",
            },
        ],
        "fleet_cards": [
            {
                "key": "Green",
                "name": "Comfort Premium",
                "details": "3 passagers · 3 bagages",
                "description": "Mercedes Classe E, confort premium et finitions haut de gamme.",
                "price": "À partir de 203,20 €",
            },
            {
                "key": "Luxe",
                "name": "Prestige",
                "details": "3 passagers · 3 bagages",
                "description": "Mercedes Classe S pour vos arrivées et rendez-vous importants.",
                "price": "À partir de 260 €",
            },
            {
                "key": "Berline",
                "name": "Prestige SUV",
                "details": "4 passagers · 4 bagages",
                "description": "Range Rover, une présence premium avec espace et confort.",
                "price": "À partir de 260 €",
            },
            {
                "key": "Van",
                "name": "Van",
                "details": "7 passagers · 8 bagages",
                "description": "Van VIP, groupe ou famille : un salon roulant spacieux.",
                "price": "À partir de 235 €",
            },
        ],
    },
}

async def get_landing_page_pricing(page_key: str) -> dict:
    default = LANDING_PAGE_DEFAULTS.get(page_key)
    if not default:
        raise HTTPException(404, "Landing page non trouvée")
    stored = await db.landing_page_pricing.find_one({"key": page_key}, {"_id": 0})
    page = LandingPagePricing(**{**default, **(stored or {})}).model_dump()
    if page_key == "luxe":
        for card, default_card in zip(page["price_cards"], default["price_cards"]):
            if not re.search(r"(?:comfort\s+premium|classe\s+s)\s*:", card["detail"], re.IGNORECASE):
                comfort_match = re.search(
                    r"comfort\s+premium\s*:\s*(\d+(?:[.,]\d+)?\s*€)",
                    default_card["detail"],
                    re.IGNORECASE,
                )
                if comfort_match:
                    card["detail"] = f"Comfort Premium : {comfort_match.group(1)} · {card['detail']}"
            if not re.search(r"(?:suv\s+)?prestige\s*:", card["detail"], re.IGNORECASE):
                prestige_match = re.search(
                    r"prestige\s*:\s*(\d+(?:[.,]\d+)?\s*€)",
                    default_card["detail"],
                    re.IGNORECASE,
                )
                if prestige_match:
                    card["detail"] = f"{card['detail']} · Prestige : {prestige_match.group(1)}"
        build_landing_fixed_fares(page, strict=True)
        expected_keys = {"Green", "Luxe", "Berline", "Van"}
        if len(page["fleet_cards"]) != 4 or {card["key"] for card in page["fleet_cards"]} != expected_keys:
            page["fleet_cards"] = copy.deepcopy(default["fleet_cards"])
        return page
    return render_landing_page_fares(page, await get_fixed_transfer_fares())

@api_router.get("/landing-pages", response_model=List[LandingPagePricing])
async def list_landing_page_pricing():
    return [await get_landing_page_pricing(key) for key in LANDING_PAGE_DEFAULTS]

@api_router.get("/landing-pages/{page_key}", response_model=LandingPagePricing)
async def read_landing_page_pricing(page_key: str):
    return await get_landing_page_pricing(page_key)

@api_router.put("/admin/landing-pages/{page_key}", response_model=LandingPagePricing)
async def update_landing_page_pricing(page_key: str, payload: LandingPagePricing, request: Request):
    await require_admin(request)
    if page_key not in LANDING_PAGE_DEFAULTS or payload.key != page_key:
        raise HTTPException(422, "Identifiant de landing page invalide.")

    document = payload.model_dump()
    submitted_fares = build_landing_fixed_fares(document, strict=True)
    if page_key != "luxe":
        current_fares = await get_fixed_transfer_fares()
        current_fares.update(submitted_fares)
        await save_fixed_transfer_fares(current_fares)
        document = render_landing_page_fares(document, current_fares)
    elif (
        len(document["fleet_cards"]) != 4
        or {card["key"] for card in document["fleet_cards"]} != {"Green", "Luxe", "Berline", "Van"}
    ):
        raise HTTPException(422, "Les quatre gammes Luxe doivent être renseignées.")
    if page_key == "luxe":
        fleet_cards = {card["key"]: card for card in document["fleet_cards"]}
        fleet_cards["Berline"]["price"] = fleet_cards["Luxe"]["price"]
    await db.landing_page_pricing.update_one(
        {"key": page_key},
        {"$set": document},
        upsert=True,
    )
    return document

# ==================== ADMIN FLEET ROUTES ====================

@api_router.get("/admin/fleet", response_model=List[AdminVehicle])
async def list_admin_fleet(request: Request):
    """List all admin-owned vehicles."""
    await require_admin(request)
    vehicles = await db.admin_vehicles.find({}, {"_id": 0}).to_list(200)
    return [AdminVehicle(**v) for v in vehicles]

@api_router.post("/admin/fleet", response_model=AdminVehicle)
async def create_admin_vehicle(vehicle: AdminVehicleCreate, request: Request):
    """Add a vehicle to the admin fleet."""
    await require_admin(request)
    vehicle_id = str(uuid.uuid4())
    vehicle_doc = {
        "id": vehicle_id,
        "brand": vehicle.brand,
        "model": vehicle.model,
        "plate": vehicle.plate,
        "color": vehicle.color,
        "capacity": vehicle.capacity,
        "is_active": True,
    }
    await db.admin_vehicles.insert_one(vehicle_doc)
    vehicle_doc.pop("_id", None)
    return AdminVehicle(**vehicle_doc)

@api_router.put("/admin/fleet/{vehicle_id}", response_model=AdminVehicle)
async def update_admin_vehicle(vehicle_id: str, vehicle: AdminVehicleUpdate, request: Request):
    """Update an admin fleet vehicle."""
    await require_admin(request)
    existing = await db.admin_vehicles.find_one({"id": vehicle_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Véhicule non trouvé")
    update_data = {k: v for k, v in vehicle.model_dump().items() if v is not None}
    if update_data:
        await db.admin_vehicles.update_one({"id": vehicle_id}, {"$set": update_data})
    updated = await db.admin_vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    return AdminVehicle(**updated)

@api_router.delete("/admin/fleet/{vehicle_id}")
async def delete_admin_vehicle(vehicle_id: str, request: Request):
    """Remove a vehicle from the admin fleet."""
    await require_admin(request)
    result = await db.admin_vehicles.delete_one({"id": vehicle_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Véhicule non trouvé")
    return {"message": "Véhicule supprimé"}

# ==================== PRICE ESTIMATION ROUTE ====================

FIXED_TRANSFER_FARES = DEFAULT_FIXED_TRANSFER_FARES


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    value = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    return radius_km * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))


PARIS_INTRAMURAL_POLYGON = (
    (48.9005, 2.3200),
    (48.9010, 2.3690),
    (48.8975, 2.3950),
    (48.8780, 2.4120),
    (48.8500, 2.4140),
    (48.8330, 2.4010),
    (48.8185, 2.3710),
    (48.8145, 2.3480),
    (48.8200, 2.3220),
    (48.8345, 2.2580),
    (48.8460, 2.2460),
    (48.8730, 2.2760),
    (48.8880, 2.3010),
)

CDG_SERVICE_POSTCODES = frozenset(("95700", "93290", "77290", "77990"))
CDG_SERVICE_POINTS = (
    (49.0060, 2.5140),  # Roissy-en-France
    (49.0290, 2.5800),  # Mauregard
    (49.0180, 2.5960),  # Le Mesnil-Amelot
    (49.0665, 2.6160),  # Mitry-Mory
    (48.9530, 2.5730),  # Tremblay-en-France
)


def _point_in_polygon(lat: float, lng: float, polygon) -> bool:
    inside = False
    previous_lat, previous_lng = polygon[-1]
    for current_lat, current_lng in polygon:
        crosses_latitude = (current_lat > lat) != (previous_lat > lat)
        boundary_lng = (
            (previous_lng - current_lng) * (lat - current_lat)
            / (previous_lat - current_lat)
            + current_lng
        ) if crosses_latitude else None
        if boundary_lng is not None and lng < boundary_lng:
            inside = not inside
        previous_lat, previous_lng = current_lat, current_lng
    return inside


def _transfer_zone(
    address: Optional[str],
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    postcode: Optional[str] = None,
) -> Optional[str]:
    points = (
        ("disneyland", 48.8674, 2.7836, 10.0),
        ("beauvais", 49.4544, 2.1128, 8.0),
        ("cdg", 49.0097, 2.5479, 9.0),
        ("orly", 48.7262, 2.3652, 7.0),
    )
    text = unicodedata.normalize("NFKD", str(address or "")).encode("ASCII", "ignore").decode("ASCII").lower()
    address_postcode = re.search(r"(?<!\d)(750(?:0[1-9]|1\d|20))(?!\d)", text)
    normalized_postcode = str(postcode or "").strip()
    has_postcode = bool(normalized_postcode or re.search(r"(?<!\d)\d{5}(?!\d)", text))
    if has_postcode:
        if normalized_postcode in {f"750{number:02d}" for number in range(1, 21)} or address_postcode:
            return "paris"
        if normalized_postcode in CDG_SERVICE_POSTCODES:
            return "cdg"

    if lat is not None and lng is not None:
        if not has_postcode and _point_in_polygon(lat, lng, PARIS_INTRAMURAL_POLYGON):
            return "paris"
        if any(
            _haversine_km(lat, lng, service_lat, service_lng) <= 3.0
            for service_lat, service_lng in CDG_SERVICE_POINTS
        ):
            return "cdg"
        for zone, zone_lat, zone_lng, radius in points:
            if _haversine_km(lat, lng, zone_lat, zone_lng) <= radius:
                return zone
    text_terms = (
        ("disneyland", "disneyland"),
        ("beauvais", "beauvais"),
        ("charles de gaulle", "cdg"),
        ("cdg", "cdg"),
        ("roissy", "cdg"),
        ("orly", "orly"),
    )
    for term, zone in text_terms:
        if term in text and lat is not None and lng is not None:
            return zone
    return None


def _landing_route_zone(label: str) -> Optional[str]:
    text = unicodedata.normalize("NFKD", str(label or "")).encode("ASCII", "ignore").decode("ASCII").lower()
    for term, zone in (
        ("disneyland", "disneyland"),
        ("beauvais", "beauvais"),
        ("cdg", "cdg"),
        ("charles de gaulle", "cdg"),
        ("roissy", "cdg"),
        ("orly", "orly"),
    ):
        if term in text:
            return zone
    return "paris" if text.strip() == "paris" else None


def _fixed_transfer_fare(
    category_name: str,
    pickup_address: Optional[str],
    dropoff_address: Optional[str],
    pickup_lat: Optional[float],
    pickup_lng: Optional[float],
    dropoff_lat: Optional[float],
    dropoff_lng: Optional[float],
    fixed_fares: Optional[dict] = None,
    pickup_postcode: Optional[str] = None,
    dropoff_postcode: Optional[str] = None,
) -> Optional[float]:
    pickup_zone = _transfer_zone(pickup_address, pickup_lat, pickup_lng, pickup_postcode)
    dropoff_zone = _transfer_zone(dropoff_address, dropoff_lat, dropoff_lng, dropoff_postcode)
    if not pickup_zone or not dropoff_zone or pickup_zone == dropoff_zone:
        return None
    fare_source = FIXED_TRANSFER_FARES if fixed_fares is None else fixed_fares
    fares = fare_source.get(frozenset((pickup_zone, dropoff_zone)))
    normalized_category = normalize_category_name(category_name)
    return fares.get(normalized_category) if fares else None

def _parse_price_amount(value: str) -> Optional[float]:
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*€", value or "")
    return float(match.group(1).replace(",", ".")) if match else None

def _invalid_landing_fare():
    raise HTTPException(
        422,
        "Chaque carte doit contenir un trajet reconnu, un prix Berline positif et un prix Van positif.",
    )

def build_landing_fixed_fares(page: dict, strict: bool = False) -> dict:
    fares = {}
    for card in page["price_cards"]:
        route_parts = [part.strip() for part in card["route"].split("↔")]
        if len(route_parts) != 2:
            if strict:
                _invalid_landing_fare()
            continue
        pickup_zone = _landing_route_zone(route_parts[0])
        dropoff_zone = _landing_route_zone(route_parts[1])
        if not pickup_zone or not dropoff_zone or pickup_zone == dropoff_zone:
            if strict:
                _invalid_landing_fare()
            continue

        category_fares = {}
        berline_price = _parse_price_amount(card["price"])
        if berline_price is not None and berline_price > 0:
            category_fares["Berline"] = berline_price

        van_match = re.search(
            r"(?:berline\s*·\s*)?van(?:\s+\d+\s+places?)?\s*:\s*(\d+(?:[.,]\d+)?)\s*€",
            card["detail"],
            re.IGNORECASE,
        )
        if van_match:
            van_price = float(van_match.group(1).replace(",", "."))
            if van_price > 0:
                category_fares["Van"] = van_price

        comfort_match = re.search(
            r"(?:comfort\s+premium|classe\s+s)\s*:\s*(\d+(?:[.,]\d+)?)\s*€",
            card["detail"],
            re.IGNORECASE,
        )
        prestige_match = re.search(
            r"(?:^|·\s*)(?:suv\s+)?prestige\s*:\s*(\d+(?:[.,]\d+)?)\s*€",
            card["detail"],
            re.IGNORECASE,
        )

        if page.get("key") == "luxe":
            if comfort_match:
                comfort_price = float(comfort_match.group(1).replace(",", "."))
                if comfort_price > 0:
                    category_fares["Green"] = comfort_price
            if prestige_match:
                prestige_price = float(prestige_match.group(1).replace(",", "."))
                if prestige_price > 0:
                    category_fares["Luxe"] = prestige_price

        required_categories = (
            {"Berline", "Luxe", "Van", "Green"}
            if page.get("key") == "luxe"
            else {"Berline", "Van"}
        )
        if required_categories.issubset(category_fares):
            fares[frozenset((pickup_zone, dropoff_zone))] = category_fares
        elif strict:
            _invalid_landing_fare()
    return fares


def render_landing_page_fares(page: dict, fixed_fares: dict) -> dict:
    rendered = copy.deepcopy(page)
    rendered_cards = []
    for card in rendered["price_cards"]:
        route_parts = [part.strip() for part in card["route"].split("↔")]
        if len(route_parts) != 2:
            raise HTTPException(422, "Trajet de landing page invalide.")
        route_key = frozenset((
            _landing_route_zone(route_parts[0]),
            _landing_route_zone(route_parts[1]),
        ))
        fares = fixed_fares.get(route_key)
        if not fares:
            raise HTTPException(422, f"Le trajet {card['route']} ne figure pas dans la grille de forfaits.")
        rendered_cards.append({
            **card,
            "price": f"{fares['Berline']:.0f} €",
            "detail": f"Van 7 places : {fares['Van']:.0f} €",
        })
    rendered["price_cards"] = rendered_cards
    if rendered["key"] == "airport":
        cdg = fixed_fares[frozenset(("paris", "cdg"))]["Berline"]
        orly = fixed_fares[frozenset(("paris", "orly"))]["Berline"]
        beauvais = fixed_fares[frozenset(("paris", "beauvais"))]["Berline"]
        rendered["highlighted_title"] = f"Prix fixe dès {min(cdg, orly, beauvais):.0f} €"
        rendered["description"] = (
            f"CDG {cdg:.0f} €, Orly {orly:.0f} €, Beauvais {beauvais:.0f} €. "
            "Pancarte, suivi de vol et 60 minutes d’attente offertes."
        )
    elif rendered["key"] == "disneyland":
        disney_routes = (
            fixed_fares[frozenset(("paris", "disneyland"))],
            fixed_fares[frozenset(("cdg", "disneyland"))],
            fixed_fares[frozenset(("orly", "disneyland"))],
        )
        berline_prices = {fare["Berline"] for fare in disney_routes}
        van_prices = {fare["Van"] for fare in disney_routes}
        minimum_berline = min(berline_prices)
        rendered["highlighted_title"] = f"Prix fixe dès {minimum_berline:.0f} €"
        if len(berline_prices) == 1 and len(van_prices) == 1:
            berline = next(iter(berline_prices))
            van = next(iter(van_prices))
            rendered["description"] = (
                f"Paris, CDG ou Orly ↔ Disneyland : {berline:.0f} € en berline, "
                f"{van:.0f} € en Van 7 places, dans les deux sens."
            )
        else:
            labels = ("Paris", "CDG", "Orly")
            rendered["description"] = " · ".join(
                f"{label} ↔ Disneyland : {fare['Berline']:.0f} € Berline / "
                f"{fare['Van']:.0f} € Van"
                for label, fare in zip(labels, disney_routes)
            )
        rendered["seo_title"] = (
            f"Transfert Disneyland Paris : prix fixe dès {minimum_berline:.0f} € | Econnect VTC"
        )
        rendered["seo_description"] = (
            "Transfert VTC Disneyland Paris vers Paris, CDG ou Orly. "
            "Prix fixes affichés selon le trajet et le véhicule."
        )
    return rendered


async def get_fixed_transfer_fares() -> dict:
    collection = getattr(db, "fixed_transfer_fares", None)
    if collection is None:
        return copy.deepcopy(DEFAULT_FIXED_TRANSFER_FARES)
    stored = await collection.find_one({"key": "landing"}, {"_id": 0, "fares": 1})
    if not stored:
        return copy.deepcopy(DEFAULT_FIXED_TRANSFER_FARES)
    fares = stored.get("fares")
    if not isinstance(fares, dict):
        logger.error("Stored fixed transfer fares are malformed")
        raise HTTPException(503, "Grille de forfaits indisponible.")
    parsed = {}
    for route, values in fares.items():
        zones = tuple(str(route).split(":"))
        if len(zones) != 2 or not isinstance(values, dict):
            logger.error("Stored fixed transfer fare route is malformed: %s", route)
            raise HTTPException(503, "Grille de forfaits indisponible.")
        normalized_values = {}
        for category in ("Berline", "Van"):
            amount = values.get(category)
            if not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
                logger.error("Stored fixed transfer fare amount is malformed: %s", route)
                raise HTTPException(503, "Grille de forfaits indisponible.")
            normalized_values[category] = float(amount)
        parsed[frozenset(zones)] = normalized_values
    required_routes = set(DEFAULT_FIXED_TRANSFER_FARES)
    if not required_routes.issubset(parsed):
        logger.error("Stored fixed transfer fares are incomplete")
        raise HTTPException(503, "Grille de forfaits incomplète.")
    return parsed


async def save_fixed_transfer_fares(fares: dict) -> None:
    document = {
        "key": "landing",
        "schema_version": FIXED_TRANSFER_FARES_SCHEMA_VERSION,
        "fares": {
            ":".join(sorted(route)): values
            for route, values in fares.items()
            if values.get("Berline") and values.get("Van")
        },
        "updated_at": datetime.now(timezone.utc),
    }
    await db.fixed_transfer_fares.update_one(
        {"key": "landing"},
        {"$set": document},
        upsert=True,
    )


async def migrate_fixed_transfer_fares() -> None:
    stored = await db.fixed_transfer_fares.find_one(
        {"key": "landing"}, {"_id": 0, "schema_version": 1}
    )
    if stored and stored.get("schema_version") == FIXED_TRANSFER_FARES_SCHEMA_VERSION:
        return
    await save_fixed_transfer_fares(DEFAULT_FIXED_TRANSFER_FARES)
    logger.info(
        "Migrated fixed transfer fares to schema version %s",
        FIXED_TRANSFER_FARES_SCHEMA_VERSION,
    )


def calculate_transfer_amount(
    distance_km: float,
    category: dict,
    fixed_fare: Optional[float],
    multiplier: int = 1,
) -> tuple[float, float, float]:
    base_price = distance_km * float(category["price_per_km"])
    final_price = fixed_fare if fixed_fare is not None else max(base_price, float(category["min_fare"]))
    return (
        round(base_price * multiplier, 2),
        round(final_price * multiplier, 2),
        round(float(category["min_fare"]) * multiplier, 2),
    )


def synchronize_prestige_landing_estimates(
    estimates: List[PriceEstimate],
    landing_page: Optional[str],
) -> List[PriceEstimate]:
    if landing_page != "luxe":
        return estimates

    prestige = next(
        (estimate for estimate in estimates if normalize_category_name(estimate.category_name) == "Luxe"),
        None,
    )
    prestige_suv = next(
        (estimate for estimate in estimates if normalize_category_name(estimate.category_name) == "Berline"),
        None,
    )
    if not prestige or not prestige_suv:
        return estimates

    prestige_suv.base_price = prestige.base_price
    prestige_suv.final_price = prestige.final_price
    prestige_suv.min_fare = prestige.min_fare
    prestige_suv.price_per_km = prestige.price_per_km
    prestige_suv.pricing_basis = prestige.pricing_basis
    prestige_suv.disposition_hours = prestige.disposition_hours
    prestige_suv.rate_label = prestige.rate_label
    return estimates


async def get_landing_fixed_fares(page_key: str) -> dict:
    if page_key not in LANDING_PAGE_DEFAULTS:
        raise HTTPException(422, "Landing page de tarification invalide.")

    fares = build_landing_fixed_fares(await get_landing_page_pricing(page_key))
    if page_key == "luxe":
        return fares
    return fares


async def calculate_price_estimates(
    distance_km: float = 0,
    duration_minutes: float = 0,
    transfer_type: str = "simple",
    disposition_hours: Optional[float] = None,
    pickup_address: Optional[str] = None,
    dropoff_address: Optional[str] = None,
    pickup_lat: Optional[float] = None,
    pickup_lng: Optional[float] = None,
    dropoff_lat: Optional[float] = None,
    dropoff_lng: Optional[float] = None,
    pickup_postcode: Optional[str] = None,
    dropoff_postcode: Optional[str] = None,
    landing_page: Optional[str] = None,
) -> List[PriceEstimate]:
    if transfer_type not in {"simple", "retour", "disposition"} or not math.isfinite(distance_km) or not 0 <= distance_km <= 5000 or not math.isfinite(duration_minutes) or not 0 <= duration_minutes <= 10080:
        raise HTTPException(422, "Paramètres de tarification invalides.")
    if disposition_hours is not None and (not math.isfinite(disposition_hours) or disposition_hours <= 0):
        raise HTTPException(422, "Nombre d’heures invalide.")
    await ensure_default_vehicle_categories()
    raw_categories = await db.vehicle_categories.find({"is_active": True}, {"_id": 0}).sort("order", 1).to_list(100)
    categories = []
    for category in raw_categories:
        try:
            categories.append(serialize_vehicle_category(category).model_dump())
        except Exception as exc:
            logger.warning("Skipping malformed estimate-price vehicle category %s: %s", category.get("id"), exc)
    multiplier = 2 if transfer_type == "retour" else 1
    fixed_fares = await get_landing_fixed_fares(landing_page) if landing_page else await get_fixed_transfer_fares()

    if transfer_type == "disposition":
        if disposition_hours is None or disposition_hours <= 0:
            raise HTTPException(status_code=400, detail="Le nombre d'heures de mise à disposition doit être positif")

        rates = await db.disposition_rates.find({"is_active": True}, {"_id": 0}).to_list(1000)
        rates_by_category = {}
        for rate in rates:
            normalized_rate_category = normalize_category_name(rate.get("vehicle_category_name"))
            if not normalized_rate_category:
                continue
            rates_by_category.setdefault(normalized_rate_category, []).append(rate)

        estimates = []
        for cat in categories:
            normalized_category_name = normalize_category_name(cat["name"]) or cat["name"]
            selected_rate = select_disposition_rate(rates_by_category.get(normalized_category_name, []), disposition_hours)
            hourly_amount = float(selected_rate["price"]) if selected_rate else None
            hourly_total = hourly_amount * float(disposition_hours) if hourly_amount is not None else 0.0
            distance_total = distance_km * float(cat["price_per_km"]) if distance_km > 0 else 0.0
            # The disposition package is duration-led; the route distance prevents an
            # unavailable or missing package rate from producing a false zero estimate.
            total_amount = max(hourly_total, distance_total, float(cat["min_fare"]))
            final_price = round(total_amount * multiplier, 2)
            distance_label = f" · {distance_km:.1f} km" if distance_km > 0 else ""
            if hourly_amount is not None:
                rate_label = f"{hourly_amount:.2f}€/h × {round(disposition_hours, 2)}h" + distance_label
            else:
                rate_label = f"{float(cat['price_per_km']):.2f}€/km · distance estimée" + distance_label
            estimates.append(PriceEstimate(
                category_id=cat["id"],
                category_name=cat["name"],
                distance_km=round(distance_km, 2),
                duration_minutes=round(disposition_hours * 60, 0),
                base_price=final_price,
                final_price=final_price,
                min_fare=final_price,
                price_per_km=cat["price_per_km"],
                pricing_basis="hourly",
                disposition_hours=round(disposition_hours, 2),
                rate_label=rate_label + (" · aller-retour" if transfer_type == "retour" else ""),
            ))

        return synchronize_prestige_landing_estimates(estimates, landing_page)

    if distance_km <= 0:
        raise HTTPException(status_code=400, detail="La distance doit être positive")

    pickup_zone = _transfer_zone(pickup_address, pickup_lat, pickup_lng, pickup_postcode)
    dropoff_zone = _transfer_zone(dropoff_address, dropoff_lat, dropoff_lng, dropoff_postcode)
    fixed_route = (
        frozenset((pickup_zone, dropoff_zone))
        if pickup_zone and dropoff_zone and pickup_zone != dropoff_zone
        else None
    )
    estimates = []
    for cat in categories:
        fixed_fare = _fixed_transfer_fare(
            cat["name"], pickup_address, dropoff_address,
            pickup_lat, pickup_lng, dropoff_lat, dropoff_lng,
            fixed_fares,
            pickup_postcode, dropoff_postcode,
        ) if transfer_type == "simple" else None
        total_base_price, total_final_price, total_min_fare = calculate_transfer_amount(
            distance_km, cat, fixed_fare, multiplier
        )

        estimates.append(PriceEstimate(
            category_id=cat["id"],
            category_name=cat["name"],
            distance_km=round(distance_km, 2),
            duration_minutes=round(duration_minutes, 0),
            base_price=round(total_base_price, 2),
            final_price=round(total_final_price, 2),
            min_fare=round(total_min_fare, 2),
            price_per_km=cat["price_per_km"],
            pricing_basis="fixed" if fixed_fare is not None else "distance",
            disposition_hours=None,
            rate_label=(
                "Forfait fixe"
                if fixed_fare is not None
                else f"{cat['price_per_km']:.2f}€/km" + (" · aller-retour" if transfer_type == "retour" else "")
            ),
        ))

    return synchronize_prestige_landing_estimates(estimates, landing_page)


@api_router.post("/estimate-price", response_model=List[PriceEstimate])
async def estimate_price(
    distance_km: float = 0,
    duration_minutes: float = 0,
    transfer_type: str = "simple",
    disposition_hours: Optional[float] = None,
    pickup_address: Optional[str] = None,
    dropoff_address: Optional[str] = None,
    pickup_lat: Optional[float] = None,
    pickup_lng: Optional[float] = None,
    dropoff_lat: Optional[float] = None,
    dropoff_lng: Optional[float] = None,
    pickup_postcode: Optional[str] = None,
    dropoff_postcode: Optional[str] = None,
    landing_page: Optional[str] = None,
):
    return await calculate_price_estimates(
        distance_km, duration_minutes, transfer_type, disposition_hours,
        pickup_address, dropoff_address, pickup_lat, pickup_lng, dropoff_lat, dropoff_lng,
        pickup_postcode, dropoff_postcode, landing_page,
    )

# ==================== FINANCIAL ROUTES ====================

def financial_booking_query():
    return {
        "admin_deleted_at": {"$exists": False},
        "$or": [
            {"status": {"$regex": "^(COMPLETED|INVOICED|PAID)$", "$options": "i"}},
            {"financial_snapshot": {"$exists": True}},
        ],
    }


@api_router.get("/admin/financial/stats", response_model=FinancialStats)
async def get_financial_stats(request: Request, driver_id: Optional[str] = None):
    await require_admin(request)
    settings = await get_commission_settings()

    query = financial_booking_query()
    if driver_id:
        query["driver_id"] = driver_id

    completed_bookings = await db.bookings.find(
        query,
        {"_id": 0}
    ).to_list(10000)

    totals = {
        "total_revenue_ttc": 0.0,
        "total_revenue_ht": 0.0,
        "total_tva_client": 0.0,
        "total_commission_ttc": 0.0,
        "total_commission_ht": 0.0,
        "total_tva_commission": 0.0,
        "total_driver_earnings": 0.0
    }

    for booking in completed_bookings:
        resolved_client_tva_rate = get_client_tva_rate_for_booking(booking)
        breakdown = resolve_financial_breakdown(booking, settings)
        totals["total_revenue_ttc"] += breakdown["price_ttc"]
        totals["total_revenue_ht"] += breakdown["price_ht"]
        totals["total_tva_client"] += breakdown["tva_client"]
        totals["total_commission_ttc"] += breakdown["commission_ttc"]
        totals["total_commission_ht"] += breakdown["commission_ht"]
        totals["total_tva_commission"] += breakdown["tva_commission"]
        totals["total_driver_earnings"] += breakdown["driver_earning"]

    active_booking_ids = await db.bookings.distinct(
        "id",
        {"admin_deleted_at": {"$exists": False}},
    )
    supplementary = (
        await supplementary_report(
            db,
            driver_id=driver_id,
            booking_ids=set(active_booking_ids),
        )
    )["totals"]
    for target, source in (
        ("total_revenue_ttc", "amount_ttc_cents"), ("total_revenue_ht", "amount_ht_cents"),
        ("total_tva_client", "vat_cents"), ("total_commission_ttc", "commission_cents"),
        ("total_commission_ht", "commission_ht_cents"), ("total_tva_commission", "commission_vat_cents"),
        ("total_driver_earnings", "driver_cents"),
    ):
        totals[target] += supplementary[source] / 100
    return FinancialStats(
        total_revenue_ttc=round_amount(totals["total_revenue_ttc"]),
        total_revenue_ht=round_amount(totals["total_revenue_ht"]),
        total_tva_client=round_amount(totals["total_tva_client"]),
        total_commission_ttc=round_amount(totals["total_commission_ttc"]),
        total_commission_ht=round_amount(totals["total_commission_ht"]),
        total_tva_commission=round_amount(totals["total_tva_commission"]),
        total_driver_earnings=round_amount(totals["total_driver_earnings"]),
        commission_rate=settings["commission_rate"],
        completed_bookings_count=len(completed_bookings)
    )

@api_router.get("/admin/financial/commissions", response_model=CommissionSettings)
async def get_financial_commissions(request: Request):
    await require_admin(request)
    settings = await get_commission_settings()
    return CommissionSettings(**settings)

@api_router.put("/admin/financial/commissions", response_model=CommissionSettings)
async def update_financial_commissions(payload: CommissionSettingsUpdate, request: Request):
    await require_admin(request)
    settings = await get_commission_settings()

    update_data = {k: v for k, v in payload.model_dump().items() if v is not None}
    if update_data:
        update_data["updated_at"] = datetime.now(timezone.utc)
        await db.commission_settings.update_one({"id": settings["id"]}, {"$set": update_data})

    updated = await db.commission_settings.find_one({"id": settings["id"]}, {"_id": 0})
    return CommissionSettings(**updated)

@api_router.post("/admin/financial/alert-test")
async def test_admin_booking_alert(request: Request):
    admin = await require_admin(request)
    settings = await get_commission_settings()
    recipient = (
        str(settings.get("booking_alert_email") or "").strip()
        or os.environ.get("ADMIN_BOOKING_ALERT_EMAIL", "").strip()
        or DEFAULT_BOOKING_ALERT_EMAIL
    )
    sent = await send_booking_alert_email(
        "Test des alertes administrateur Econnect VTC",
        build_email_html(
            title="Test des alertes administrateur",
            body_html=(
                "<p>Cet email confirme que le backend peut vous notifier des nouvelles courses, "
                "annulations, modifications et affectations.</p>"
                f"<p>Test demandé par {html_escape(admin.get('name') or admin.get('email') or 'administrateur')}.</p>"
            ),
            cta_label="Ouvrir l'administration",
            cta_url=f"{FRONTEND_URL}/fr/admin/bookings",
        ),
    )
    if not sent:
        raise HTTPException(502, "Aucun canal d’alerte n’a accepté l’email. Vérifiez SMTP, Brevo et l’expéditeur.")
    return {"sent": True, "recipient": recipient, "transport": "smtp_or_brevo"}

@api_router.get("/admin/financial/invoices", response_model=List[InvoiceMetadata])
async def get_financial_invoices(request: Request, driver_id: Optional[str] = None):
    await require_admin(request)
    booking_query = {"admin_deleted_at": {"$exists": False}}
    if driver_id:
        booking_query["driver_id"] = driver_id
    booking_ids = await db.bookings.distinct("id", booking_query)
    query = {"booking_id": {"$in": booking_ids}}
    invoices = await db.invoices.find(query, {"_id": 0, "pdf_snapshot": 0}).sort("created_at", -1).to_list(1000)
    return [InvoiceMetadata(**invoice) for invoice in invoices]

@api_router.get("/admin/financial/completed-bookings")
async def get_completed_bookings_financial(request: Request):
    """Returns all completed bookings with full financial breakdown and invoice numbers."""
    await require_admin(request)
    settings = await get_commission_settings()

    bookings = await db.bookings.find(
        financial_booking_query(),
        {"_id": 0}
    ).sort("created_at", -1).to_list(1000)

    result = []
    for b in bookings:
        resolved_client_tva_rate = get_client_tva_rate_for_booking(b)
        breakdown = resolve_financial_breakdown(b, settings)
        client_inv = await db.invoices.find_one({"booking_id": b["id"], "type": "invoice"}, {"_id": 0, "pdf_snapshot": 0})
        driver_inv = await db.invoices.find_one({"booking_id": b["id"], "type": "driver"}, {"_id": 0})
        commission_inv = await db.invoices.find_one({"booking_id": b["id"], "type": "commission"}, {"_id": 0})

        result.append({
            "id": b["id"],
            "client_name": b.get("client_name", "N/A"),
            "client_email": b.get("client_email", "N/A"),
            "driver_name": b.get("driver_name"),
            "driver_id": b.get("driver_id"),
            "fulfilled_by_admin": b.get("fulfilled_by_admin"),
            "pickup_address": b.get("pickup_address", ""),
            "dropoff_address": b.get("dropoff_address", ""),
            "pickup_date": b.get("pickup_date", ""),
            "pickup_time": b.get("pickup_time", ""),
            "transfer_type": b.get("transfer_type", ""),
            "distance_km": b.get("distance_km"),
            "price_per_km": b.get("price_per_km"),
            "payment_method": b.get("payment_method"),
            "notes": b.get("notes"),
            "created_at": b.get("created_at", datetime.now(timezone.utc)),
            "price_ttc": breakdown["price_ttc"],
            "price_ht": breakdown["price_ht"],
            "tva_client": breakdown["tva_client"],
            "commission_ttc": breakdown["commission_ttc"],
            "commission_ht": breakdown["commission_ht"],
            "tva_commission": breakdown["tva_commission"],
            "driver_earning": breakdown["driver_earning"],
            "tva_client_rate": resolved_client_tva_rate,
            "tva_commission_rate": settings["tva_commission_rate"],
            "commission_rate": settings["commission_rate"],
            "client_invoice_number": client_inv["invoice_number"] if client_inv else None,
            "driver_invoice_number": driver_inv["invoice_number"] if driver_inv else None,
            "commission_invoice_number": commission_inv["invoice_number"] if commission_inv else None,
        })
    return result

@api_router.get("/driver/earnings", response_model=List[DriverEarning])
async def get_driver_earnings(request: Request):
    driver = await require_driver(request)
    settings = await get_commission_settings()

    bookings = await db.bookings.find(
        {**financial_booking_query(), "driver_id": driver["id"]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(1000)

    earnings = []
    for booking in bookings:
        breakdown = resolve_financial_breakdown(booking, settings)
        earnings.append(DriverEarning(
            booking_id=booking["id"],
            pickup_address=booking.get("pickup_address", ""),
            dropoff_address=booking.get("dropoff_address", ""),
            pickup_date=booking.get("pickup_date", ""),
            pickup_time=booking.get("pickup_time", ""),
            price_ttc=breakdown["price_ttc"],
            commission_ttc=breakdown["commission_ttc"],
            driver_earning=breakdown["driver_earning"],
            status=booking.get("status", ""),
            created_at=booking.get("created_at", datetime.now(timezone.utc))
        ))

    active_booking_ids = await db.bookings.distinct(
        "id",
        {
            "admin_deleted_at": {"$exists": False},
            "driver_id": driver["id"],
        },
    )
    report = await supplementary_report(
        db,
        driver_id=driver["id"],
        booking_ids=set(active_booking_ids),
    )
    for invoice in report["invoices"]:
        effective = 0 if invoice.get("credit") else 1
        earnings.append(DriverEarning(
            booking_id=invoice["booking_id"], entry_id=invoice["id"], is_supplementary=True,
            pickup_address=f"Facture complémentaire {invoice['invoice_number']}",
            dropoff_address="Avoir intégral" if invoice.get("credit") else "Frais facturés",
            pickup_date=invoice["issued_at"].strftime("%d/%m/%Y"), pickup_time="",
            price_ttc=effective * invoice["amount_ttc_cents"] / 100,
            commission_ttc=effective * invoice["commission_cents"] / 100,
            driver_earning=effective * invoice["driver_cents"] / 100, status="INVOICED",
            created_at=invoice["issued_at"],
        ))
    return earnings

@api_router.get("/admin/quotes/{booking_id}/pdf")
async def download_admin_quote_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "quote")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=devis-client-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/admin/invoices/{booking_id}/pdf")
async def download_admin_invoice_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    ensure_client_invoice_available(booking)
    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "invoice")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-client-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/admin/invoices/{booking_id}/driver-pdf")
async def download_admin_driver_invoice_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "driver")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-chauffeur-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/admin/invoices/{booking_id}/commission-pdf")
async def download_admin_commission_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "commission")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-commission-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/admin/invoices/{booking_id}/activity-pdf")
async def download_admin_activity_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "activity")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=releve-activite-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/admin/orders/{booking_id}/pdf")
async def download_admin_order_pdf(booking_id: str, request: Request):
    await require_admin(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking or booking.get("admin_deleted_at"):
        raise HTTPException(status_code=404, detail="Réservation non trouvée")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "order")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=bon-de-commande-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/driver/invoices")
async def get_driver_invoices(request: Request):
    """Returns the driver's completed bookings with financial breakdown and invoice numbers."""
    driver = await require_driver(request)
    settings = await get_commission_settings()

    bookings = await db.bookings.find(
        {**financial_booking_query(), "driver_id": driver["id"]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(1000)

    result = []
    for b in bookings:
        breakdown = resolve_financial_breakdown(b, settings)
        driver_inv = await db.invoices.find_one({"booking_id": b["id"], "type": "driver"}, {"_id": 0})

        result.append({
            "booking_id": b["id"],
            "client_name": b.get("client_name", "N/A"),
            "pickup_address": b.get("pickup_address", ""),
            "dropoff_address": b.get("dropoff_address", ""),
            "pickup_date": b.get("pickup_date", ""),
            "pickup_time": b.get("pickup_time", ""),
            "transfer_type": b.get("transfer_type", ""),
            "created_at": b.get("created_at", datetime.now(timezone.utc)),
            "price_ttc": breakdown["price_ttc"],
            "commission_ttc": breakdown["commission_ttc"],
            "driver_earning": breakdown["driver_earning"],
            "invoice_number": driver_inv["invoice_number"] if driver_inv else None,
        })
    return result

@api_router.get("/driver/invoices/{booking_id}/pdf")
async def download_driver_invoice_pdf(booking_id: str, request: Request):
    driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette facture")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "driver")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-chauffeur-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/driver/invoices/{booking_id}/order-pdf")
async def download_driver_order_pdf(booking_id: str, request: Request):
    driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "order")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=bon-commande-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/driver/invoices/{booking_id}/commission-pdf")
async def download_driver_commission_pdf(booking_id: str, request: Request):
    driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "commission")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-commission-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/driver/invoices/{booking_id}/activity-pdf")
async def download_driver_activity_pdf(booking_id: str, request: Request):
    driver = await require_driver(request)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("driver_id") != driver["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé")

    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "activity")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=releve-activite-{booking_short_reference(booking_id)}.pdf"}
    )

@api_router.get("/client/invoices/{booking_id}/pdf")
async def download_client_invoice_pdf(booking_id: str, request: Request):
    user = await get_current_user(request)
    if user.get("role") != "client":
        raise HTTPException(status_code=403, detail="Accès client requis")

    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Réservation non trouvée")
    if booking.get("client_id") != user["id"]:
        raise HTTPException(status_code=403, detail="Accès refusé à cette facture")

    ensure_client_invoice_available(booking)
    settings = await get_commission_settings()
    pdf_bytes, _ = await generate_and_store_document(booking, settings, "invoice")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=facture-{booking_short_reference(booking_id)}.pdf"}
    )

# ==================== ROOT ROUTE ====================

@api_router.get("/")
async def root():
    return {"message": "Econnect VTC API", "version": "1.0.0"}

# Include router and setup
map_service = MapService()

def require_booking_coordinates(booking):
    if not booking.pickup_address.strip() or not booking.dropoff_address.strip():
        raise HTTPException(422, "Les adresses de départ et d’arrivée sont nécessaires.")
    if any(getattr(booking, key) is None for key in ("pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng")):
        raise HTTPException(422, "Géocodez les adresses de départ et d’arrivée avant de réserver.")


def validate_booking_location_update(booking, update):
    changed = any(key in update and update[key] != booking.get(key) for key in (
        "pickup_address", "dropoff_address", "pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng",
    ))
    if not changed and not set(update).intersection(BookingCoordinates.model_fields):
        return update
    if changed:
        for key in ("pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng"):
            if update.get(key) is None:
                raise HTTPException(422, "Géocodez les adresses avant de modifier le trajet.")
        if not all(key in update for key in ("distance_km", "duration_minutes")):
            raise HTTPException(422, "La distance et la durée du nouveau trajet sont nécessaires.")
        if not all(isinstance(update.get(key, booking.get(key)), str) and update.get(key, booking.get(key)).strip() for key in ("pickup_address", "dropoff_address")):
            raise HTTPException(422, "Adresses invalides.")
    try:
        validated = BookingCoordinates.model_validate({**{key: booking.get(key) for key in BookingCoordinates.model_fields}, **update})
    except ValidationError:
        raise HTTPException(422, "Coordonnées ou métriques du trajet invalides.")
    return {**update, **validated.model_dump(include=set(update) & set(BookingCoordinates.model_fields))}

async def read_map_body(request):
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > 4096:
            raise HTTPException(413, "Requête trop volumineuse.")
    request._body = bytes(content)


@app.middleware("http")
async def protect_map_requests(request: Request, call_next):
    if request.method != "OPTIONS" and (request.url.path.startswith("/api/map/") or request.url.path == "/api/estimate-price"):
        try:
            origin = request.headers.get("origin")
            if origin and origin not in get_cors_origins():
                raise HTTPException(403, "Origine de la requête non autorisée.")
            identity = request.client.host if request.client else "unknown"
            await enforce_map_limits(db, identity, None, JWT_SECRET)
            account = await get_current_user(request) if request.cookies.get("access_token") or request.headers.get("Authorization") else None
            if account:
                await enforce_map_limits(db, identity, account["id"], JWT_SECRET, include_public=False)
            if len(str(request.url)) > 4096:
                raise HTTPException(414, "Requête trop longue.")
            if request.method == "POST":
                try:
                    await asyncio.wait_for(read_map_body(request), timeout=3)
                except asyncio.TimeoutError:
                    raise HTTPException(408, "Délai de réception de la requête dépassé.")
        except HTTPException as exc:
            headers = dict(exc.headers or {})
            if request.headers.get("origin") in get_cors_origins():
                headers.update({
                    "Access-Control-Allow-Origin": request.headers["origin"],
                    "Access-Control-Allow-Credentials": "true",
                    "Vary": "Origin",
                })
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)
    return await call_next(request)


@api_router.post("/map/search")
async def search_map_addresses(payload: MapSearchRequest):
    query = payload.q.strip()
    if not 3 <= len(query) <= 200 or any(ord(char) < 32 for char in query):
        raise HTTPException(422, "Saisissez une adresse de 3 à 200 caractères.")
    return await map_service.request("/api/", {"q": query, "lang": "fr", "limit": 5, "lat": 48.8566, "lon": 2.3522})


@api_router.post("/map/reverse")
async def reverse_map_address(position: MapPosition):
    return await map_service.request("/reverse", {"lat": position.lat, "lon": position.lng, "lang": "fr", "limit": 1})


@api_router.post("/map/route")
async def calculate_map_route(payload: MapRouteRequest):
    if abs(payload.pickup.lat - payload.dropoff.lat) > 30 or abs(payload.pickup.lng - payload.dropoff.lng) > 45:
        raise HTTPException(422, "Trajet trop long pour une réservation.")
    coordinates = f"{payload.pickup.lng},{payload.pickup.lat};{payload.dropoff.lng},{payload.dropoff.lat}"
    data = await map_service.request(f"/route/v1/driving/{coordinates}", {"overview": "full", "geometries": "geojson", "steps": "false"}, routing=True)
    return validate_route_response(data)


app.include_router(api_router)

# ==================== STARTUP EVENTS ====================

@app.on_event("startup")
async def startup_event():
    await db.map_request_limits.create_index("expires_at", expireAfterSeconds=0)
    await db.activation_code_limits.create_index("expires_at", expireAfterSeconds=0)
    await db.public_booking_limits.create_index("expires_at", expireAfterSeconds=0)
    # Create indexes
    await db.users.create_index("email", unique=True)
    await db.users.create_index("id", unique=True)
    await db.bookings.create_index("id", unique=True)
    await db.bookings.create_index("client_id")
    await db.bookings.create_index("driver_id")
    await db.bookings.create_index("status")
    await db.vehicle_categories.create_index("id", unique=True)
    await db.landing_page_pricing.create_index("key", unique=True)
    await db.fixed_transfer_fares.create_index("key", unique=True)
    await migrate_fixed_transfer_fares()
    await db.commission_settings.create_index("id", unique=True)
    await db.invoices.create_index("id", unique=True)
    await db.invoices.create_index("booking_id")
    await db.invoices.create_index([("booking_id", 1), ("type", 1)], unique=True)
    await db.course_documents.create_index("id", unique=True)
    await db.course_documents.create_index("course_id")
    await db.course_documents.create_index([("course_id", 1), ("type", 1)], unique=True)
    await db.booking_status_history.create_index("id", unique=True)
    await db.booking_status_history.create_index("course_id")
    await db.email_verification_tokens.create_index("token_hash", unique=True)
    await db.email_verification_tokens.create_index("user_id")

    # Bootstrap admin user
    # ADMIN_EMAIL and ADMIN_PASSWORD must be supplied explicitly via environment
    # variables. No default credentials are used. The admin account is only
    # created when it does not already exist in the database. The password is
    # never reset automatically on subsequent start-ups.
    admin_email = os.environ.get("ADMIN_EMAIL", "").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()

    if admin_email and admin_password:
        existing_admin = await db.users.find_one({"email": admin_email})
        if not existing_admin:
            admin_doc = {
                "id": str(uuid.uuid4()),
                "email": admin_email,
                "name": "Administrateur",
                "phone": None,
                "password_hash": hash_password(admin_password),
                "role": "admin",
                "email_verified": True,
                "created_at": datetime.now(timezone.utc)
            }
            await db.users.insert_one(admin_doc)
            logger.info(f"Admin user bootstrapped: {admin_email}")
        else:
            logger.info(f"Admin user already exists, skipping bootstrap: {admin_email}")
    else:
        logger.info("ADMIN_EMAIL or ADMIN_PASSWORD not set – skipping admin bootstrap")

    await ensure_default_vehicle_categories()

    existing_settings = await db.commission_settings.count_documents({})
    if existing_settings == 0:
        await db.commission_settings.insert_one({
            "id": str(uuid.uuid4()),
            "commission_rate": 0.10,
            "tva_client_rate": 0.10,
            "tva_commission_rate": 0.20,
            "company_name": "Econnect VTC",
            "company_address": "À compléter",
            "company_phone": "À compléter",
            "company_email": "À compléter",
            "company_siret": "À compléter",
            "company_vtc_number": "À compléter",
            "updated_at": datetime.now(timezone.utc)
        })
        logger.info("Default commission settings created")

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
