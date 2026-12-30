from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.generics import (
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from common.branch_scope import can_override_branch, resolve_request_branch_id
from common.permissions import IsAdminRole, IsStaffOrOperationalRole
from common.utils import CustomPagination
from product.filters import (
    CategoryFilter,
    KitchenInventoryItemFilter,
    KitchenInventoryLogFilter,
    ProductFilter,
    SubcategoryFilter,
)
from product.models import (
    Category,
    KitchenInventoryItem,
    KitchenInventoryLog,
    Product,
    ProductExtra,
    ProductImage,
    Subcategory,
)
from product.selectors import get_related_products_by_slug
from product.serializers import (
    CategorySerializer,
    KitchenInventoryItemSerializer,
    KitchenInventoryLogSerializer,
    ProductCreateSerializer,
    ProductDetailSerializer,
    ProductExtraCreateSerializer,
    ProductImageCreateSerializer,
    ProductListSerializer,
    SubcategorySerializer,
)
from product.price_utils import annotate_branch_price, resolve_price_branch_id
from product.stock_utils import annotate_branch_stock, resolve_stock_branch_id
from product.take_order_utils import (
    annotate_branch_take_order,
    resolve_take_order_branch_id,
)


def _annotate_product_branch_fields(qs, request):
    stock_branch_id = resolve_stock_branch_id(request)
    price_branch_id = resolve_price_branch_id(request)
    take_order_branch_id = resolve_take_order_branch_id(request)
    qs = annotate_branch_stock(qs, stock_branch_id)
    qs = annotate_branch_price(qs, price_branch_id)
    return annotate_branch_take_order(qs, take_order_branch_id)


def _product_serializer_branch_context(request):
    return {
        "stock_branch_id": resolve_stock_branch_id(request),
        "price_branch_id": resolve_price_branch_id(request),
        "take_order_branch_id": resolve_take_order_branch_id(request),
    }


def _kitchen_items_for_request(request):
    """Kitchen inventory items scoped to the effective request branch."""
    qs = KitchenInventoryItem.objects.select_related("branch").all()
    branch_id = resolve_request_branch_id(request)
    if branch_id:
        return qs.filter(branch_id=branch_id)
    if can_override_branch(getattr(request, "user", None)):
        return qs
    return qs.none()


def _kitchen_logs_for_request(request):
    """Kitchen inventory logs scoped to the effective request branch."""
    qs = KitchenInventoryLog.objects.select_related("item", "item__branch", "updated_by")
    branch_id = resolve_request_branch_id(request)
    if branch_id:
        return qs.filter(item__branch_id=branch_id)
    if can_override_branch(getattr(request, "user", None)):
        return qs
    return qs.none()

# ---------------------------------------------------------------------------
# Category
# ---------------------------------------------------------------------------


class CategoryListCreateAPIView(ListCreateAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = CategoryFilter
    search_fields = ["name"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]


class CategoryRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    lookup_field = "slug"

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]


# ---------------------------------------------------------------------------
# Subcategory
# ---------------------------------------------------------------------------


class SubcategoryListCreateAPIView(ListCreateAPIView):
    queryset = Subcategory.objects.select_related("category").all()
    serializer_class = SubcategorySerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = SubcategoryFilter
    search_fields = ["name"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]


class SubcategoryRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    queryset = Subcategory.objects.select_related("category").all()
    serializer_class = SubcategorySerializer
    lookup_field = "slug"

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]


# ---------------------------------------------------------------------------
# Product
# ---------------------------------------------------------------------------


