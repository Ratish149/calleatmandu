"""Service layer for sending and verifying 6-digit phone OTPs."""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from sms_management.models import PhoneOTP, SMSLog
from sms_management.services.constants import resolve_branch_brand_name
from sms_management.services.nestsms_service import NestSMSError, NestSMSService

logger = logging.getLogger(__name__)

OTP_EXPIRY_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 60


def generate_otp_code() -> str:
    """Generate a cryptographically secure 6-digit OTP."""
    return f"{secrets.randbelow(900000) + 100000}"


def send_otp(phone_number: str, branch=None) -> PhoneOTP:
    """Create a 6-digit OTP for the phone number, send it via NestSMS, and log to SMSLog."""
    otp_code = generate_otp_code()
    expires_at = timezone.now() + timedelta(minutes=OTP_EXPIRY_MINUTES)
    business_name = resolve_branch_brand_name(branch)
    print(
        f"[OTP] branch={branch!r} branch_id={getattr(branch, 'id', None)} business_name={business_name!r}"
    )

    otp_record = PhoneOTP.objects.create(
        phone_number=phone_number,
        otp_code=otp_code,
        expires_at=expires_at,
    )

    message = f"Your {business_name} verification code is {otp_code}. It expires in {OTP_EXPIRY_MINUTES} minutes."
    sms_log = SMSLog.objects.create(
        branch=branch,
        phone_number=phone_number,
        message=message,
        status=SMSLog.Status.PENDING,
    )

    template_id = (
        getattr(settings, "NESTSMS_OTP_TEMPLATE_ID", "") or ""
    ).strip() or None
    variables = (
        {
            "companyName": business_name,
            "otp": otp_code,
            "expiry": str(OTP_EXPIRY_MINUTES),
        }
        if template_id
        else None
    )

    print(
        f"[OTP] branch={branch!r} branch_id={getattr(branch, 'id', None)} business_name={business_name!r} variables={variables!r}"
    )

    try:
        response_payload = NestSMSService().send_sms(
            to=phone_number,
            message=message,
            message_type="otp",
            template_id=template_id,
            variables=variables,
        )
        sms_log.status = SMSLog.Status.SENT
        sms_log.sent_at = timezone.now()
        sms_log.response_payload = response_payload or {}
        sms_log.job_id = str(
            (response_payload or {}).get("job_id")
            or (response_payload or {}).get("message_id")
            or ""
        )
        sms_log.save(
            update_fields=[
                "status",
                "sent_at",
                "response_payload",
                "job_id",
                "updated_at",
            ]
        )
    except NestSMSError as exc:
        logger.error("Failed to send OTP SMS to %s: %s", phone_number, exc)
        sms_log.status = SMSLog.Status.FAILED
        sms_log.error_message = str(exc)
        sms_log.response_payload = exc.payload or {}
        sms_log.save(
            update_fields=["status", "error_message", "response_payload", "updated_at"]
        )
        raise ValidationError({"detail": f"Failed to send OTP: {exc}"}) from exc

    return otp_record


def verify_otp(phone_number: str, otp_code: str) -> PhoneOTP:
    """Verify the latest pending OTP for a phone number."""
    otp_record = (
        PhoneOTP.objects
        .filter(phone_number=phone_number, is_verified=False)
        .order_by("-created_at")
        .first()
    )
    if not otp_record:
        raise ValidationError({"detail": "No pending OTP found for this phone number."})

    if timezone.now() > otp_record.expires_at:
        raise ValidationError({"detail": "OTP has expired. Please request a new one."})

    if otp_record.attempts >= OTP_MAX_ATTEMPTS:
        raise ValidationError({
            "detail": "Maximum verification attempts exceeded. Please request a new OTP."
        })

    if otp_record.otp_code != otp_code:
        otp_record.attempts += 1
        otp_record.save(update_fields=["attempts", "updated_at"])
        raise ValidationError({"otp": "Invalid OTP code."})

    otp_record.is_verified = True
    otp_record.verified_at = timezone.now()
    otp_record.save(update_fields=["is_verified", "verified_at", "updated_at"])
    return otp_record


def resend_otp(phone_number: str, branch=None) -> PhoneOTP:
    """Enforce resend cooldown, expire previous pending OTPs, and send a new 6-digit OTP."""
    now = timezone.now()
    latest_pending = (
        PhoneOTP.objects
        .filter(phone_number=phone_number, is_verified=False)
        .order_by("-created_at")
        .first()
    )
    if latest_pending:
        elapsed = (now - latest_pending.created_at).total_seconds()
        if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
            wait_seconds = int(OTP_RESEND_COOLDOWN_SECONDS - elapsed)
            raise ValidationError({
                "detail": f"Please wait {wait_seconds} seconds before resending OTP."
            })
        PhoneOTP.objects.filter(phone_number=phone_number, is_verified=False).update(
            expires_at=now
        )

    return send_otp(phone_number, branch=branch)
