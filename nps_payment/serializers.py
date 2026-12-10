from rest_framework import serializers

from common.branch_scope import (
    can_override_branch,
    get_accessible_branch_ids,
    resolve_request_branch,
)

from .models import NPSConfig, NPSTransaction


def _normalize_branch_input(data):
    """Map branch_id -> branch when branch is omitted or blank."""
    data_copy = data.copy() if hasattr(data, "copy") else dict(data)
    if not data_copy.get("branch") and data_copy.get("branch_id"):
        data_copy["branch"] = data_copy["branch_id"]
    return data_copy


class NPSConfigSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(
        source="branch.name", read_only=True, allow_null=True
    )

    class Meta:
        model = NPSConfig
        fields = [
            "id",
            "branch",
            "branch_name",
            "merchant_id",
            "merchant_name",
            "api_username",
            "api_password",
            "secret_key",
            "is_sandbox",
            "is_enabled",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            "branch": {"required": False, "allow_null": True},
            "api_password": {"write_only": True, "required": False, "allow_blank": True},
            "secret_key": {"write_only": True, "required": False, "allow_blank": True},
        }

    def to_internal_value(self, data):
        return super().to_internal_value(_normalize_branch_input(data))

    def validate_branch(self, value):
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None
        if user is None or not getattr(user, "is_authenticated", False):
            return value
        if can_override_branch(user):
            return value
        if value is None:
            raise serializers.ValidationError(
                "You must select an assigned branch for this NPS configuration."
            )
        accessible = get_accessible_branch_ids(user)
        if value.pk not in accessible:
            raise serializers.ValidationError(
                "You do not have permission to assign this branch."
            )
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None

        # Resolve default branch on create (or enforce branch for non-superadmin)
        if "branch" not in attrs:
            if self.instance is None:
                resolved = resolve_request_branch(request)
                if resolved is not None:
                    attrs["branch"] = resolved
                elif user and not can_override_branch(user):
                    raise serializers.ValidationError(
                        {"branch": "Select a branch to configure NPS payment."}
                    )
        elif attrs["branch"] is None and user and not can_override_branch(user):
            raise serializers.ValidationError(
                {"branch": "You do not have permission to create a global NPS configuration."}
            )

        target_branch = (
            attrs["branch"]
            if "branch" in attrs
            else getattr(self.instance, "branch", None)
        )

        # Enforce at most one NPSConfig per branch (and one global config when branch is null)
        duplicate_qs = NPSConfig.objects.all()
        if self.instance is not None:
            duplicate_qs = duplicate_qs.exclude(pk=self.instance.pk)
        if target_branch is not None:
            if duplicate_qs.filter(branch=target_branch).exists():
                raise serializers.ValidationError(
                    {
                        "branch": (
                            f"NPS configuration already exists for branch '{target_branch.name}'."
                        )
                    }
                )
        elif duplicate_qs.filter(branch__isnull=True).exists():
            raise serializers.ValidationError(
                {"branch": "A global NPS configuration (without a branch) already exists."}
            )

        # Credentials: required on create, preserved when omitted/blank on update
        for secret_field in ("api_password", "secret_key"):
            val = attrs.get(secret_field)
            if self.instance is None:
                if not val or not str(val).strip():
                    raise serializers.ValidationError(
                        {secret_field: "This field is required."}
                    )
            else:
                if secret_field in attrs and (val is None or not str(val).strip()):
                    attrs.pop(secret_field)

        return attrs


class NPSInitiatePaymentSerializer(serializers.Serializer):
    order_number = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text="Order number (e.g., ORD_482931).",
    )
    order_id = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text="Alias for order_number.",
    )
    branch = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    branch_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    remarks = serializers.CharField(max_length=255, required=False, allow_blank=True)
    instrument_code = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )
    response_url = serializers.URLField(required=False, allow_blank=True)


class NPSServiceChargeQuerySerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    instrument_code = serializers.CharField(max_length=100)
    branch = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    branch_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class NPSTransactionSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(
        source="order.order_number", read_only=True, allow_null=True
    )
    branch = serializers.IntegerField(
        source="order.branch_id", read_only=True, allow_null=True
    )
    branch_name = serializers.CharField(
        source="order.branch.name", read_only=True, allow_null=True
    )

    class Meta:
        model = NPSTransaction
        fields = "__all__"
