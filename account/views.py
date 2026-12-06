from django.contrib.auth import get_user_model
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.filters import SearchFilter
from rest_framework.generics import (
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from account.filters import BranchFilter, CustomerActivityFilter, UserFilter
from account.models import Branch
from account.selectors import get_customer_activity_queryset
from account.serializers import (
    BranchSerializer,
    ChangePasswordSerializer,
    CustomerActivitySerializer,
    CustomerCreateSerializer,
    CustomerSerializer,
    GoogleLoginSerializer,
    LoginSerializer,
    SignupSerializer,
    UserSerializer,
    UserUpdateSerializer,
)
from account.services.auth_service import generate_tokens_for_user
from account.services.social_auth_service import google_social_login_service
from common.branch_scope import resolve_request_branch_id
from common.permissions import IsStaffOrOperationalRole
from common.utils import CustomPagination

User = get_user_model()


class UserListAPIView(ListAPIView):
    """
    API view to list users with filtering by role and search.
    """

    queryset = (
        User.objects.select_related("branch")
        .prefetch_related("branches")
        .order_by("-date_joined")
    )
    serializer_class = UserSerializer
    permission_classes = [IsStaffOrOperationalRole]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = UserFilter
    search_fields = ["first_name", "last_name", "username", "email", "phone_number"]
    pagination_class = CustomPagination

    def get_queryset(self):
        from django.db.models import Q

        qs = super().get_queryset().exclude(role="customer")
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            qs = qs.filter(
                Q(branch_id=branch_id) | Q(branches__id=branch_id)
            ).distinct()
        return qs


class UserRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, edit (PUT/PATCH), or delete a user instance by ID.
    """

    queryset = User.objects.select_related("branch").prefetch_related("branches")
    permission_classes = [IsStaffOrOperationalRole]

    def get_serializer_class(self):
        if self.request.method in ["PUT", "PATCH"]:
            return UserUpdateSerializer
        return UserSerializer


class UserMeAPIView(RetrieveUpdateAPIView):
    """
    API view to retrieve (GET) or partially update (PATCH) the currently authenticated user's details based on JWT token.
    """

    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return (
            User.objects.select_related("branch")
            .prefetch_related("branches")
            .get(pk=self.request.user.pk)
        )

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return UserUpdateSerializer
        return UserSerializer


class SignupView(GenericAPIView):
    """
    API view for user registration (signup).
    Requires full_name, email, password, and optional phone_number.
    """

    serializer_class = SignupSerializer
    permission_classes = (AllowAny,)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        return Response(
            {
                "message": "User registered successfully.",
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(GenericAPIView):
    """
    API view for user authentication (login).
    Requires email and password. Returns access/refresh JWT tokens and user profile details.
    """

    serializer_class = LoginSerializer
    permission_classes = (AllowAny,)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        # Call service to generate tokens
        tokens = generate_tokens_for_user(user)

        return Response(
            {
                "message": "Login successful.",
                "tokens": tokens,
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class ChangePasswordView(GenericAPIView):
    """
    API view for an authenticated user to change password using token.
    Requires old_password, new_password, and confirm_password.
    """

    serializer_class = ChangePasswordSerializer
    permission_classes = (IsAuthenticated,)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {"message": "Password changed successfully."},
            status=status.HTTP_200_OK,
        )


class GoogleLoginView(GenericAPIView):
    """
    API view for Google social authentication using django-allauth headless.
    Accepts id_token or access_token, authenticates/registers user, and returns JWT tokens.
    """

    serializer_class = GoogleLoginSerializer
    permission_classes = (AllowAny,)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        result = google_social_login_service(
            request=request,
            id_token=serializer.validated_data.get("id_token"),
            access_token=serializer.validated_data.get("access_token"),
            client_id=serializer.validated_data.get("client_id"),
        )

        return Response(
            {
                "message": "Google login successful.",
                "tokens": result["tokens"],
                "user": result["user"],
            },
            status=status.HTTP_200_OK,
        )


class CustomerListCreateAPIView(ListCreateAPIView):
    """
    API view to list all customers or create a new customer using full_name & phone_number.
    Annotates customers with recent order activity status ('active' / 'inactive' within 20 days)
    and their most recent order date.
    """

    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = CustomerActivityFilter
    pagination_class = CustomPagination
    search_fields = ["phone_number", "first_name", "last_name", "username", "email"]

    def get_queryset(self):
        try:
            days = int(self.request.query_params.get("days", 20))
        except (ValueError, TypeError):
            days = 20

        branch_id = resolve_request_branch_id(self.request)
        return get_customer_activity_queryset(days=days, branch_id=branch_id)

    def get_serializer_class(self):
        if self.request.method == "POST":
            return CustomerCreateSerializer
        return CustomerSerializer

    def create(self, request, *args, **kwargs):
        serializer = CustomerCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        customer = serializer.save()
        response_serializer = CustomerSerializer(customer)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class CustomerActivityListAPIView(ListAPIView):
    """
    API view to retrieve customer order activity and engagement:
    - Active: Customers who placed an order within the last 20 days (customizable via ?days=).
    - Inactive: Customers who have not ordered within 20 days or never placed an order.
    Returns customer details, total orders count, last order date, active status flag, and days elapsed.
    Supports filtering by ?status=active or ?status=inactive, ?branch=, and ?search=.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CustomerActivitySerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = CustomerActivityFilter
    search_fields = ["phone_number", "first_name", "last_name", "username", "email"]

    def get_queryset(self):
        try:
            days = int(self.request.query_params.get("days", 20))
        except (ValueError, TypeError):
            days = 20

        branch_id = resolve_request_branch_id(self.request)
        return get_customer_activity_queryset(days=days, branch_id=branch_id)


class BranchListCreateView(ListCreateAPIView):
    """
    API view to list all branches or create a new branch.
    GET is allowed for everyone. Write operations require authentication.
    """

    queryset = Branch.objects.all()
    serializer_class = BranchSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = BranchFilter
    search_fields = ["name"]

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]


class BranchRetrieveUpdateDestroyView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update or delete a branch instance.
    GET is allowed for everyone. Write operations require authentication.
    """

    queryset = Branch.objects.all()
    serializer_class = BranchSerializer
    lookup_field = "slug"

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]
