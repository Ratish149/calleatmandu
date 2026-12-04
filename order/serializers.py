from django.contrib.auth import get_user_model
from rest_framework import serializers

from account.models import Branch
from account.serializers import BranchSerializer
from order.models import (
    ActivityLog,
    Order,
    OrderConfig,
    OrderItem,
    OrderItemExtra,
    OrderStatusHistory,
)

User = get_user_model()

# ---------------------------------------------------------------------------
# Status History
# ---------------------------------------------------------------------------


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = OrderStatusHistory
        fields = [
            "id",
            "old_status",
            "status",
            "comment",
            "changed_by",
            "changed_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def get_changed_by_name(self, obj):
        if obj.changed_by:
            full_name = obj.changed_by.get_full_name().strip()
            return full_name if full_name else obj.changed_by.username
        return None


# ---------------------------------------------------------------------------
# Extras
# ---------------------------------------------------------------------------


class OrderItemExtraCreateSerializer(serializers.Serializer):
    """Used when submitting an order — reference the extra by its id."""

    extra_id = serializers.IntegerField()


class OrderItemExtraSerializer(serializers.ModelSerializer):
    """Read-only representation of a selected extra on an order item."""

    class Meta:
        model = OrderItemExtra
        fields = ["id", "extra", "extra_name", "additional_price"]


# ---------------------------------------------------------------------------
# Order Item
# ---------------------------------------------------------------------------


class OrderItemCreateSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1)
    extras = OrderItemExtraCreateSerializer(many=True, required=False, default=list)


class OrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    selected_extras = OrderItemExtraSerializer(many=True, read_only=True)

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit_price",
            "extras_price",
            "subtotal",
            "selected_extras",
        ]


# ---------------------------------------------------------------------------
# Order
# ---------------------------------------------------------------------------


class OrderCreateSerializer(serializers.Serializer):
    customer_name = serializers.CharField(
        max_length=150, required=False, allow_null=True
    )
    phone_number = serializers.CharField(max_length=20, required=False, allow_null=True)
    delivery_location = serializers.CharField(
        max_length=255, required=False, allow_null=True
    )
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(),
        required=False,
        allow_null=True,
        help_text="Optional selected city/branch. Defaults to nearest from coordinates.",
    )
    latitude = serializers.FloatField(required=False, allow_null=True)
    longitude = serializers.FloatField(required=False, allow_null=True)
    special_note = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    promo_code = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    payment_type = serializers.ChoiceField(
        choices=Order.PaymentType.choices,
        default=Order.PaymentType.COD,
        required=False,
    )
    order_type = serializers.ChoiceField(
        choices=Order.OrderType.choices,
        default=Order.OrderType.DELIVERY,
        required=False,
        allow_null=True,
    )
    transaction_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    delivery_fee = serializers.FloatField(required=False, default=0.0, min_value=0.0)
    discount_type = serializers.ChoiceField(
        choices=Order.DiscountType.choices,
        default=Order.DiscountType.AMOUNT,
        required=False,
    )
    discount_amount = serializers.FloatField(required=False, default=0.0, min_value=0.0)
    is_paid = serializers.BooleanField(required=False, default=False)
    items = OrderItemCreateSerializer(many=True)


class POSOrderCreateSerializer(serializers.Serializer):
    """
    Serializer to create an order via POS counter.
    Optionally accepts a customer User instance (via user ID) or customer_name and phone_number directly,
    as well as delivery_location, latitude, and longitude for delivery orders.
    """

    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        required=False,
        allow_null=True,
        help_text="Optional customer User ID. Customer name & phone will be extracted from this user.",
    )
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(),
        required=False,
        allow_null=True,
        help_text="Optional Branch ID. Defaults to staff user's assigned branch if omitted.",
    )
    customer_name = serializers.CharField(
        max_length=150,
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional customer name. If omitted and user is provided, extracted from user.",
    )
    phone_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional customer phone number. If omitted and user is provided, extracted from user.",
    )
    delivery_location = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional delivery location for takeaway/delivery orders.",
    )
    latitude = serializers.FloatField(
        required=False,
        allow_null=True,
        help_text="Optional delivery latitude.",
    )
    longitude = serializers.FloatField(
        required=False,
        allow_null=True,
        help_text="Optional delivery longitude.",
    )
    special_note = serializers.CharField(required=False, allow_blank=True, default="")
    promo_code = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=None
    )
    payment_type = serializers.ChoiceField(
        choices=Order.PaymentType.choices,
        default=Order.PaymentType.COD,
        required=False,
    )
    order_type = serializers.ChoiceField(
        choices=Order.OrderType.choices,
        default=Order.OrderType.DINEIN,
        required=False,
        allow_null=True,
    )
    transaction_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    delivery_fee = serializers.FloatField(required=False, default=0.0, min_value=0.0)
    discount_type = serializers.ChoiceField(
        choices=Order.DiscountType.choices,
        default=Order.DiscountType.AMOUNT,
        required=False,
    )
    discount_amount = serializers.FloatField(required=False, default=0.0, min_value=0.0)
    is_paid = serializers.BooleanField(required=False, default=False)
    only_save = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "If true, the order is saved as a draft only and NOT confirmed. "
            "Draft orders are excluded from all calculations and reports."
        ),
    )
    items = OrderItemCreateSerializer(many=True)


