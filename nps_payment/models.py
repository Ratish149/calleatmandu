from django.db import models

from .constants import TRANSACTION_STATUS_CHOICES


class NPSConfig(models.Model):
    branch = models.OneToOneField(
        "user_account.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nps_config",
        db_index=True,
        help_text="Branch associated with this NPS configuration (null for global fallback).",
    )
    merchant_id = models.CharField(max_length=100)
    merchant_name = models.CharField(max_length=100)
    api_username = models.CharField(max_length=100)
    api_password = models.CharField(max_length=255)
    secret_key = models.CharField(max_length=255)
    is_sandbox = models.BooleanField(default=False)
    is_enabled = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "NPS Configuration"
        verbose_name_plural = "NPS Configurations"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["branch", "is_enabled"]),
        ]

    def __str__(self):
        branch_label = self.branch.name if self.branch else "Global"
        env_label = "Sandbox" if self.is_sandbox else "Live"
        return f"{self.merchant_name} - {branch_label} ({env_label})"


class NPSTransaction(models.Model):
    order = models.ForeignKey(
        "order.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nps_transactions",
    )
    merchant_txn_id = models.CharField(max_length=100, unique=True, db_index=True)
    process_id = models.CharField(max_length=255, null=True, blank=True)
    gateway_txn_id = models.CharField(max_length=255, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    service_charge = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, null=True, blank=True
    )
    status = models.CharField(
        max_length=20,
        choices=TRANSACTION_STATUS_CHOICES,
        default="Pending",
        db_index=True,
    )
    institution = models.CharField(max_length=150, null=True, blank=True)
    instrument = models.CharField(max_length=150, null=True, blank=True)
    transaction_remarks = models.TextField(null=True, blank=True)
    cbs_message = models.TextField(null=True, blank=True)
    raw_response = models.JSONField(default=dict, blank=True, null=True)
    webhook_received_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["merchant_txn_id"]),
        ]

    def __str__(self):
        return f"NPS {self.merchant_txn_id} - Npr {self.amount} ({self.status})"
