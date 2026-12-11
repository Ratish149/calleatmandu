from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.generics import (
    GenericAPIView,
    ListCreateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from common.branch_scope import (
    can_override_branch,
    resolve_request_branch,
    resolve_request_branch_id,
)
from common.permissions import IsAdminRole, IsStaffOrOperationalRole
from common.utils import CustomPagination
from sms_management.filters import SMSLogFilter, SMSSettingsFilter
from sms_management.models import SMSLog, SMSSettings
from sms_management.serializers import (
    SendOTPSerializer,
    SMSLogSerializer,
    SMSSettingsSerializer,
    VerifyOTPSerializer,
)
from sms_management.services.otp_service import resend_otp, send_otp, verify_otp


def _sms_settings_for_request(request):
    """SMS settings scoped to the effective request branch."""
    qs = SMSSettings.objects.select_related("branch").all()
    branch_id = resolve_request_branch_id(request)
    if branch_id:
        return qs.filter(branch_id=branch_id)
    if can_override_branch(getattr(request, "user", None)):
        return qs
    return qs.none()


class SMSSettingsListCreateAPIView(ListCreateAPIView):
    """
    List / create SMS settings for the authenticated user's branch only.
    On create, branch is taken from the user token (user.branch).
    """

    serializer_class = SMSSettingsSerializer
    permission_classes = [IsAdminRole]
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SMSSettingsFilter
    search_fields = ["branch__name", "message_template"]
    ordering_fields = ["created_at", "updated_at", "delay_minutes", "is_enabled"]
    ordering = ["branch__name"]

    def get_queryset(self):
        return _sms_settings_for_request(self.request)


class SMSSettingsRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """Retrieve / update / delete SMS settings for the user's branch only."""

    serializer_class = SMSSettingsSerializer
    permission_classes = [IsAdminRole]
    lookup_field = "pk"

    def get_queryset(self):
        return _sms_settings_for_request(self.request)


def _sms_logs_for_request(request):
    """SMS logs scoped to the effective request branch."""
    qs = SMSLog.objects.select_related("order", "branch", "created_by").all()
    branch_id = resolve_request_branch_id(request)
    if branch_id:
        return qs.filter(branch_id=branch_id)
    if can_override_branch(getattr(request, "user", None)):
        return qs
    return qs.none()


class SMSLogListCreateAPIView(ListCreateAPIView):
    """
    List / create SMS logs for the authenticated user's branch only.
    - GET: paginated list (staff)
    - POST: create a log record (staff); does not auto-send via NestSMS
    """

    serializer_class = SMSLogSerializer
    permission_classes = [IsStaffOrOperationalRole]
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SMSLogFilter
    search_fields = [
        "phone_number",
        "message",
        "job_id",
        "order__order_number",
        "branch__name",
    ]
    ordering_fields = ["created_at", "scheduled_at", "sent_at", "status"]
    ordering = ["-created_at"]

    def get_queryset(self):
        return _sms_logs_for_request(self.request)


class SendOTPAPIView(GenericAPIView):
    """Send a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Send] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = send_otp(serializer.validated_data["phone_number"], branch=branch)
        return Response(
            {
                "detail": "OTP sent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )


class ResendOTPAPIView(GenericAPIView):
    """Resend a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Resend] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = resend_otp(
            serializer.validated_data["phone_number"], branch=branch
        )
        return Response(
            {
                "detail": "OTP resent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )


class VerifyOTPAPIView(GenericAPIView):
    """Verify a 6-digit OTP for a phone number."""

    serializer_class = VerifyOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        otp_record = verify_otp(
            serializer.validated_data["phone_number"],
            serializer.validated_data["otp"],
        )
        return Response(
            {
                "detail": "OTP verified successfully.",
                "phone_number": otp_record.phone_number,
                "is_verified": otp_record.is_verified,
                "verified_at": otp_record.verified_at,
            },
            status=status.HTTP_200_OK,
        )


class ResendOTPAPIView(GenericAPIView):
    """Resend a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Resend] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = resend_otp(
            serializer.validated_data["phone_number"], branch=branch
        )
        return Response(
            {
                "detail": "OTP resent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )

    def perform_create(self, serializer):
        user = self.request.user if self.request.user.is_authenticated else None
        branch = resolve_request_branch(self.request) or (
            getattr(user, "branch", None) if user else None
        )
        serializer.save(created_by=user, branch=branch)


class SMSLogRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """Retrieve / update / delete a single SMS log for the user's branch only."""

    serializer_class = SMSLogSerializer
    permission_classes = [IsStaffOrOperationalRole]
    lookup_field = "pk"

    def get_queryset(self):
        return _sms_logs_for_request(self.request)


class SendOTPAPIView(GenericAPIView):
    """Send a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Send] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = send_otp(serializer.validated_data["phone_number"], branch=branch)
        return Response(
            {
                "detail": "OTP sent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )


class ResendOTPAPIView(GenericAPIView):
    """Resend a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Resend] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = resend_otp(
            serializer.validated_data["phone_number"], branch=branch
        )
        return Response(
            {
                "detail": "OTP resent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )


class VerifyOTPAPIView(GenericAPIView):
    """Verify a 6-digit OTP for a phone number."""

    serializer_class = VerifyOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        otp_record = verify_otp(
            serializer.validated_data["phone_number"],
            serializer.validated_data["otp"],
        )
        return Response(
            {
                "detail": "OTP verified successfully.",
                "phone_number": otp_record.phone_number,
                "is_verified": otp_record.is_verified,
                "verified_at": otp_record.verified_at,
            },
            status=status.HTTP_200_OK,
        )


class ResendOTPAPIView(GenericAPIView):
    """Resend a 6-digit OTP to a phone number."""

    serializer_class = SendOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        print(f"[OTP Resend] payload={request.data}")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get("branch")
        otp_record = resend_otp(
            serializer.validated_data["phone_number"], branch=branch
        )
        return Response(
            {
                "detail": "OTP resent successfully.",
                "phone_number": otp_record.phone_number,
                "expires_at": otp_record.expires_at,
            },
            status=status.HTTP_200_OK,
        )
