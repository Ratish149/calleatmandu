from django.urls import path

from sms_management.views import (
    ResendOTPAPIView,
    SendOTPAPIView,
    SMSLogListCreateAPIView,
    SMSLogRetrieveUpdateDestroyAPIView,
    SMSSettingsListCreateAPIView,
    SMSSettingsRetrieveUpdateDestroyAPIView,
    VerifyOTPAPIView,
)

app_name = "sms_management"

urlpatterns = [
    path(
        "sms/settings/",
        SMSSettingsListCreateAPIView.as_view(),
        name="sms-settings-list",
    ),
    path(
        "sms/settings/<int:pk>/",
        SMSSettingsRetrieveUpdateDestroyAPIView.as_view(),
        name="sms-settings-detail",
    ),
    path("sms/logs/", SMSLogListCreateAPIView.as_view(), name="sms-log-list"),
    path(
        "sms/logs/<int:pk>/",
        SMSLogRetrieveUpdateDestroyAPIView.as_view(),
        name="sms-log-detail",
    ),
    path("sms/otp/send/", SendOTPAPIView.as_view(), name="sms-otp-send"),
    path("sms/otp/resend/", ResendOTPAPIView.as_view(), name="sms-otp-resend"),
    path("sms/otp/verify/", VerifyOTPAPIView.as_view(), name="sms-otp-verify"),
]
