from typing import Any, Dict, Optional

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import Coalesce

from accounting.models import (
    CashExpenditure,
    CreditEntry,
    CreditSettlement,
    VendorTransaction,
)


def _aggregate_balance_slice(
    cash_qs: QuerySet[CashExpenditure],
    online_qs: QuerySet[CashExpenditure],
    vendor_cash_qs: QuerySet[VendorTransaction],
    vendor_online_qs: QuerySet[VendorTransaction],
) -> Dict[str, Any]:
    """Aggregate one balance slice (branch-scoped or company-wide)."""
    cash_agg = cash_qs.aggregate(
        base_cash_amount=Coalesce(Sum("cash_amount"), 0.0),
        total_credit_amount=Coalesce(Sum("credit_amount"), 0.0),
        total_delivery_charge=Coalesce(Sum("delivery_charge"), 0.0),
        total_entries=Count("id"),
    )
    online_agg = online_qs.aggregate(
        base_online_amount=Coalesce(Sum("online_amount"), 0.0),
    )

    vendor_cash_agg = vendor_cash_qs.aggregate(
        total_vendor_cash_paid=Coalesce(
            Sum(
                "amount",
                filter=Q(payment_method__iexact=VendorTransaction.PaymentMethod.CASH),
            ),
            0.0,
        ),
    )
    vendor_online_agg = vendor_online_qs.aggregate(
        total_vendor_online_paid=Coalesce(
            Sum(
                "amount",
                filter=Q(payment_method__iexact=VendorTransaction.PaymentMethod.ONLINE),
            ),
            0.0,
        ),
        total_vendor_paid_amount=Coalesce(Sum("amount"), 0.0),
        total_vendor_cash_paid_scoped=Coalesce(
            Sum(
                "amount",
                filter=Q(payment_method__iexact=VendorTransaction.PaymentMethod.CASH),
            ),
            0.0,
        ),
    )

    settled_cash = round(
        float(
            CreditSettlement.objects.filter(
                credit_entry__cash_entry__in=cash_qs
            ).aggregate(total=Coalesce(Sum("cash_settled"), 0.0))["total"]
            or 0.0
        ),
        2,
    )
    settled_online = round(
        float(
            CreditSettlement.objects.filter(
                credit_entry__cash_entry__in=online_qs
            ).aggregate(total=Coalesce(Sum("online_settled"), 0.0))["total"]
            or 0.0
        ),
        2,
    )

    base_cash = round(float(cash_agg["base_cash_amount"] or 0.0), 2)
    base_online = round(float(online_agg["base_online_amount"] or 0.0), 2)

    total_vendor_cash_paid = round(
        float(vendor_cash_agg["total_vendor_cash_paid"] or 0.0), 2
    )
    total_vendor_online_paid = round(
        float(vendor_online_agg["total_vendor_online_paid"] or 0.0), 2
    )

    # Fold leftover non-cash / non-online payment methods into online paid
    online_scope_total_paid = round(
        float(vendor_online_agg["total_vendor_paid_amount"] or 0.0), 2
    )
    online_scope_cash_paid = round(
        float(vendor_online_agg["total_vendor_cash_paid_scoped"] or 0.0), 2
    )
    remaining_non_cash = round(
        online_scope_total_paid - (online_scope_cash_paid + total_vendor_online_paid),
        2,
    )
    if remaining_non_cash > 0:
        total_vendor_online_paid = round(
            total_vendor_online_paid + remaining_non_cash, 2
        )

    total_vendor_paid_amount = round(
        total_vendor_cash_paid + total_vendor_online_paid, 2
    )

    total_cash_available_amount = round(
        base_cash + settled_cash - total_vendor_cash_paid, 2
    )
    total_online_available_amount = round(
        base_online + settled_online - total_vendor_online_paid, 2
    )
    total_delivery_charge = round(float(cash_agg["total_delivery_charge"] or 0.0), 2)
    total_credit_amount = round(float(cash_agg["total_credit_amount"] or 0.0), 2)

    available_balance = round(
        total_cash_available_amount
        + total_online_available_amount
        - total_delivery_charge,
        2,
    )

    return {
        "total_cash_amount": base_cash,
        "total_online_amount": base_online,
        "total_cash_available_amount": total_cash_available_amount,
        "total_online_available_amount": total_online_available_amount,
        "total_credit_amount": total_credit_amount,
        "total_delivery_charge": total_delivery_charge,
        "total_vendor_paid_amount": total_vendor_paid_amount,
        "total_vendor_cash_paid": total_vendor_cash_paid,
        "total_vendor_online_paid": total_vendor_online_paid,
        "available_balance": available_balance,
        "total_entries": cash_agg["total_entries"],
    }


def _build_scoped_querysets(
    *,
    branch_id: Optional[int],
    start_date: Optional[str],
    end_date: Optional[str],
    queryset: Optional[QuerySet[CashExpenditure]] = None,
    vendor_transaction_queryset: Optional[QuerySet[VendorTransaction]] = None,
):
    """
    Build cash / online / vendor querysets for a scope.
    When branch_id is set, everything is branch-wise (including online).
    When branch_id is None, everything is company-wide.
    """
    cash_qs = queryset if queryset is not None else CashExpenditure.objects.all()
    if branch_id:
        cash_qs = cash_qs.filter(branch_id=branch_id)
    if start_date:
        cash_qs = cash_qs.filter(date__gte=start_date)
    if end_date:
        cash_qs = cash_qs.filter(date__lte=end_date)

    # Online uses the same branch scope as cash for "rest" metrics.
    online_qs = cash_qs

    if vendor_transaction_queryset is None:
        vendor_base = VendorTransaction.objects.filter(
            transaction_type=VendorTransaction.TransactionType.PAYMENT
        )
        if start_date:
            vendor_base = vendor_base.filter(date__gte=start_date)
        if end_date:
            vendor_base = vendor_base.filter(date__lte=end_date)
        if branch_id:
            vendor_base = vendor_base.filter(vendor__branch_id=branch_id)
        vendor_cash_qs = vendor_base
        vendor_online_qs = vendor_base
    else:
        vendor_base = vendor_transaction_queryset.filter(
            transaction_type=VendorTransaction.TransactionType.PAYMENT
        )
        if branch_id:
            vendor_base = vendor_base.filter(vendor__branch_id=branch_id)
        vendor_cash_qs = vendor_base
        vendor_online_qs = vendor_base

    return cash_qs, online_qs, vendor_cash_qs, vendor_online_qs


