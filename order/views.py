from django.http import HttpResponse
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.filters import SearchFilter
from rest_framework.generics import (
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response

from account.models import User
from common.branch_scope import (
    can_override_branch,
    is_admin_like,
    resolve_request_branch,
    resolve_request_branch_id,
)
from common.permissions import (
    ALLOWED_STAFF_ROLES,
    IsAdminRole,
    IsStaffOrOperationalRole,
)
from common.utils import CustomPagination
from order.filters import ActivityLogFilter, OrderFilter
from order.models import Order
from order.permissions import IsStaffOrReadOnly
from order.selectors import (
    get_activity_logs_queryset,
    get_customer_flag,
    get_customer_orders_queryset,
    get_order_activity_logs_queryset,
    get_order_config,
    get_orders_for_user_queryset,
)
from order.serializers import (
    ActivityLogSerializer,
    AssignRiderSerializer,
    CustomerFlagSerializer,
    OrderConfigSerializer,
    OrderCreateSerializer,
    OrderResponseSerializer,
    OrderStatusUpdateSerializer,
    POSOrderCreateSerializer,
    PublicOrderUpdateSerializer,
)
from order.services.order_config_service import OrderConfigService
from order.services.order_export_service import OrderExportService
from order.services.order_service import OrderService


class OrderListCreateAPIView(ListCreateAPIView):
    serializer_class = OrderResponseSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = OrderFilter
    pagination_class = CustomPagination
    search_fields = ["customer_name", "phone_number", "order_number", "barcode_number"]

    def get_queryset(self):
        status_filter = None
        if (
            hasattr(self, "request")
            and self.request
            and hasattr(self.request, "query_params")
        ):
            status_filter = self.request.query_params.get(
                "order_status"
            ) or self.request.query_params.get("status")
        user = (
            getattr(self.request, "user", None)
            if hasattr(self, "request") and self.request
            else None
        )
        branch_id = resolve_request_branch_id(self.request)
        return get_orders_for_user_queryset(
            user, status_filter=status_filter, branch_id=branch_id
        )

    def create(self, request, *args, **kwargs):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        items_data = serializer.validated_data.pop("items")
        user = request.user

        try:
            order = OrderService.create_order(
                user=user,
                order_data=serializer.validated_data,
                cart_items_data=items_data,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        response_serializer = OrderResponseSerializer(order)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class POSOrderListCreateAPIView(ListCreateAPIView):
    permission_classes = [IsStaffOrOperationalRole]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = OrderFilter
    pagination_class = CustomPagination
    search_fields = ["customer_name", "phone_number", "order_number", "barcode_number"]

    def get_queryset(self):
        queryset = (
            Order.objects
            .filter(is_pos_order=True, only_save=False)
            .select_related(
                "branch",
                "user",
                "created_by",
                "assigned_to_rider",
                "offer",
                "promo_code",
            )
            .prefetch_related(
                "items__product",
                "items__selected_extras",
                "nps_transactions",
                "status_history__changed_by",
            )
            .order_by("-created_at")
        )
        user = self.request.user

        branch_id = resolve_request_branch_id(self.request)
        if user and user.is_authenticated and branch_id:
            queryset = queryset.filter(branch_id=branch_id)

        return queryset

    def get_serializer_class(self):
        if self.request.method == "POST":
            return POSOrderCreateSerializer
        return OrderResponseSerializer

    def create(self, request, *args, **kwargs):
        serializer = POSOrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        validated_data = serializer.validated_data
        items_data = validated_data.pop("items")
        customer_user = validated_data.pop("user", None)
        payload_branch = validated_data.pop("branch", None)
        created_by = request.user

        if can_override_branch(created_by):
            # Prefer explicit payload branch, then header/query scope, then user.branch
            branch = (
                payload_branch
                or resolve_request_branch(request)
                or getattr(created_by, "branch", None)
            )
            if not branch:
                return Response(
                    {"branch": "Select a branch to create this order."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            branch = getattr(created_by, "branch", None)

        try:
            order = OrderService.create_pos_order(
                created_by=created_by,
                customer_user=customer_user,
                branch=branch,
                order_data=validated_data,
                cart_items_data=items_data,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        response_serializer = OrderResponseSerializer(order)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class AssignRiderAPIView(GenericAPIView):
    """
    Unified API view to assign or unassign a rider to an order.
    Accepts either `barcode_number` or `order_number` to find the order.
    If `rider` key is provided (including null), sets rider to that value.
    If `rider` key is omitted completely, defaults to `request.user`.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = AssignRiderSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        barcode_number = serializer.validated_data.get("barcode_number")
        order_number = serializer.validated_data.get("order_number")

        if "rider" in serializer.validated_data:
            rider = serializer.validated_data["rider"]
        else:
            rider = request.user

        try:
            order = OrderService.assign_rider(
                barcode_number=barcode_number,
                order_number=order_number,
                rider=rider,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(OrderResponseSerializer(order).data, status=status.HTTP_200_OK)


class OrderStatusUpdateAPIView(GenericAPIView):
    """
    API View for riders and operational staff to update order status.
    Requires a comment/reason if the target status is CANCELLED.
    Lookup supports either:
    1. URL parameter `order_number` (e.g. PATCH /orders/<order_number>/status/)
    2. Body parameters `order_number` or `barcode_number` (e.g. POST /orders/status/)
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = OrderStatusUpdateSerializer

    def patch(self, request, *args, **kwargs):
        return self.update_status(request, *args, **kwargs)

    def update_status(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order_number = kwargs.get("order_number") or serializer.validated_data.get(
            "order_number"
        )
        barcode_number = serializer.validated_data.get("barcode_number")
        new_status = serializer.validated_data["status"]
        comment = serializer.validated_data.get("comment")

        order = None
        if order_number:
            order = Order.objects.filter(order_number=order_number).first()
            if not order:
                return Response(
                    {"error": f"Order with order_number '{order_number}' not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        elif barcode_number:
            order = Order.objects.filter(barcode_number=barcode_number).first()
            if not order:
                return Response(
                    {"error": f"Order with barcode '{barcode_number}' not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            return Response(
                {
                    "error": "Either order_number (in URL or body) or barcode_number must be provided."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            order = OrderService.update_order_status(
                order=order,
                new_status=new_status,
                comment=comment,
                changed_by=request.user,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(OrderResponseSerializer(order).data, status=status.HTTP_200_OK)


class OrderRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    queryset = Order.objects.select_related(
        "branch", "user", "created_by", "assigned_to_rider", "offer", "promo_code"
    ).prefetch_related(
        "items__product",
        "items__selected_extras",
        "nps_transactions",
        "status_history__changed_by",
    )
    serializer_class = OrderResponseSerializer
    permission_classes = [IsStaffOrOperationalRole]
    lookup_field = "order_number"

    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [permission() for permission in self.permission_classes]

    def perform_update(self, serializer):
        new_status = serializer.validated_data.get("status")
        old_status = serializer.instance.status
        comment = self.request.data.get("comment") or self.request.data.get(
            "status_comment"
        )

        if new_status == Order.OrderStatus.CANCELLED and (
            not comment or not comment.strip()
        ):
            raise serializers.ValidationError({
                "comment": "A comment/reason is required when cancelling an order."
            })

        # Stock management when transitioning to/from CANCELLED
        if (
            new_status
            and old_status == Order.OrderStatus.CANCELLED
            and new_status != Order.OrderStatus.CANCELLED
        ):
            try:
                OrderService.deduct_order_stock(serializer.instance)
            except ValueError as e:
                raise serializers.ValidationError({"status": str(e)})
        elif (
            new_status == Order.OrderStatus.CANCELLED
            and old_status != Order.OrderStatus.CANCELLED
        ):
            OrderService.restore_order_stock(serializer.instance)

        if comment:
            serializer.instance._status_change_comment = comment
        if self.request.user and self.request.user.is_authenticated:
            serializer.instance._status_changed_by = self.request.user

        # ── Handle direct customer-detail fields sent in the PATCH body ──────
        order = serializer.instance
        raw = self.request.data

        updatable_fields = [
            "customer_name",
            "phone_number",
            "delivery_location",
            "special_note",
            "payment_type",
            "is_paid",
            "discount_type",
            "only_save",
        ]
        for field in updatable_fields:
            if field in raw:
                value = raw[field]
                if field in ("is_paid", "only_save"):
                    # Accept boolean strings from JSON body
                    if isinstance(value, str):
                        value = value.lower() in ("true", "1", "yes")
                    else:
                        value = bool(value)
                elif field == "discount_type":
                    if value not in Order.DiscountType.values:
                        continue
                setattr(order, field, value)

        # ── Handle delivery_fee / delivery_amount update ─────────────────────
        delivery_fee_val = None
        if "delivery_fee" in raw:
            delivery_fee_val = raw.get("delivery_fee")
        elif "delivery_amount" in raw:
            delivery_fee_val = raw.get("delivery_amount")
        elif "delivery_fee" in serializer.validated_data:
            delivery_fee_val = serializer.validated_data.get("delivery_fee")

        delivery_fee_updated = False
        if delivery_fee_val is not None:
            try:
                order.delivery_fee = max(0.0, round(float(delivery_fee_val), 2))
                delivery_fee_updated = True
            except (TypeError, ValueError):
                pass

        # ── Handle discount_amount update ────────────────────────────────────
        discount_amount_val = raw.get("discount_amount")
        if discount_amount_val is not None:
            try:
                order.discount_amount = max(0.0, round(float(discount_amount_val), 2))
                delivery_fee_updated = True
            except (TypeError, ValueError):
                pass

        # ── Handle items update ───────────────────────────────────────────────
        items_data = raw.get("items")
        if items_data is not None:
            try:
                OrderService.update_order_items(order, items_data, save_order=False)
            except ValueError as exc:
                raise serializers.ValidationError({"items": str(exc)})
        elif delivery_fee_updated:
            # If items did not change but delivery fee or discount changed, recalculate total
            OrderService.recalculate_order_totals(order, save_order=False)

        # Single atomic save for all validated serializer fields and direct model fields
        serializer.save(
            subtotal=order.subtotal,
            total_amount=order.total_amount,
            delivery_fee=order.delivery_fee,
            discount_amount=order.discount_amount,
            discount_type=order.discount_type,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        if getattr(instance, "_prefetched_objects_cache", None):
            instance._prefetched_objects_cache = {}

        # Re-fetch order with optimized relations so the response is fully fresh and optimal
        refreshed_order = (
            self.get_queryset().filter(pk=serializer.instance.pk).first()
        ) or serializer.instance

        return Response(self.get_serializer(refreshed_order).data)


class RecentOrdersAPIView(GenericAPIView):
    """
    API View to retrieve the most recent orders scoped to user.branch.
    Accepts optional query parameter `limit` (default: 5).
    """

    permission_classes = [IsAuthenticated]
    serializer_class = OrderResponseSerializer

    def get_queryset(self):
        status_filter = None
        if (
            hasattr(self, "request")
            and self.request
            and hasattr(self.request, "query_params")
        ):
            status_filter = self.request.query_params.get(
                "order_status"
            ) or self.request.query_params.get("status")
        user = (
            getattr(self.request, "user", None)
            if hasattr(self, "request") and self.request
            else None
        )
        branch_id = resolve_request_branch_id(self.request)
        return get_orders_for_user_queryset(
            user, status_filter=status_filter, branch_id=branch_id
        )

    def get(self, request, *args, **kwargs):
        queryset = self.get_queryset()

        try:
            limit = int(request.query_params.get("limit", 5))
        except (ValueError, TypeError):
            limit = 5

        recent_orders = queryset[:limit]
        serializer = self.get_serializer(recent_orders, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class PublicOrderUpdateAPIView(GenericAPIView):
    """
    Public API view to update an order's payment and status fields without requiring authentication (without token).
    Identified by `order_number` passed in URL path or request payload.
    Supports updating:
    - is_paid (boolean)
    - payment_type (COD / NPS)
    - status (PENDING / CONFIRMED / PREPARING / OUT_FOR_DELIVERY / DELIVERED / CANCELLED)
    - transaction_id (string)
    - comment (optional string for status change history)
    """

    permission_classes = [AllowAny]
    serializer_class = PublicOrderUpdateSerializer

    def patch(self, request, order_number=None, *args, **kwargs):
        return self._update_order(request, order_number)

    def _update_order(self, request, order_number=None):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        target_order_number = order_number or serializer.validated_data.get(
            "order_number"
        )

        if not target_order_number:
            return Response(
                {"error": "order_number is required in URL path or request body."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order = Order.objects.filter(
            order_number=str(target_order_number).strip()
        ).first()
        if not order:
            return Response(
                {"error": f"Order '{target_order_number}' not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        validated_data = serializer.validated_data

        if "is_paid" in validated_data:
            order.is_paid = validated_data["is_paid"]

        if "payment_type" in validated_data:
            order.payment_type = validated_data["payment_type"]

        if "order_type" in validated_data:
            order.order_type = validated_data["order_type"]

        if "transaction_id" in validated_data:
            order.transaction_id = validated_data["transaction_id"]

        comment = validated_data.get("comment")
        if comment:
            order._status_change_comment = comment

        if "status" in validated_data:
            target_status = validated_data["status"]
            old_status = order.status
            if (
                target_status == Order.OrderStatus.CANCELLED
                and old_status != Order.OrderStatus.CANCELLED
            ):
                OrderService.restore_order_stock(order)
            elif (
                old_status == Order.OrderStatus.CANCELLED
                and target_status != Order.OrderStatus.CANCELLED
            ):
                try:
                    OrderService.deduct_order_stock(order)
                except ValueError as e:
                    return Response(
                        {"error": str(e)}, status=status.HTTP_400_BAD_REQUEST
                    )
            order.status = target_status

        order.save()

        return Response(OrderResponseSerializer(order).data, status=status.HTTP_200_OK)


class CustomerOrderHistoryAPIView(ListAPIView):
    """
    API View to retrieve order history for a specific customer by customer ID.
    - Accessible by staff, admin, and operational roles.
    - Customers can view their own order history.
    - Supports pagination (CustomPagination), search, and filtering via OrderFilter.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = OrderResponseSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = OrderFilter
    search_fields = [
        "order_number",
        "barcode_number",
        "customer_name",
        "phone_number",
        "delivery_location",
    ]

    def get_queryset(self):
        customer_id = self.kwargs.get("customer_id")
        user = self.request.user

        if not customer_id:
            raise NotFound("Customer ID is required.")

        if not User.objects.filter(id=customer_id).exists():
            raise NotFound(f"Customer with ID {customer_id} does not exist.")

        is_staff = (
            user.is_superuser
            or user.is_staff
            or getattr(user, "role", None) in ALLOWED_STAFF_ROLES
        )
        if not is_staff and user.id != int(customer_id):
            raise PermissionDenied(
                "You do not have permission to view another customer's order history."
            )

        queryset = get_customer_orders_queryset(customer_id=customer_id)

        # If rider, restrict to orders assigned to this rider
        if getattr(user, "role", None) == "rider":
            queryset = queryset.filter(assigned_to_rider=user)

        return queryset


class ActivityLogListCreateAPIView(ListCreateAPIView):
    """
    List and create activity log records.
    Supports filtering by entity_type, action_type, entity_name, user, order, date range, and search.
    """

    # permission_classes = [IsAuthenticated, IsStaffOrOperationalRole]
    serializer_class = ActivityLogSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = ActivityLogFilter
    pagination_class = CustomPagination
    search_fields = [
        "description",
        "record_repr",
        "record_id",
        "entity_name",
        "order__order_number",
        "user__username",
    ]

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_activity_logs_queryset(branch_id=branch_id)


class ActivityLogRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    Retrieve, update, partial update, or delete a specific activity log entry.
    """

    permission_classes = [IsAuthenticated, IsStaffOrOperationalRole]
    serializer_class = ActivityLogSerializer

    def get_queryset(self):
        branch_id = resolve_request_branch_id(self.request)
        return get_activity_logs_queryset(branch_id=branch_id)


class OrderActivityLogListAPIView(ListAPIView):
    """
    List all activity logs associated with a specific order number.
    """

    permission_classes = [IsAuthenticated, IsStaffOrOperationalRole]
    serializer_class = ActivityLogSerializer
    pagination_class = CustomPagination

    def get_queryset(self):
        order_number = self.kwargs.get("order_number")
        if not order_number:
            raise NotFound("Order number is required.")
        branch_id = resolve_request_branch_id(self.request)
        return get_order_activity_logs_queryset(order_number, branch_id=branch_id)


class OrderConfigAPIView(RetrieveUpdateAPIView):
    """
    Single API to manage the singleton order configuration:
    - GET: Retrieve current configuration.
    - POST: Toggle status (or update if value passed in body).
    - PUT/PATCH: Update status explicitly.
    """

    serializer_class = OrderConfigSerializer
    permission_classes = [IsStaffOrReadOnly]

    def get_object(self):
        return get_order_config()

    def post(self, request, *args, **kwargs):
        if "take_order" in request.data:
            return self.partial_update(request, *args, **kwargs)
        config = OrderConfigService.toggle_take_order()
        serializer = self.get_serializer(config)
        return Response(serializer.data, status=status.HTTP_200_OK)


class OrderPhoneExportAPIView(GenericAPIView):
    """
    API view to export phone numbers from Orders into an Excel spreadsheet (.xlsx).
    - Access restricted strictly to users with role 'admin' (or superusers).
    - Single column with header 'phone'.
    - Only includes valid 10-digit phone numbers (stripping +977 or 977 country code prefixes).
    - Filterable by start_date and end_date (e.g., ?start_date=2026-10-01&end_date=2026-10-31).
    - Optional query parameter `distinct` (boolean, default: true) to deduplicate phone numbers.
    """

    permission_classes = [IsAdminRole]
    filter_backends = [DjangoFilterBackend]
    filterset_class = OrderFilter

    def get_queryset(self):
        user = self.request.user
        if not (user and user.is_authenticated):
            return Order.objects.none()

        if is_admin_like(user):
            return (
                Order.objects
                .filter(only_save=False)
                .exclude(phone_number__isnull=True)
                .exclude(phone_number="")
            )

        return Order.objects.none()

    def get(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())

        distinct_param = request.query_params.get("distinct", "true").lower()
        distinct = distinct_param not in ("false", "0", "no")

        phone_numbers = OrderExportService.get_order_phone_numbers(
            queryset=queryset, distinct=distinct
        )

        excel_file = OrderExportService.generate_phone_numbers_excel(phone_numbers)

        timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        filename = f"order_phones_{timestamp}.xlsx"

        response = HttpResponse(
            excel_file.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Content-Length"] = len(excel_file.getvalue())
        return response


class CustomerFlagAPIView(GenericAPIView):
    """
    GET /orders/customer-flag/?phone=98XXXXXXXX

    Checks a customer's order history by phone number and returns
    a trust flag: GREEN (safe to take order) or RED (potential risk).

    Flag logic:
      GREEN — No order history (new customer).
      GREEN — Has orders, zero cancellations.
      RED   — Has 1 or more cancellations.
      GREEN — Was RED but placed 3+ prepaid orders after last cancellation.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CustomerFlagSerializer

    def get(self, request, *args, **kwargs):
        phone = request.query_params.get("phone", "").strip()
        if not phone:
            return Response(
                {"detail": "Query parameter 'phone' is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = get_customer_flag(phone)
        serializer = self.get_serializer(result)
        return Response(serializer.data, status=status.HTTP_200_OK)
