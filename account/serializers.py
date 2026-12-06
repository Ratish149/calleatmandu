from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.utils import timezone
from rest_framework import serializers

from account.models import Branch
from common.branch_scope import can_override_branch
from account.services.auth_service import register_user

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    """
    Serializer representing the User profile details.
    """

    full_name = serializers.SerializerMethodField()
    branches = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Branch.objects.all(), required=False
    )

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "role",
            "branch",
            "branches",
        )
        read_only_fields = ("id",)

    def get_full_name(self, obj):
        name = f"{obj.first_name} {obj.last_name}".strip()
        return name if name else obj.username

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Ensure branches always includes primary for older clients / partial sync.
        ids = instance.get_accessible_branch_ids()
        data["branches"] = ids
        return data


class UserUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer for updating user details (first_name, last_name, email, phone_number, role, branch, branches).
    """

    full_name = serializers.SerializerMethodField()
    branches = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Branch.objects.all(),
        required=False,
    )

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "role",
            "branch",
            "branches",
        )
        read_only_fields = ("id",)

    def get_full_name(self, obj):
        name = f"{obj.first_name} {obj.last_name}".strip()
        return name if name else obj.username

    def validate_email(self, value):
        if value:
            user_id = self.instance.id if self.instance else None
            if User.objects.filter(email__iexact=value).exclude(id=user_id).exists():
                raise serializers.ValidationError(
                    "A user with this email address already exists."
                )
        return value

    def validate_phone_number(self, value):
        if value:
            user_id = self.instance.id if self.instance else None
            if User.objects.filter(phone_number=value).exclude(id=user_id).exists():
                raise serializers.ValidationError(
                    "A user with this phone number already exists."
                )
        return value

    def validate_role(self, value):
        if value == "superadmin":
            request = self.context.get("request")
            user = getattr(request, "user", None) if request else None
            if not can_override_branch(user):
                raise serializers.ValidationError(
                    "Only a superadmin can assign the superadmin role."
                )
        return value

    def update(self, instance, validated_data):
        branches = validated_data.pop("branches", serializers.empty)
        branches_provided = branches is not serializers.empty
        branch = validated_data.get("branch", serializers.empty)
        branch_provided = branch is not serializers.empty

        full_name = self.initial_data.get("full_name")
        if full_name:
            names = str(full_name).strip().split(" ", 1)
            validated_data["first_name"] = names[0]
            validated_data["last_name"] = names[1] if len(names) > 1 else ""

        instance = super().update(instance, validated_data)

        if branches_provided:
            branch_list = list(branches or [])
            instance.branches.set(branch_list)
            if branch_provided:
                if branch is not None and (
                    not branch_list or branch in branch_list
                ):
                    instance.branch = branch
                elif branch is None and not branch_list:
                    instance.branch = None
                elif branch_list:
                    instance.branch = branch_list[0]
            elif branch_list:
                if instance.branch_id not in {b.pk for b in branch_list}:
                    instance.branch = branch_list[0]
            else:
                instance.branch = None
            instance.save(update_fields=["branch"])
        elif branch_provided:
            if branch is not None:
                instance.branches.set([branch])
            else:
                instance.branches.clear()

        return instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["branches"] = instance.get_accessible_branch_ids()
        return data


class SignupSerializer(serializers.Serializer):
    """
    Serializer for handling user registration with full_name, email, password, and optional phone_number.
    """

    full_name = serializers.CharField(max_length=255, required=True)
    email = serializers.EmailField(required=True)
    password = serializers.CharField(write_only=True, required=True, min_length=6)
    phone_number = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )
    role = serializers.ChoiceField(
        choices=User.ROLE_CHOICES, required=False, default="customer"
    )
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(), required=False, allow_null=True, default=None
    )
    branches = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Branch.objects.all(),
        required=False,
    )

    def validate_email(self, value):
        if value:
            if User.objects.filter(email__iexact=value).exists():
                raise serializers.ValidationError(
                    "A user with this email address already exists."
                )
        return value

    def validate_role(self, value):
        if value == "superadmin":
            request = self.context.get("request")
            user = getattr(request, "user", None) if request else None
            if not can_override_branch(user):
                raise serializers.ValidationError(
                    "Only a superadmin can assign the superadmin role."
                )
        return value

    def create(self, validated_data):
        branches = validated_data.pop("branches", None)
        return register_user(
            full_name=validated_data["full_name"],
            email=validated_data["email"],
            password=validated_data["password"],
            phone_number=validated_data.get("phone_number", ""),
            role=validated_data.get("role", "customer"),
            branch=validated_data.get("branch"),
            branches=branches,
        )


class LoginSerializer(serializers.Serializer):
    """
    Serializer for validating user login credentials using email and password.
    """

    email = serializers.EmailField(required=True)
    password = serializers.CharField(write_only=True, required=True)

    def validate(self, attrs):
        email = attrs.get("email")
        password = attrs.get("password")

        user_obj = User.objects.filter(email__iexact=email).first()

        if not user_obj:
            raise serializers.ValidationError(
                "Unable to log in with provided credentials. Invalid email or password."
            )

        user = authenticate(username=user_obj.username, password=password)

        if not user:
            raise serializers.ValidationError(
                "Unable to log in with provided credentials. Invalid email or password."
            )

        if not user.is_active:
            raise serializers.ValidationError("User account is deactivated.")

        attrs["user"] = user
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    """
    Serializer for changing user password using authentication token.
    Requires old_password and new_password.
    """

    old_password = serializers.CharField(write_only=True, required=True)
    new_password = serializers.CharField(write_only=True, required=True, min_length=6)

    def validate_old_password(self, value):
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("Old password is incorrect.")
        return value

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save()
        return user


class GoogleLoginSerializer(serializers.Serializer):
    """
    Serializer for validating Google OAuth social login payload.
    """

    id_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Google OAuth2 ID token generated by frontend/client login.",
    )
    access_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Google OAuth2 Access token generated by frontend/client login.",
    )
    client_id = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Optional Google OAuth Client ID.",
    )

    def validate(self, attrs):
        id_token = attrs.get("id_token")
        access_token = attrs.get("access_token")

        if not id_token and not access_token:
            raise serializers.ValidationError(
                "At least one of 'id_token' or 'access_token' is required."
            )
        return attrs


class CustomerCreateSerializer(serializers.Serializer):
    """
    Serializer for creating a customer using only full_name and phone_number.
    Does not require email or password.
    """

    full_name = serializers.CharField(max_length=255, required=True)
    phone_number = serializers.CharField(max_length=20, required=True)

    def validate_phone_number(self, value):
        if value:
            if User.objects.filter(phone_number=value).exists():
                raise serializers.ValidationError(
                    "A customer with this phone number already exists."
                )
        return value

    def create(self, validated_data):
        full_name = validated_data["full_name"]
        phone_number = validated_data["phone_number"]

        names = full_name.strip().split(" ", 1)
        first_name = names[0]
        last_name = names[1] if len(names) > 1 else ""

        # Generate a unique username from phone number or name
        base_username = phone_number if phone_number else f"cust_{first_name.lower()}"
        username = base_username
        counter = 1
        while User.objects.filter(username__iexact=username).exists():
            username = f"{base_username}_{counter}"
            counter += 1

        request = self.context.get("request")
        from common.branch_scope import resolve_request_branch

        branch = resolve_request_branch(request)
        if branch is None and request is not None:
            user_obj = getattr(request, "user", None)
            branch = getattr(user_obj, "branch", None) if user_obj else None

        user = User(
            username=username,
            first_name=first_name,
            last_name=last_name,
            phone_number=phone_number,
            role="customer",
            branch=branch,
        )
        user.set_unusable_password()
        user.save()
        return user


class BranchSerializer(serializers.ModelSerializer):
    """
    Serializer representing the Branch details.
    inventory_branch: optional shared stock owner (e.g. Juneli → Sankhamul).
    inventory_branch_name / effective_inventory_branch_id help the admin UI.
    """

    inventory_branch_name = serializers.CharField(
        source="inventory_branch.name", read_only=True, allow_null=True
    )
    effective_inventory_branch_id = serializers.SerializerMethodField()

    class Meta:
        model = Branch
        fields = (
            "id",
            "name",
            "slug",
            "address",
            "latitude",
            "longitude",
            "phone",
            "image",
            "opening_time",
            "closing_time",
            "inventory_branch",
            "inventory_branch_name",
            "effective_inventory_branch_id",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "slug",
            "inventory_branch_name",
            "effective_inventory_branch_id",
            "created_at",
            "updated_at",
        )

    def get_effective_inventory_branch_id(self, obj):
        return obj.get_inventory_branch_id()

    def validate_inventory_branch(self, value):
        if value is None:
            return value
        instance = getattr(self, "instance", None)
        if instance and value.pk == instance.pk:
            raise serializers.ValidationError(
                "A branch cannot use itself as inventory_branch."
            )
        return value


class CustomerSerializer(serializers.ModelSerializer):
    """
    Serializer representing customer details along with order activity status:
    - User details: id, username, email, first_name, last_name, full_name, phone_number, role, branch, branch_name, date_joined
    - status: 'active' if customer placed an order recently (e.g. within 20 days), else 'inactive'
    - activity_status: 'active' or 'inactive' (alias for status)
    - is_active_customer: Boolean flag indicating if active
    - last_order_date: Datetime of the customer's most recent order (or null if never ordered)
    - total_orders: Total count of non-cancelled orders placed by the customer
    - days_since_last_order: Number of days elapsed since the most recent order (or null if never ordered)
    """

    full_name = serializers.SerializerMethodField()
    branch_name = serializers.CharField(
        source="branch.name", read_only=True, default=None
    )
    activity_status = serializers.SerializerMethodField()
    last_order_date = serializers.DateTimeField(read_only=True, allow_null=True)
    total_orders = serializers.IntegerField(read_only=True, default=0)
    days_since_last_order = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "role",
            "activity_status",
            "last_order_date",
            "total_orders",
            "days_since_last_order",
            "branch",
            "branch_name",
            "date_joined",
        )
        read_only_fields = fields

    def get_full_name(self, obj):
        name = f"{obj.first_name} {obj.last_name}".strip()
        return name if name else obj.username

    def get_activity_status(self, obj):
        last_order_date = getattr(obj, "last_order_date", None)
        if last_order_date is None and getattr(obj, "pk", None):
            from order.models import Order

            last_order_date = (
                obj.orders
                .exclude(status=Order.OrderStatus.CANCELLED)
                .order_by("-created_at")
                .values_list("created_at", flat=True)
                .first()
            )

        if last_order_date:
            return (
                "active"
                if timezone.now() - last_order_date <= timedelta(days=20)
                else "inactive"
            )
        return "inactive"

    def get_days_since_last_order(self, obj):
        last_order = getattr(obj, "last_order_date", None)
        if last_order:
            delta = timezone.now() - last_order
            return max(0, delta.days)
        return None


class CustomerActivitySerializer(serializers.ModelSerializer):
    """
    Serializer representing customer details along with recent order activity:
    - Core customer details (id, username, email, first_name, last_name, full_name, phone_number, branch)
    - total_orders: Total count of non-cancelled orders placed by the customer
    - last_order_date: Timestamp of the customer's most recent order
    - is_active_customer: Boolean indicating whether the customer ordered within threshold (default: 20 days)
    - status: 'active' or 'inactive'
    - activity_status: 'active' or 'inactive'
    - days_since_last_order: Number of days elapsed since the most recent order (or null if never ordered)
    - customer: Nested object of customer profile data
    """

    full_name = serializers.SerializerMethodField()
    branch_name = serializers.CharField(
        source="branch.name", read_only=True, default=None
    )
    status = serializers.SerializerMethodField()
    total_orders = serializers.IntegerField(read_only=True)
    last_order_date = serializers.DateTimeField(read_only=True, allow_null=True)
    is_active_customer = serializers.BooleanField(read_only=True)
    activity_status = serializers.SerializerMethodField()
    days_since_last_order = serializers.SerializerMethodField()
    customer = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "role",
            "status",
            "branch",
            "branch_name",
            "date_joined",
            "total_orders",
            "last_order_date",
            "is_active_customer",
            "activity_status",
            "days_since_last_order",
            "customer",
        )
        read_only_fields = fields

    def get_full_name(self, obj):
        name = f"{obj.first_name} {obj.last_name}".strip()
        return name if name else obj.username

    def get_status(self, obj):
        return "active" if getattr(obj, "is_active_customer", False) else "inactive"

    def get_activity_status(self, obj):
        return self.get_status(obj)

    def get_days_since_last_order(self, obj):
        last_order = getattr(obj, "last_order_date", None)
        if last_order:
            delta = timezone.now() - last_order
            return max(0, delta.days)
        return None

    def get_customer(self, obj):
        return {
            "id": obj.id,
            "username": obj.username,
            "email": obj.email,
            "first_name": obj.first_name,
            "last_name": obj.last_name,
            "full_name": self.get_full_name(obj),
            "phone_number": obj.phone_number,
            "role": obj.role,
            "branch": obj.branch_id,
            "branch_name": obj.branch.name if obj.branch else None,
            "date_joined": obj.date_joined,
        }