class OrderResponseSerializer(serializers.ModelSerializer):
    """
    Dedicated response serializer returned when listing, retrieving, or creating orders.
    """

    items = OrderItemSerializer(many=True, read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    branch = BranchSerializer(read_only=True)
    created_by_name = serializers.SerializerMethodField()
    assigned_to_rider_name = serializers.SerializerMethodField()
    assigned_to_rider_phone = serializers.SerializerMethodField()
    nps_payment_status = serializers.SerializerMethodField()
    status_history = serializers.SerializerMethodField()
    delivery_amount = serializers.FloatField(
        write_only=True,
        required=False,
        help_text="Alias for delivery_fee when updating an order.",
    )

    class Meta:
        model = Order
        fields = [
            "order_number",
            "barcode_number",
            "branch",
            "branch_name",
            "customer_name",
            "phone_number",
            "delivery_location",
            "latitude",
            "longitude",
            "special_note",
            "subtotal",
            "delivery_fee",
            "delivery_amount",
            "total_amount",
            "discount_type",
            "discount_amount",
            "payment_type",
            "nps_payment_status",
            "transaction_id",
            "is_paid",
            "only_save",
            "status",
            "order_type",
            "is_pos_order",
            "created_by",
            "created_by_name",
            "assigned_to_rider",
            "assigned_to_rider_name",
            "assigned_to_rider_phone",
            "items",
            "status_history",
            "created_at",
        ]
        read_only_fields = [
            "order_number",
            "barcode_number",
            "subtotal",
            "total_amount",
            "created_at",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if "delivery_amount" in attrs:
            if "delivery_fee" not in attrs:
                attrs["delivery_fee"] = attrs["delivery_amount"]
            attrs.pop("delivery_amount", None)
        return attrs

    def get_status_history(self, obj):
        histories = sorted(obj.status_history.all(), key=lambda h: (h.created_at, h.id))
        return OrderStatusHistorySerializer(histories, many=True).data

    def get_created_by_name(self, obj):
        if obj.created_by:
            full_name = obj.created_by.get_full_name().strip()
            return full_name if full_name else obj.created_by.username
        return None

    def get_assigned_to_rider_name(self, obj):
        if obj.assigned_to_rider:
            full_name = obj.assigned_to_rider.get_full_name().strip()
            return full_name if full_name else obj.assigned_to_rider.username
        return None

    def get_assigned_to_rider_phone(self, obj):
        if obj.assigned_to_rider:
            return (
                obj.assigned_to_rider.phone_number
                if obj.assigned_to_rider.phone_number
                else None
            )
        return None

    def get_nps_payment_status(self, obj):
        if obj.payment_type == Order.PaymentType.NPS or obj.payment_type == "NPS":
            nps_txns = list(obj.nps_transactions.all())
            if nps_txns:
                return nps_txns[0].status
        return None


# Alias for backward compatibility if referenced elsewhere
OrderCreateResponseSerializer = OrderResponseSerializer


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    created_by_name = serializers.SerializerMethodField()
    assigned_to_rider_name = serializers.SerializerMethodField()
    status_history = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "barcode_number",
            "user",
            "branch",
            "branch_name",
            "customer_name",
            "phone_number",
            "delivery_location",
            "latitude",
            "longitude",
            "special_note",
            "subtotal",
            "discount_type",
            "discount_amount",
            "delivery_fee",
            "total_amount",
            "promo_code",
            "offer",
            "payment_type",
            "transaction_id",
            "is_paid",
            "only_save",
            "is_pos_order",
            "order_type",
            "status",
            "created_by",
            "created_by_name",
            "assigned_to_rider",
            "assigned_to_rider_name",
            "items",
            "status_history",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "order_number",
            "barcode_number",
            "user",
            "branch",
            "subtotal",
            "discount_type",
            "discount_amount",
            "delivery_fee",
            "total_amount",
            "is_pos_order",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_status_history(self, obj):
        histories = sorted(obj.status_history.all(), key=lambda h: (h.created_at, h.id))
        return OrderStatusHistorySerializer(histories, many=True).data

    def get_created_by_name(self, obj):
        if obj.created_by:
            full_name = obj.created_by.get_full_name().strip()
            return full_name if full_name else obj.created_by.username
        return None

    def get_assigned_to_rider_name(self, obj):
        if obj.assigned_to_rider:
            full_name = obj.assigned_to_rider.get_full_name().strip()
            return full_name if full_name else obj.assigned_to_rider.username
        return None


class AssignRiderSerializer(serializers.Serializer):
    """
    Unified serializer for assigning an order to a rider.
    Accepts either `barcode_number` or `order_number` to identify the order.
    Optionally accepts `rider` (User ID) if staff/admin is assigning a specific rider.
    If `rider` is omitted, the order is assigned to the requesting user.
    """

    barcode_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Barcode number of the order.",
    )
    order_number = serializers.CharField(
        max_length=12,
        required=False,
        allow_blank=True,
        help_text="Order number (e.g. EAT_482931).",
    )
    rider = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(role="rider"),
        required=False,
        allow_null=True,
        help_text="Optional rider User ID. If omitted, assigns to requesting user.",
    )

    def validate(self, attrs):
        barcode_number = attrs.get("barcode_number")
        order_number = attrs.get("order_number")

        if not barcode_number and not order_number:
            raise serializers.ValidationError(
                "Either 'barcode_number' or 'order_number' must be provided."
            )
        return attrs


