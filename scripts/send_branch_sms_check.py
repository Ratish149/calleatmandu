import argparse
import os
import sys
from pathlib import Path
from types import SimpleNamespace

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "calleatmandu.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from rest_framework.exceptions import ValidationError  # noqa: E402

from account.models import Branch  # noqa: E402
from sms_management.models import SMSLog, SMSSettings  # noqa: E402
from sms_management.services.constants import resolve_branch_brand_name  # noqa: E402
from sms_management.services.order_sms_service import OrderSMSService  # noqa: E402
from sms_management.services.otp_service import (  # noqa: E402
    OTP_EXPIRY_MINUTES,
    generate_otp_code,
    send_otp,
)


def _preview_post_delivery_message(branch) -> str:
    sms_settings = SMSSettings.get_for_branch(branch)
    default_template = (
        getattr(settings, "POST_DELIVERY_SMS_TEMPLATE", "")
        or SMSSettings.DEFAULT_MESSAGE
    )
    template = (
        (sms_settings.message_template or "").strip() if sms_settings else ""
    ) or default_template
    sample_order = SimpleNamespace(
        pk=999,
        order_number="TEST-999",
        customer_name="Customer",
        branch=branch,
    )
    return OrderSMSService._render_template(template, sample_order)


def run_branch_sms_check(phone_number: str, dry_run: bool = False) -> None:
    branches = list(Branch.objects.order_by("id"))
    if not branches:
        print("No branches found in database.")
        return

    print(f"Target phone: {phone_number}")
    print(
        f"Total branches: {len(branches)} | Mode: {'DRY RUN' if dry_run else 'LIVE SEND'}"
    )
    print("-" * 70)

    for branch in branches:
        brand_name = resolve_branch_brand_name(branch)
        post_delivery_preview = _preview_post_delivery_message(branch)

        print(f"Branch #{branch.id}: {branch.name!r} (slug={branch.slug!r})")
        print(f"  Resolved brand: {brand_name}")
        print(f"  Post-delivery preview: {post_delivery_preview}")

        if dry_run:
            otp_code = generate_otp_code()
            otp_preview = (
                f"Your {brand_name} verification code is {otp_code}. "
                f"It expires in {OTP_EXPIRY_MINUTES} minutes."
            )
            print(f"  OTP preview: {otp_preview}")
        else:
            try:
                otp_record = send_otp(phone_number, branch=branch)
                latest_log = (
                    SMSLog.objects
                    .filter(branch=branch, phone_number=phone_number)
                    .order_by("-created_at")
                    .first()
                )
                print(
                    f"  OTP SENT: code={otp_record.otp_code} "
                    f"status={getattr(latest_log, 'status', 'UNKNOWN')} "
                    f"message={getattr(latest_log, 'message', '')!r}"
                )
            except ValidationError as exc:
                print(f"  OTP FAILED (ValidationError): {exc.detail}")
            except Exception as exc:  # noqa: BLE001
                print(f"  OTP FAILED ({type(exc).__name__}): {exc}")

        print("-" * 70)


def main():
    parser = argparse.ArgumentParser(
        description="Send/preview branch-specific SMS messages for all available branches."
    )
    parser.add_argument(
        "--phone",
        default="9803341347",
        help="Target phone number (default: 9803341347).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview resolved brand and messages without sending live SMS.",
    )
    args = parser.parse_args()
    run_branch_sms_check(phone_number=args.phone, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
