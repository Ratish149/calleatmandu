from django.db.models import Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.generics import (
    GenericAPIView,
    ListCreateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.response import Response

from accounting.filters import (
    CashExpenditureFilter,
    CreditEntryFilter,
    CreditOwnerFilter,
    VendorFilter,
    VendorSummaryFilter,
    VendorTransactionFilter,
)
from accounting.models import (
    CashExpenditure,
    CreditEntry,
    CreditOwner,
    Vendor,
    VendorTransaction,
)
from accounting.selectors import (
    get_branch_actual_balance,
    get_cash_balance_summary,
    get_credit_owner_summary_report,
    get_credit_stats,
    get_vendor_summary_report,
    get_vendor_transaction_summary,
)
from accounting.serializers import (
    BranchActualBalanceQuerySerializer,
    BranchActualBalanceResponseSerializer,
    CashBalanceSummarySerializer,
    CashExpenditureSerializer,
    CreditEntrySerializer,
    CreditOwnerSerializer,
    CreditSettleActionSerializer,
    CreditStatsSerializer,
    VendorSerializer,
    VendorSummaryResponseSerializer,
    VendorTransactionSerializer,
    VendorTransactionSummarySerializer,
)
from accounting.services.accounting_service import CreditEntryService
from accounting.services.credit_owner_service import CreditOwnerService
from accounting.services.vendor_service import VendorService
from common.branch_scope import resolve_request_branch_id
from common.permissions import IsStaffOrOperationalRole
from common.utils import CustomPagination


class CashExpenditureListCreateAPIView(ListCreateAPIView):
    """
    API view to list cash & expenditure transactions or record a new entry:
    - GET: Returns paginated transactions with embedded balance summary
           (total_cash_amount, total_online_amount, total_delivery_charge, total_available_balance).
    - POST: Adds a new record with cash_amount, online_amount, credit_amount, and delivery_charge.
            When credit_amount > 0, credit_owner is required and automatically creates a linked CreditEntry.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CashExpenditureSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = CashExpenditureFilter
    search_fields = ["notes", "created_by__username"]
    ordering_fields = [
        "date",
        "cash_amount",
        "online_amount",
        "delivery_charge",
        "created_at",
    ]
    ordering = ["-date", "-created_at"]

    def get_queryset(self):
        queryset = CashExpenditure.objects.select_related(
            "branch", "created_by", "credit_entry", "credit_entry__credit_owner"
        ).all()
        user = self.request.user
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset

    def list(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())

        branch_id = resolve_request_branch_id(request)

        # Calculate balance summary for the filtered dataset
        summary_data = get_cash_balance_summary(
            queryset=filtered_qs,
            branch_id=branch_id,
            start_date=request.query_params.get("start_date"),
            end_date=request.query_params.get("end_date"),
        )

        page = self.paginate_queryset(filtered_qs)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            paginated_response = self.get_paginated_response(serializer.data)
            paginated_response.data["summary"] = summary_data
            return paginated_response

        serializer = self.get_serializer(filtered_qs, many=True)
        return Response(
            {
                "summary": summary_data,
                "results": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class CashExpenditureRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update, partial update, or delete a cash/expenditure record.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CashExpenditureSerializer

    def get_queryset(self):
        queryset = CashExpenditure.objects.select_related(
            "branch", "created_by", "credit_entry", "credit_entry__credit_owner"
        ).all()
        user = self.request.user
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset


class CashBalanceSummaryAPIView(GenericAPIView):
    """
    Dedicated API view to retrieve comprehensive cash flow balance summary:

    - When a branch is resolved (branch user, multi-branch selection, or superadmin
      selecting a specific branch via X-Branch-ID / ?branch=):
      all metrics (available_balance, total_cash_amount, total_cash_available_amount,
      total_online_amount, total_online_available_amount, total_credit_amount,
      total_delivery_charge, total_vendor_paid_amount, total_vendor_cash_paid,
      total_vendor_online_paid) are scoped strictly to that branch.
    - When no branch is resolved (superadmin viewing all branches or user without
      an assigned branch): all metrics reflect the overall company-wide totals.

    Filters:
    - start_date (YYYY-MM-DD)
    - end_date (YYYY-MM-DD)
    - branch (Branch ID, superadmin / multi-branch override)
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CashBalanceSummarySerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = CashExpenditureFilter

    def get_queryset(self):
        queryset = CashExpenditure.objects.all()
        user = self.request.user
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset

    def get(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())
        branch_id = resolve_request_branch_id(request)

        summary = get_cash_balance_summary(
            queryset=filtered_qs,
            branch_id=branch_id,
            start_date=request.query_params.get("start_date"),
            end_date=request.query_params.get("end_date"),
        )
        serializer = self.get_serializer(summary)
        return Response(serializer.data, status=status.HTTP_200_OK)


class BranchActualBalanceAPIView(GenericAPIView):
    """
    GET endpoint to audit and calculate the actual balance of a branch
    (defaults to Sankhamul branch) across all Cash Flow, Credit Entries/Settlements
    (including standalone credits), and Vendor Transactions.

    Query params (all optional):
      - branch      (int): Target branch ID (defaults to Sankhamul branch if omitted).
      - branch_name (str): Branch name/slug keyword (defaults to Sankhamul).
      - start_date  (YYYY-MM-DD): Optional start date filter.
      - end_date    (YYYY-MM-DD): Optional end date filter.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = BranchActualBalanceResponseSerializer

    def get(self, request, *args, **kwargs):
        query_serializer = BranchActualBalanceQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        params = query_serializer.validated_data

        start_date = params.get("start_date")
        end_date = params.get("end_date")

        report = get_branch_actual_balance(
            user=request.user,
            branch_id=params.get("branch"),
            branch_name=params.get("branch_name"),
            start_date=str(start_date) if start_date else None,
            end_date=str(end_date) if end_date else None,
        )
        serializer = self.get_serializer(report)
        return Response(serializer.data, status=status.HTTP_200_OK)


class VendorListCreateAPIView(ListCreateAPIView):
    """
    API view to list vendors or create a new vendor:
    - GET: Returns paginated vendor list. Supports search (name, phone) and branch filter.
    - POST: Creates a new vendor. Branch is auto-assigned from the logged-in user.
    Filters: branch, search
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = VendorFilter
    search_fields = ["name", "phone_number", "address"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]

    def get_queryset(self):
        user = self.request.user
        queryset = Vendor.objects.select_related("branch").all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset


class VendorRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update, partial update, or delete a vendor.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorSerializer

    def get_queryset(self):
        user = self.request.user
        queryset = Vendor.objects.select_related("branch").all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset

    def perform_destroy(self, instance):
        VendorService.delete_vendor(instance)


class VendorTransactionListCreateAPIView(ListCreateAPIView):
    """
    API view to list vendor transactions or create a new one:
    - GET: Returns paginated transactions with embedded financial summary
           (total_billed, total_paid, remaining_due).
    - POST: Creates a new transaction (BILL or PAYMENT) for a vendor.
    Filters: vendor, transaction_type, payment_method, start_date, end_date, branch, search
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorTransactionSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = VendorTransactionFilter
    search_fields = ["notes", "vendor__name"]
    ordering_fields = ["date", "amount", "created_at"]
    ordering = ["-date", "-created_at"]

    def get_queryset(self):
        user = self.request.user
        queryset = VendorTransaction.objects.select_related(
            "vendor", "branch", "created_by"
        ).all()
        branch_id = resolve_request_branch_id(self.request)
        # Scope by vendor.branch with transaction.branch fallback when vendor.branch is null.
        if branch_id:
            queryset = queryset.filter(
                Q(vendor__branch_id=branch_id)
                | Q(vendor__branch__isnull=True, branch_id=branch_id)
            )
        return queryset

    def list(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())

        # Compute financial summary on the filtered dataset
        summary = get_vendor_transaction_summary(queryset=filtered_qs)

        page = self.paginate_queryset(filtered_qs)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            paginated_response = self.get_paginated_response(serializer.data)
            paginated_response.data["summary"] = summary
            return paginated_response

        serializer = self.get_serializer(filtered_qs, many=True)
        return Response(
            {"summary": summary, "results": serializer.data},
            status=status.HTTP_200_OK,
        )


class VendorTransactionRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update, partial update, or delete a vendor transaction.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorTransactionSerializer

    def get_queryset(self):
        user = self.request.user
        queryset = VendorTransaction.objects.select_related(
            "vendor", "branch", "created_by"
        ).all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(
                Q(vendor__branch_id=branch_id)
                | Q(vendor__branch__isnull=True, branch_id=branch_id)
            )
        return queryset


class VendorTransactionSummaryAPIView(GenericAPIView):
    """
    Dedicated API view to retrieve vendor transactions financial summary:
    - total_billed: Total bills/invoices billed by vendors.
    - total_paid: Total payments made to vendors.
    - remaining_due: Net outstanding balance owed (total_billed - total_paid).
    - total_entries: Total transaction count.
    - bill_count: Count of BILL transactions.
    - payment_count: Count of PAYMENT transactions.

    Filters:
    - vendor (Vendor ID)
    - transaction_type (BILL, PAYMENT)
    - payment_method
    - start_date (YYYY-MM-DD)
    - end_date (YYYY-MM-DD)
    - branch (Branch ID)
    - search (title, notes)
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorTransactionSummarySerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = VendorTransactionFilter

    def get_queryset(self):
        user = self.request.user
        queryset = VendorTransaction.objects.all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(
                Q(vendor__branch_id=branch_id)
                | Q(vendor__branch__isnull=True, branch_id=branch_id)
            )
        return queryset

    def get(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())
        summary = get_vendor_transaction_summary(
            queryset=filtered_qs,
            start_date=request.query_params.get("start_date"),
            end_date=request.query_params.get("end_date"),
        )
        serializer = self.get_serializer(summary)
        return Response(serializer.data, status=status.HTTP_200_OK)


class VendorSummaryAPIView(GenericAPIView):
    """
    Dedicated API view to retrieve vendor financial summary:
    - Without vendor filter: returns aggregated totals and individual breakdown across all vendors.
    - With vendor filter (?vendor=ID): returns summary and details for that specific vendor only.

    Filters:
    - vendor: Vendor ID (e.g. ?vendor=3)
    - branch: Branch ID
    - start_date: YYYY-MM-DD
    - end_date: YYYY-MM-DD
    - search: Vendor name or phone number
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = VendorSummaryResponseSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = VendorSummaryFilter
    queryset = Vendor.objects.all()

    def get(self, request, *args, **kwargs):
        params = request.query_params

        vendor_param = params.get("vendor")
        vendor_id = (
            int(vendor_param) if vendor_param and str(vendor_param).isdigit() else None
        )

        branch_id = resolve_request_branch_id(request)
        start_date = params.get("start_date")
        end_date = params.get("end_date")
        search = params.get("search")

        data = get_vendor_summary_report(
            vendor_id=vendor_id,
            branch_id=branch_id,
            start_date=start_date,
            end_date=end_date,
            search=search,
            user=request.user,
        )

        serializer = self.get_serializer(data)
        return Response(serializer.data, status=status.HTTP_200_OK)


class CreditOwnerListCreateAPIView(ListCreateAPIView):
    """
    API view to list credit owners or register a new credit owner:
    - GET: Returns paginated credit owners with their credit totals and due amounts.
    - POST: Registers a new credit owner. Branch is auto-assigned from user if omitted.
    Filters: branch, search
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditOwnerSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = CreditOwnerFilter
    search_fields = ["name", "phone_number", "address", "notes"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]

    def get_queryset(self):
        user = self.request.user
        queryset = CreditOwner.objects.select_related("branch").all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset


class CreditOwnerRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update, or delete a credit owner.
    Deletion is prevented if there is an outstanding balance.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditOwnerSerializer

    def get_queryset(self):
        user = self.request.user
        queryset = CreditOwner.objects.select_related("branch").all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        return queryset

    def perform_destroy(self, instance):
        CreditOwnerService.delete_credit_owner(instance)


class CreditOwnerSummaryAPIView(GenericAPIView):
    """
    GET endpoint returning aggregate credit statistics for credit owners:
    - total_credit_amount: Total credit given
    - total_settled_amount: Total settled amount
    - total_remaining_due: Outstanding credit balance
    - active_owners_count: Number of active credit owners
    """

    permission_classes = [IsStaffOrOperationalRole]

    def get(self, request, *args, **kwargs):
        owner_id = request.query_params.get("owner_id")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        branch_id = resolve_request_branch_id(request)

        summary = get_credit_owner_summary_report(
            owner_id=int(owner_id) if owner_id and str(owner_id).isdigit() else None,
            branch_id=branch_id,
            start_date=start_date,
            end_date=end_date,
            user=request.user,
        )
        return Response(summary, status=status.HTTP_200_OK)


class CreditEntryListAPIView(ListCreateAPIView):
    """
    API view to list all credit entries or create a standalone credit entry:
    - GET: Returns paginated credit entries with status, amounts, and settlement info.
           Supports filtering by status, branch, date range, credit owner, and search.
    - POST: Manually create a credit entry linked to an existing cash entry.
            (In normal flow, credit entries are auto-created from CashExpenditure
            when credit_amount > 0.)

    Filters: status, branch, credit_owner, start_date, end_date, search
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditEntrySerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = CreditEntryFilter
    search_fields = [
        "notes",
        "credit_owner__name",
        "credit_owner__phone_number",
    ]
    ordering_fields = [
        "date",
        "cash_entry__date",
        "credit_amount",
        "status",
        "created_at",
    ]
    ordering = ["-date", "-created_at"]

    def get_queryset(self):
        user = self.request.user
        queryset = CreditEntry.objects.select_related(
            "cash_entry", "branch", "created_by", "settlement", "credit_owner"
        ).all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(
                Q(branch_id=branch_id)
                | Q(branch__isnull=True, cash_entry__branch_id=branch_id)
            )
        return queryset


class CreditEntryRetrieveUpdateDestroyAPIView(RetrieveUpdateDestroyAPIView):
    """
    API view to retrieve, update, or delete a credit entry.
    Only PENDING credit entries (without a settlement) can be edited or deleted.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditEntrySerializer

    def get_queryset(self):
        user = self.request.user
        queryset = CreditEntry.objects.select_related(
            "cash_entry", "branch", "created_by", "settlement", "credit_owner"
        ).all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(
                Q(branch_id=branch_id)
                | Q(branch__isnull=True, cash_entry__branch_id=branch_id)
            )
        return queryset


class CreditSettleAPIView(GenericAPIView):
    """
    POST endpoint to settle a credit entry.

    Body:
      - cash_settled (float): Amount settled via cash (default 0).
      - online_settled (float): Amount settled via online (default 0).
      - settled_date (date, optional): Date of settlement (defaults to today).
      - notes (str, optional): Remarks.

    Rules:
      - At least one of cash_settled or online_settled must be > 0.
      - Total (cash + online) cannot exceed the original credit_amount.
      - A credit entry can only be settled once.

    Returns the updated CreditEntry with the embedded settlement.
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditSettleActionSerializer

    def get_object(self):
        user = self.request.user
        queryset = CreditEntry.objects.select_related("settlement").all()
        branch_id = resolve_request_branch_id(self.request)
        if branch_id:
            queryset = queryset.filter(
                Q(branch_id=branch_id)
                | Q(branch__isnull=True, cash_entry__branch_id=branch_id)
            )
        return queryset.get(pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        credit_entry = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user if request.user.is_authenticated else None
        CreditEntryService.settle_credit(
            credit_entry=credit_entry,
            data=serializer.validated_data,
            created_by=user,
        )

        # Return the refreshed CreditEntry with settlement nested
        credit_entry.refresh_from_db()
        response_serializer = CreditEntrySerializer(
            credit_entry, context={"request": request}
        )
        return Response(response_serializer.data, status=status.HTTP_200_OK)


class CreditStatsAPIView(GenericAPIView):
    """
    GET endpoint returning a credit statistics summary for the filtered period.

    Response fields:
      - total_credit_amount    : Total credit given in period.
      - total_credit_settled   : Amount already collected from credits.
      - total_credit_remaining : Still outstanding (total - settled).
      - settled_count          : Number of SETTLED credit entries.
      - pending_count          : Number of PENDING credit entries.
      - total_entries          : All credit entries in period.

    Query params:
      - branch      (int)
      - start_date  (YYYY-MM-DD)
      - end_date    (YYYY-MM-DD)
    """

    permission_classes = [IsStaffOrOperationalRole]
    serializer_class = CreditStatsSerializer

    def get(self, request, *args, **kwargs):
        params = request.query_params
        branch_id = resolve_request_branch_id(request)

        stats = get_credit_stats(
            branch_id=branch_id,
            start_date=params.get("start_date"),
            end_date=params.get("end_date"),
        )
        serializer = self.get_serializer(stats)
        return Response(serializer.data, status=status.HTTP_200_OK)