def get_cash_balance_summary(
    queryset: Optional[QuerySet[CashExpenditure]] = None,
    branch_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    vendor_transaction_queryset: Optional[QuerySet[VendorTransaction]] = None,
) -> Dict[str, Any]:
    """
    Balance summary selector.

    - Branch metrics (cash, online, delivery, credit, vendor paid, available cash/online):
      scoped to the authenticated user's branch when branch_id is provided.
    - available_balance / total_available_balance:
      always company-wide across ALL branches (same date filters), so the UI can
      show total money across Sankhamul + Juneli etc. while other cards stay branch-wise.
    """
    # --- Branch-wise (or unscoped) slice for detailed cards ---
    cash_qs, online_qs, vendor_cash_qs, vendor_online_qs = _build_scoped_querysets(
        branch_id=branch_id,
        start_date=start_date,
        end_date=end_date,
        queryset=queryset,
        vendor_transaction_queryset=vendor_transaction_queryset,
    )
    branch_slice = _aggregate_balance_slice(
        cash_qs, online_qs, vendor_cash_qs, vendor_online_qs
    )

    # --- Company-wide available balance (all branches) ---
    if branch_id:
        all_cash_qs, all_online_qs, all_vendor_cash_qs, all_vendor_online_qs = (
            _build_scoped_querysets(
                branch_id=None,
                start_date=start_date,
                end_date=end_date,
                queryset=None,  # ignore branch-filtered queryset
                vendor_transaction_queryset=None,
            )
        )
        company_slice = _aggregate_balance_slice(
            all_cash_qs, all_online_qs, all_vendor_cash_qs, all_vendor_online_qs
        )
        company_available = company_slice["available_balance"]
    else:
        company_available = branch_slice["available_balance"]

    return {
        "total_cash_amount": branch_slice["total_cash_amount"],
        "total_online_amount": branch_slice["total_online_amount"],
        "total_cash_available_amount": branch_slice["total_cash_available_amount"],
        "total_online_available_amount": branch_slice["total_online_available_amount"],
        "total_credit_amount": branch_slice["total_credit_amount"],
        "total_delivery_charge": branch_slice["total_delivery_charge"],
        "total_vendor_paid_amount": branch_slice["total_vendor_paid_amount"],
        "total_vendor_cash_paid": branch_slice["total_vendor_cash_paid"],
        "total_vendor_online_paid": branch_slice["total_vendor_online_paid"],
        "total_available_balance": company_available,
        "available_balance": company_available,
        "total_entries": branch_slice["total_entries"],
        "start_date": str(start_date) if start_date else None,
        "end_date": str(end_date) if end_date else None,
    }


def get_credit_stats(
    branch_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Dedicated credit statistics selector.

    Returns:
      total_credit_amount   = sum of all credit amounts given in period
      total_credit_settled  = sum of all settled amounts (cash + online)
      total_credit_remaining = total_credit_amount - total_credit_settled
      settled_count         = number of fully SETTLED credit entries
      pending_count         = number of PENDING credit entries
      total_entries         = total credit entries in period
    """
    queryset = CreditEntry.objects.select_related(
        "cash_entry", "settlement", "credit_owner"
    )

    if branch_id:
        queryset = queryset.filter(branch_id=branch_id)

    if start_date:
        queryset = queryset.filter(
            Q(date__gte=start_date) | Q(cash_entry__date__gte=start_date)
        )

    if end_date:
        queryset = queryset.filter(
            Q(date__lte=end_date) | Q(cash_entry__date__lte=end_date)
        )

    entry_agg = queryset.aggregate(
        total_credit_amount=Coalesce(Sum("credit_amount"), 0.0),
        total_entries=Count("id"),
        settled_count=Count("id", filter=Q(status=CreditEntry.Status.SETTLED)),
        pending_count=Count("id", filter=Q(status=CreditEntry.Status.PENDING)),
    )

    settlement_agg = CreditSettlement.objects.filter(
        credit_entry__in=queryset
    ).aggregate(
        settled_cash=Coalesce(Sum("cash_settled"), 0.0),
        settled_online=Coalesce(Sum("online_settled"), 0.0),
    )

    total_credit_amount = round(float(entry_agg["total_credit_amount"] or 0.0), 2)
    total_credit_settled = round(
        float(settlement_agg["settled_cash"] or 0.0)
        + float(settlement_agg["settled_online"] or 0.0),
        2,
    )
    total_credit_remaining = round(total_credit_amount - total_credit_settled, 2)

    return {
        "total_credit_amount": total_credit_amount,
        "total_credit_settled": total_credit_settled,
        "total_credit_remaining": total_credit_remaining,
        "settled_count": entry_agg["settled_count"],
        "pending_count": entry_agg["pending_count"],
        "total_entries": entry_agg["total_entries"],
        "start_date": str(start_date) if start_date else None,
        "end_date": str(end_date) if end_date else None,
    }
