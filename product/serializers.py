import json

from rest_framework import serializers

from common.branch_scope import (
    can_override_branch,
    resolve_request_branch,
    resolve_request_branch_id,
)
from offer.selectors import calculate_product_offer_price, get_active_offers
from product.models import (
    Category,
    KitchenInventoryItem,
    KitchenInventoryLog,
    Product,
    ProductBranchPrice,
    ProductBranchTakeOrder,
    ProductExtra,
    ProductImage,
    Subcategory,
)
from product.price_utils import (
    get_product_price_for_branch,
    resolve_price_branch_id,
    sync_product_branch_prices,
)
from product.stock_utils import (
    get_product_stock_for_branch,
    resolve_stock_branch_id,
    set_product_branch_stock,
)
from product.take_order_utils import (
    get_product_take_order_for_branch,
    resolve_take_order_branch_id,
    set_product_branch_take_order,
    sync_product_branch_take_orders,
)

# ---------------------------------------------------------------------------
# Category
# ---------------------------------------------------------------------------


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "slug", "image", "created_at", "updated_at"]
        read_only_fields = ["id", "slug", "created_at", "updated_at"]


# ---------------------------------------------------------------------------
# Subcategory
# ---------------------------------------------------------------------------


class SubcategorySerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Subcategory
        fields = [
            "id",
            "name",
            "slug",
            "image",
            "category",
            "category_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "created_at", "updated_at"]


# ---------------------------------------------------------------------------
# ProductExtra
# ---------------------------------------------------------------------------


class ProductExtraSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductExtra
        fields = ["id", "name", "additional_price", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class ProductExtraCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductExtra
        fields = [
            "id",
            "product",
            "name",
            "additional_price",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "product", "created_at", "updated_at"]


class ProductExtraInlineSerializer(serializers.Serializer):
    """Used to validate individual extra entries during product creation."""

    name = serializers.CharField(max_length=100)
    additional_price = serializers.FloatField(default=0.0)


# ---------------------------------------------------------------------------
# ProductImage
# ---------------------------------------------------------------------------


class ProductImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductImage
        fields = ["id", "image", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class ProductImageCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductImage
        fields = ["id", "product", "image", "created_at", "updated_at"]
        read_only_fields = ["id", "product", "created_at", "updated_at"]


# ---------------------------------------------------------------------------
# Product — list
# ---------------------------------------------------------------------------


class ProductListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""

    category_name = serializers.CharField(source="category.name", read_only=True)
    image = serializers.FileField(source="thumbnail_image", read_only=True)
    price = serializers.SerializerMethodField()
    base_price = serializers.FloatField(source="price", read_only=True)
    offer_price = serializers.SerializerMethodField()
    stock = serializers.SerializerMethodField()
    take_order = serializers.SerializerMethodField()
    extras = ProductExtraSerializer(many=True, read_only=True)

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "slug",
            "category_name",
            "price",
            "base_price",
            "offer_price",
            "prepare_time",
            "stock",
            "is_best_seller",
            "type",
            "image",
            "extras",
            "take_order",
        ]

    def _price_branch_id(self):
        branch_id = self.context.get("price_branch_id")
        if branch_id is None:
            branch_id = resolve_price_branch_id(self.context.get("request"))
        return branch_id

    def _take_order_branch_id(self):
        branch_id = self.context.get("take_order_branch_id")
        if branch_id is None:
            branch_id = resolve_take_order_branch_id(self.context.get("request"))
        return branch_id

    def get_price(self, obj):
        return get_product_price_for_branch(obj, self._price_branch_id())

    def get_take_order(self, obj):
        return get_product_take_order_for_branch(obj, self._take_order_branch_id())

    def get_stock(self, obj):
        if hasattr(obj, "branch_stock"):
            return int(obj.branch_stock or 0)
        branch_id = self.context.get("stock_branch_id")
        if branch_id is None:
            branch_id = resolve_stock_branch_id(self.context.get("request"))
        return get_product_stock_for_branch(obj.pk, branch_id)

    def get_offer_price(self, obj):
        active_offers = self.context.get("active_offers")
        if active_offers is None:
            if not hasattr(self, "_cached_active_offers"):
                self._cached_active_offers = get_active_offers()
            active_offers = self._cached_active_offers
        return calculate_product_offer_price(
            obj, active_offers, base_price=self.get_price(obj)
        )


# ---------------------------------------------------------------------------
# Product — detail (read)
# ---------------------------------------------------------------------------


class ProductBranchPriceSerializer(serializers.ModelSerializer):
    branch_id = serializers.IntegerField(source="branch.id", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = ProductBranchPrice
        fields = ["id", "branch_id", "branch_name", "price"]


class ProductBranchTakeOrderSerializer(serializers.ModelSerializer):
    branch_id = serializers.IntegerField(source="branch.id", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = ProductBranchTakeOrder
        fields = ["id", "branch_id", "branch_name", "take_order"]


class ProductDetailSerializer(serializers.ModelSerializer):
    """Full serializer with nested extras and images."""

    category_name = serializers.CharField(source="category.name", read_only=True)
    sub_category_name = serializers.CharField(
        source="sub_category.name", read_only=True
    )
    extras = ProductExtraSerializer(many=True, read_only=True)
    images = ProductImageSerializer(many=True, read_only=True)
    price = serializers.SerializerMethodField()
    base_price = serializers.FloatField(source="price", read_only=True)
    branch_prices = ProductBranchPriceSerializer(many=True, read_only=True)
    branch_take_orders = ProductBranchTakeOrderSerializer(many=True, read_only=True)
    offer_price = serializers.SerializerMethodField()
    stock = serializers.SerializerMethodField()
    take_order = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "price",
            "base_price",
            "branch_prices",
            "cost_price",
            "offer_price",
            "type",
            "thumbnail_image",
            "category",
            "category_name",
            "sub_category",
            "sub_category_name",
            "is_best_seller",
            "prepare_time",
            "extras",
            "images",
            "stock",
            "take_order",
            "branch_take_orders",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "created_at", "updated_at"]

    def _price_branch_id(self):
        branch_id = self.context.get("price_branch_id")
        if branch_id is None:
            branch_id = resolve_price_branch_id(self.context.get("request"))
        return branch_id

    def _take_order_branch_id(self):
        branch_id = self.context.get("take_order_branch_id")
        if branch_id is None:
            branch_id = resolve_take_order_branch_id(self.context.get("request"))
        return branch_id

    def get_price(self, obj):
        return get_product_price_for_branch(obj, self._price_branch_id())

    def get_take_order(self, obj):
        return get_product_take_order_for_branch(obj, self._take_order_branch_id())

    def get_stock(self, obj):
        if hasattr(obj, "branch_stock"):
            return int(obj.branch_stock or 0)
        branch_id = self.context.get("stock_branch_id")
        if branch_id is None:
            branch_id = resolve_stock_branch_id(self.context.get("request"))
        return get_product_stock_for_branch(obj.pk, branch_id)

    def get_offer_price(self, obj):
        active_offers = self.context.get("active_offers")
        if active_offers is None:
            if not hasattr(self, "_cached_active_offers"):
                self._cached_active_offers = get_active_offers()
            active_offers = self._cached_active_offers
        return calculate_product_offer_price(
            obj, active_offers, base_price=self.get_price(obj)
        )


# ---------------------------------------------------------------------------
# Product — create/update (write)
# ---------------------------------------------------------------------------


class ProductCreateSerializer(serializers.ModelSerializer):
    """
    Accepts a product, its extras, and additional images in a single request.

    multipart/form-data fields:
      name, description, price, type, thumbnail_image, category, sub_category, is_best_seller, prepare_time, stock — standard fields
      extras      — JSON string, e.g. '[{"name":"Extra Cheese","additional_price":50}]'
      images      — one or more image files (send multiple 'images' fields)
      branch_prices — JSON string, e.g. '[{"branch_id":1,"price":450}]' (null price clears override)
    """

    extras = serializers.CharField(
        required=False,
        default="[]",
        write_only=True,
        help_text='JSON array, e.g. [{"name":"Extra Cheese","additional_price":50}]',
    )
    images = serializers.ListField(
        child=serializers.ImageField(),
        required=False,
        default=list,
        write_only=True,
    )

    stock = serializers.IntegerField(required=False, min_value=0, write_only=True)
    branch_prices = serializers.CharField(
        required=False,
        allow_blank=True,
        write_only=True,
        help_text='JSON array, e.g. [{"branch_id":1,"price":450}]',
    )
    branch_take_orders = serializers.CharField(
        required=False,
        allow_blank=True,
        write_only=True,
        help_text='JSON array, e.g. [{"branch_id":1,"take_order":false}]',
    )

    class Meta:
        model = Product
        fields = [
            "name",
            "description",
            "price",
            "cost_price",
            "type",
            "thumbnail_image",
            "category",
            "sub_category",
            "is_best_seller",
            "prepare_time",
            "extras",
            "images",
            "take_order",
            "stock",
            "branch_prices",
            "branch_take_orders",
        ]

    def _resolve_write_branch_id(self):
        request = self.context.get("request")
        return resolve_request_branch_id(request)

    def _allowed_branch_ids_for_prices(self):
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None
        if can_override_branch(user):
            return None  # any branch
        branch_id = resolve_request_branch_id(request)
        return {branch_id} if branch_id else set()

    def validate_extras(self, value):
        """Parse JSON string and validate each extra entry."""
        if isinstance(value, list):
            # already parsed (e.g. in tests)
            data = value
        else:
            try:
                data = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                raise serializers.ValidationError(
                    'Invalid JSON. Expected format: [{"name": "...", "additional_price": 0}]'
                )

        if not isinstance(data, list):
            raise serializers.ValidationError("extras must be a JSON array.")

        validated = []
        for i, item in enumerate(data):
            s = ProductExtraInlineSerializer(data=item)
            if not s.is_valid():
                raise serializers.ValidationError({f"extras[{i}]": s.errors})
            validated.append(s.validated_data)

        return validated

    def validate_branch_prices(self, value):
        if value in (None, ""):
            return None
        if isinstance(value, list):
            data = value
        else:
            try:
                data = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                raise serializers.ValidationError(
                    'Invalid JSON. Expected format: [{"branch_id": 1, "price": 450}]'
                )
        if not isinstance(data, list):
            raise serializers.ValidationError("branch_prices must be a JSON array.")
        return data

    def validate_branch_take_orders(self, value):
        if value in (None, ""):
            return None
        if isinstance(value, list):
            data = value
        else:
            try:
                data = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                raise serializers.ValidationError(
                    'Invalid JSON. Expected format: [{"branch_id": 1, "take_order": false}]'
                )
        if not isinstance(data, list):
            raise serializers.ValidationError(
                "branch_take_orders must be a JSON array."
            )
        return data

    def create(self, validated_data):
        extras_data = validated_data.pop("extras", [])
        images_data = validated_data.pop("images", [])
        stock = validated_data.pop("stock", None)
        branch_prices = validated_data.pop("branch_prices", None)
        branch_take_orders = validated_data.pop("branch_take_orders", None)

        branch_id = self._resolve_write_branch_id()
        # Scope take_order to the active branch so disabling it does not affect other branches.
        branch_take_order_val = (
            validated_data.pop("take_order")
            if branch_id and "take_order" in validated_data
            else None
        )

        product = Product.objects.create(**validated_data)

        if extras_data:
            ProductExtra.objects.bulk_create([
                ProductExtra(
                    product=product,
                    name=extra["name"],
                    additional_price=extra.get("additional_price", 0.0),
                )
                for extra in extras_data
            ])

        if images_data:
            ProductImage.objects.bulk_create([
                ProductImage(product=product, image=image) for image in images_data
            ])

        if stock is not None and branch_id:
            set_product_branch_stock(product.pk, branch_id, stock)

        if branch_take_order_val is not None and branch_id:
            set_product_branch_take_order(product.pk, branch_id, branch_take_order_val)

        if branch_prices is not None:
            sync_product_branch_prices(
                product.pk,
                branch_prices,
                allowed_branch_ids=self._allowed_branch_ids_for_prices(),
            )

        if branch_take_orders is not None:
            sync_product_branch_take_orders(
                product.pk,
                branch_take_orders,
                allowed_branch_ids=self._allowed_branch_ids_for_prices(),
            )

        # Re-fetch with all relations for the response
        return (
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related(
                "extras",
                "images",
                "branch_prices__branch",
                "branch_take_orders__branch",
            )
            .get(pk=product.pk)
        )

    def update(self, instance, validated_data):
        extras_data = validated_data.pop("extras", None)
        images_data = validated_data.pop("images", None)
        stock = validated_data.pop("stock", None)
        branch_prices = validated_data.pop("branch_prices", None)
        branch_take_orders = validated_data.pop("branch_take_orders", None)

        branch_id = self._resolve_write_branch_id()
        # Scope take_order to the active branch so toggling it only affects that branch.
        branch_take_order_val = (
            validated_data.pop("take_order")
            if branch_id and "take_order" in validated_data
            else None
        )

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if extras_data is not None:
            instance.extras.all().delete()
            ProductExtra.objects.bulk_create([
                ProductExtra(
                    product=instance,
                    name=extra["name"],
                    additional_price=extra.get("additional_price", 0.0),
                )
                for extra in extras_data
            ])

        if images_data is not None:
            ProductImage.objects.bulk_create([
                ProductImage(product=instance, image=image) for image in images_data
            ])

        if stock is not None and branch_id:
            set_product_branch_stock(instance.pk, branch_id, stock)

        if branch_take_order_val is not None and branch_id:
            set_product_branch_take_order(instance.pk, branch_id, branch_take_order_val)

        if branch_prices is not None:
            sync_product_branch_prices(
                instance.pk,
                branch_prices,
                allowed_branch_ids=self._allowed_branch_ids_for_prices(),
            )

        if branch_take_orders is not None:
            sync_product_branch_take_orders(
                instance.pk,
                branch_take_orders,
                allowed_branch_ids=self._allowed_branch_ids_for_prices(),
            )

        return (
            Product.objects
            .select_related("category", "sub_category")
            .prefetch_related(
                "extras",
                "images",
                "branch_prices__branch",
                "branch_take_orders__branch",
            )
            .get(pk=instance.pk)
        )


# ---------------------------------------------------------------------------
# Kitchen Inventory
# ---------------------------------------------------------------------------


class KitchenInventoryItemSerializer(serializers.ModelSerializer):
    """
    Read / list serializer for KitchenInventoryItem.
    Includes a computed flag that tells the client whether stock is below benchmark.
    Branch is taken from the authenticated user on create.
    total_quantity is writable so admins can set/adjust stock on create and update.
    """

    is_below_benchmark = serializers.BooleanField(read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = KitchenInventoryItem
        fields = [
            "id",
            "branch",
            "branch_name",
            "name",
            "unit",
            "total_quantity",
            "benchmark_quantity",
            "is_below_benchmark",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "branch",
            "branch_name",
            "is_below_benchmark",
            "created_at",
            "updated_at",
        ]

    def validate_benchmark_quantity(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Benchmark quantity cannot be negative.")
        return value

    def validate_total_quantity(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Stock quantity cannot be negative.")
        return value

    def create(self, validated_data):
        request = self.context.get("request")
        branch = resolve_request_branch(request)
        if not branch:
            raise serializers.ValidationError({
                "branch": (
                    "Select a branch (or assign one to your account) "
                    "to create kitchen inventory items."
                )
            })
        validated_data["branch"] = branch
        return super().create(validated_data)


class KitchenInventoryLogSerializer(serializers.ModelSerializer):
    """
    Serializer for daily kitchen inventory logs submitted by kitchen staff.

    Staff enter:
      - item            : FK to the inventory item
      - date            : defaults to today
      - received_quantity : new stock added today  (increases total)
      - consumed_quantity : quantity used today     (decreases total)
      - notes           : optional remarks

    Read-only extras:
      - item_name / item_unit  : for display
      - net_change             : received - consumed (positive = gain)
      - updated_by_username    : who submitted this log
    """

    item_name = serializers.CharField(source="item.name", read_only=True)
    item_unit = serializers.CharField(source="item.unit", read_only=True)
    net_change = serializers.DecimalField(
        max_digits=10, decimal_places=3, read_only=True
    )
    updated_by_username = serializers.CharField(
        source="updated_by.username", read_only=True
    )
    is_below_benchmark = serializers.BooleanField(read_only=True)

    class Meta:
        model = KitchenInventoryLog
        fields = [
            "id",
            "item",
            "item_name",
            "item_unit",
            "date",
            "received_quantity",
            "consumed_quantity",
            "net_change",
            "is_below_benchmark",
            "notes",
            "updated_by",
            "updated_by_username",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "item_name",
            "item_unit",
            "net_change",
            "is_below_benchmark",
            "updated_by",
            "updated_by_username",
            "created_at",
            "updated_at",
        ]

    def validate_received_quantity(self, value):
        if value < 0:
            raise serializers.ValidationError("Received quantity cannot be negative.")
        return value

    def validate_consumed_quantity(self, value):
        if value < 0:
            raise serializers.ValidationError("Consumed quantity cannot be negative.")
        return value

    def validate_item(self, item):
        request = self.context.get("request")
        branch_id = resolve_request_branch_id(request)
        if branch_id and item.branch_id != branch_id:
            raise serializers.ValidationError(
                "This inventory item does not belong to your branch."
            )
        return item

    def validate(self, attrs):
        # Warn if more is consumed than is currently in stock (optional guard)
        item = attrs.get("item") or (self.instance.item if self.instance else None)
        consumed = attrs.get(
            "consumed_quantity",
            getattr(self.instance, "consumed_quantity", 0),
        )
        received = attrs.get(
            "received_quantity",
            getattr(self.instance, "received_quantity", 0),
        )
        if item:
            projected = item.total_quantity + received - consumed
            if projected < 0:
                raise serializers.ValidationError({
                    "consumed_quantity": (
                        f"Cannot consume {consumed} {item.unit}. "
                        f"Current stock is {item.total_quantity} {item.unit}. "
                        f"This would result in negative stock."
                    )
                })
        return attrs

    def create(self, validated_data):
        validated_data["updated_by"] = self.context["request"].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["updated_by"] = self.context["request"].user
        return super().update(instance, validated_data)