class ProductListCreateAPIView(ListCreateAPIView):
    serializer_class = ProductListSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = ProductFilter
    pagination_class = CustomPagination
    search_fields = ["name"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = (
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related("extras")
            .order_by("-created_at")
        )
        return _annotate_product_branch_fields(qs, self.request)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context.update(_product_serializer_branch_context(self.request))
        return context

    def create(self, request, *args, **kwargs):
        serializer = ProductCreateSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        product = serializer.save()
        product = _annotate_product_branch_fields(
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related(
                "extras", "images", "branch_prices__branch", "branch_take_orders__branch"
            )
            .filter(pk=product.pk),
            request,
        ).first()
        response_serializer = ProductDetailSerializer(
            product, context=self.get_serializer_context()
        )
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class ProductRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    serializer_class = ProductDetailSerializer
    lookup_field = "slug"

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = (
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related(
                "extras", "images", "branch_prices__branch", "branch_take_orders__branch"
            )
        )
        return _annotate_product_branch_fields(qs, self.request)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context.update(_product_serializer_branch_context(self.request))
        return context

    def get_serializer_class(self):
        if self.request.method in ["PUT", "PATCH"]:
            return ProductCreateSerializer
        return ProductDetailSerializer

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = ProductCreateSerializer(
            instance,
            data=request.data,
            partial=partial,
            context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)
        product = serializer.save()
        product = _annotate_product_branch_fields(
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related(
                "extras", "images", "branch_prices__branch", "branch_take_orders__branch"
            )
            .filter(pk=product.pk),
            request,
        ).first()
        response_serializer = ProductDetailSerializer(
            product, context=self.get_serializer_context()
        )
        return Response(response_serializer.data, status=status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# ProductExtra  (nested under a product)
# ---------------------------------------------------------------------------


class ProductExtraListCreateAPIView(ListCreateAPIView):
    """
    GET  /products/<product_slug>/extras/   — list all extras for a product
    POST /products/<product_slug>/extras/   — add a new extra to a product
    """

    serializer_class = ProductExtraCreateSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        return ProductExtra.objects.filter(product__slug=self.kwargs["product_slug"])

    def perform_create(self, serializer):
        product = Product.objects.get(slug=self.kwargs["product_slug"])
        serializer.save(product=product)


class ProductExtraRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    GET    /products/<product_slug>/extras/<pk>/
    PUT    /products/<product_slug>/extras/<pk>/
    PATCH  /products/<product_slug>/extras/<pk>/
    DELETE /products/<product_slug>/extras/<pk>/
    """

    serializer_class = ProductExtraCreateSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        return ProductExtra.objects.filter(product__slug=self.kwargs["product_slug"])


# ---------------------------------------------------------------------------
# ProductImage  (nested under a product)
# ---------------------------------------------------------------------------


class ProductImageListCreateAPIView(ListCreateAPIView):
    """
    GET  /products/<product_slug>/images/   — list all images for a product
    POST /products/<product_slug>/images/   — add a new image to a product
    """

    serializer_class = ProductImageCreateSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        return ProductImage.objects.filter(product__slug=self.kwargs["product_slug"])

    def perform_create(self, serializer):
        product = Product.objects.get(slug=self.kwargs["product_slug"])
        serializer.save(product=product)


class ProductImageRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    GET    /products/<product_slug>/images/<pk>/
    PUT    /products/<product_slug>/images/<pk>/
    PATCH  /products/<product_slug>/images/<pk>/
    DELETE /products/<product_slug>/images/<pk>/
    """

    serializer_class = ProductImageCreateSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        return ProductImage.objects.filter(product__slug=self.kwargs["product_slug"])


# ---------------------------------------------------------------------------
# Related Product
# ---------------------------------------------------------------------------


class RelatedProductListAPIView(ListAPIView):
    """
    GET /products/<product_slug>/related/ — list related products in the same category
    """

    serializer_class = ProductListSerializer
    permission_classes = [AllowAny]
    pagination_class = CustomPagination

    def get_queryset(self):
        product_slug = self.kwargs.get("product_slug") or self.kwargs.get("slug")
        return _annotate_product_branch_fields(
            get_related_products_by_slug(product_slug), self.request
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context.update(_product_serializer_branch_context(self.request))
        return context


# ---------------------------------------------------------------------------
# Kitchen Inventory
# ---------------------------------------------------------------------------


class KitchenInventoryItemListCreateAPIView(ListCreateAPIView):
    """
    GET  /kitchen/inventory/items/        — Admin & kitchen staff: list all items
    POST /kitchen/inventory/items/        — Admin only: create a new inventory item

    Supports filtering by: search, unit, below_benchmark
    Supports ordering by: name, total_quantity, benchmark_quantity, created_at
    """

    serializer_class = KitchenInventoryItemSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = KitchenInventoryItemFilter
    search_fields = ["name"]
    ordering_fields = ["name", "total_quantity", "benchmark_quantity", "created_at"]
    ordering = ["name"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsStaffOrOperationalRole()]
        return [IsAdminRole()]

    def get_queryset(self):
        return _kitchen_items_for_request(self.request)


class KitchenInventoryItemRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    GET    /kitchen/inventory/items/<pk>/  — retrieve item detail
    PUT    /kitchen/inventory/items/<pk>/  — admin: full update
    PATCH  /kitchen/inventory/items/<pk>/  — admin: partial update
    DELETE /kitchen/inventory/items/<pk>/  — admin: delete item
    """

    serializer_class = KitchenInventoryItemSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsStaffOrOperationalRole()]
        return [IsAdminRole()]

    def get_queryset(self):
        return _kitchen_items_for_request(self.request)


class KitchenInventoryLogListCreateAPIView(ListCreateAPIView):
    """
    GET  /kitchen/inventory/logs/     — List daily logs for the user's branch
    POST /kitchen/inventory/logs/     — Kitchen staff: submit today's consumption log

    Supports filtering by: item, start_date, end_date, updated_by, search
    Supports ordering by: date, consumed_quantity, received_quantity, created_at
    """

    serializer_class = KitchenInventoryLogSerializer
    permission_classes = [IsStaffOrOperationalRole]
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = KitchenInventoryLogFilter
    search_fields = ["item__name", "notes"]
    ordering_fields = ["date", "consumed_quantity", "received_quantity", "created_at"]
    ordering = ["-date"]

    def get_queryset(self):
        return _kitchen_logs_for_request(self.request)


class KitchenInventoryLogRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    GET    /kitchen/inventory/logs/<pk>/  — retrieve log detail
    PUT    /kitchen/inventory/logs/<pk>/  — kitchen staff: full update (corrects total_quantity)
    PATCH  /kitchen/inventory/logs/<pk>/  — kitchen staff: partial update
    DELETE /kitchen/inventory/logs/<pk>/  — admin only: delete a log entry
                                           On delete, the log's net impact
                                           (received − consumed) is reversed on
                                           the item's current stock atomically.
    """

    serializer_class = KitchenInventoryLogSerializer

    def get_permissions(self):
        if self.request.method == "DELETE":
            return [IsAdminRole()]
        return [IsStaffOrOperationalRole()]

    def get_queryset(self):
        return _kitchen_logs_for_request(self.request)

    def perform_destroy(self, instance):
        from django.db import transaction
        from django.db.models import F

        with transaction.atomic():
            # Reverse the log's net stock impact before deleting
            # net_change = received - consumed; reversing = subtract net_change
            KitchenInventoryItem.objects.filter(pk=instance.item_id).update(
                total_quantity=F("total_quantity") - instance.net_change
            )
            instance.delete()