class OrderStatusUpdateSerializer(serializers.Serializer):
    """
    Serializer for updating an order's status by riders and staff.
    Requires a comment if the target status is CANCELLED.
    Optionally accepts order_number or barcode_number in body if not provided in URL path.
    """

    order_number = serializers.CharField(
        max_length=12,
        required=False,
        allow_blank=True,
        help_text="Order number (e.g. EAT_482931). Required if not in URL.",
    )
    barcode_number = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
        help_text="Barcode number of the order.",
    )
    status = serializers.ChoiceField(choices=Order.OrderStatus.choices)
    comment = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional comment. Mandatory when cancelling an order.",
    )

    def validate(self, attrs):
        status_val = attrs.get("status")
        comment_val = attrs.get("comment")

        if status_val == Order.OrderStatus.CANCELLED:
            if not comment_val or not comment_val.strip():
                raise serializers.ValidationError({
                    "comment": "A comment/reason is required when cancelling an order."
                })
        return attrs


class PublicOrderUpdateSerializer(serializers.Serializer):
    """
    Serializer to update order payment and status fields publicly without authentication.
    Identified by order_number.
    Allowed update fields: is_paid, payment_type, status, transaction_id, comment.
    """

    order_number = serializers.CharField(
        max_length=12,
        required=False,
        allow_blank=True,
        help_text="Order number (e.g. ORD_482931). Required if not provided in URL path.",
    )
    is_paid = serializers.BooleanField(required=False)
    payment_type = serializers.ChoiceField(
        choices=Order.PaymentType.choices, required=False
    )
    order_type = serializers.ChoiceField(
        choices=Order.OrderType.choices, required=False
    )
    status = serializers.ChoiceField(choices=Order.OrderStatus.choices, required=False)
    transaction_id = serializers.CharField(
        max_length=100, required=False, allow_blank=True, allow_null=True
    )
    comment = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional comment for status change log.",
    )


# ---------------------------------------------------------------------------
# Activity Log
# ---------------------------------------------------------------------------


class ActivityLogSerializer(serializers.ModelSerializer):
    """
    Serializer for recording and retrieving system activity logs.
    Includes resolved user and order details.
    """

    user_username = serializers.CharField(
        source="user.username", read_only=True, default=None
    )
    user_role = serializers.CharField(source="user.role", read_only=True, default=None)
    order_number = serializers.CharField(
        source="order.order_number", read_only=True, default=None
    )

    class Meta:
        model = ActivityLog
        fields = [
            "id",
            "user",
            "user_username",
            "user_role",
            "action_type",
            "entity_type",
            "entity_name",
            "record_id",
            "record_repr",
            "order",
            "order_number",
            "description",
            "changes",
            "ip_address",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "user_username",
            "user_role",
            "order_number",
        ]

    def validate(self, attrs):
        request = self.context.get("request")
        if (
            request
            and request.user
            and request.user.is_authenticated
            and "user" not in attrs
        ):
            attrs["user"] = request.user
        return attrs


# ---------------------------------------------------------------------------
# Order Config (Singleton)
# ---------------------------------------------------------------------------


class OrderConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderConfig
        fields = ["id", "take_order"]
        read_only_fields = ["id"]


# ---------------------------------------------------------------------------
# Customer Flag (Phone Number Risk Check)
# ---------------------------------------------------------------------------


class CustomerFlagSerializer(serializers.Serializer):
    flag = serializers.ChoiceField(choices=["GREEN", "RED"])
    reason = serializers.CharField()
    total_orders = serializers.IntegerField()
    delivered_orders = serializers.IntegerField()
    cancelled_orders = serializers.IntegerField()
    prepaid_orders_after_last_cancellation = serializers.IntegerField()
