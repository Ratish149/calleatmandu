"""NestSMS configuration defaults and SMS message template."""

import os

from dotenv import load_dotenv

load_dotenv()

NESTSMS_API_KEY = os.getenv("NESTSMS_API_KEY", "")
NESTSMS_BASE_URL = os.getenv(
    "NESTSMS_BASE_URL", "https://auth.nestsms.com/api/v1/sms"
).rstrip("/")
NESTSMS_SENDER_ID = os.getenv("NESTSMS_SENDER_ID", "")
NESTSMS_TIMEOUT_SECONDS = int(os.getenv("NESTSMS_TIMEOUT_SECONDS", "30"))

POST_DELIVERY_SMS_DELAY_MINUTES = int(
    os.getenv("POST_DELIVERY_SMS_DELAY_MINUTES", "30")
)

DEFAULT_BRAND_NAME = "CallEatMandu"
JUNELI_BITES_BRAND_NAME = "Juneli Bites"

POST_DELIVERY_SMS_TEMPLATE = os.getenv(
    "POST_DELIVERY_SMS_TEMPLATE",
    "Dear {customer_name}, how was your {brand_name} order #{order_number}? "
    "We hope you enjoyed your meal. Thank you!",
)


def resolve_branch_brand_name(branch=None) -> str:
    """
    Resolve the customer-facing brand name for a branch.
    Returns 'Juneli Bites' for Juneli Bites branches and 'CallEatMandu' otherwise.
    """
    if not branch:
        return DEFAULT_BRAND_NAME

    name = (getattr(branch, "name", None) or "").strip().lower()
    slug = (getattr(branch, "slug", None) or "").strip().lower()
    if "juneli" in name or "juneli" in slug:
        return JUNELI_BITES_BRAND_NAME
    if "calleatmandu" in name or "calleatmandu" in slug:
        return DEFAULT_BRAND_NAME
    return DEFAULT_BRAND_NAME
