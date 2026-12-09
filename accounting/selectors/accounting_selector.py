from typing import Any, Dict, Optional

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import Coalesce
from rest_framework.exceptions import NotFound

from account.models import Branch
from accounting.models import (
    CashExpenditure,
    CreditEntry,
    CreditSettlement,
    VendorTransaction,
)
from common.branch_scope import can_override_branch, get_accessible_branch_ids


def _aggregate_balance_slice(
    cash_qs: QuerySet[CashExpenditure],
    online_qs: QuerySet[CashExpenditure],
    vendor_cash_qs: QuerySet[VendorTransaction],
    vendor_online_qs: QuerySet[VendorTransaction],
    settlement_qs: Optional[QuerySet[CreditSettlement]] = None,
) -> Dict[str, Any]:
    """Aggregate one balance slice (branch-scoped or company-wide)."""
    cash_agg = cash_qs.aggregate(
        base_cash_amount=Coalesce(Sum("cash_amount"), 0.0),
        total_credit_amount=Coalesce(Sum("credit_amount"), 0.0),
        total_delivery_charge=Coalesce(Sum("delivery_charge"), 0.0),
        standalone_delivery_charge=Coalesce(
            Sum("delivery_charge", filter=Q(cash_amount=0.0, online_amount=0.0)),
            0.0,
        ),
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

    if settlement_qs is None:
        settlement_qs = CreditSettlement.objects.filter(
            credit_entry__cash_entry__in=cash_qs
        )

    settlement_agg = settlement_qs.aggregate(
        settled_cash=Coalesce(Sum("cash_settled"), 0.0),
        settled_online=Coalesce(Sum("online_settled"), 0.0),
    )
    settled_cash = round(float(settlement_agg["settled_cash"] or 0.0), 2)
    settled_online = round(float(settlement_agg["settled_online"] or 0.0), 2)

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
    standalone_delivery_charge = round(
        float(cash_agg["standalone_delivery_charge"] or 0.0), 2
    )
    total_credit_amount = round(float(cash_agg["total_credit_amount"] or 0.0), 2)

    available_balance = round(
        total_cash_available_amount
        + total_online_available_amount
        - standalone_delivery_charge,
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
    else:
        vendor_base = vendor_transaction_queryset.filter(
            transaction_type=VendorTransaction.TransactionType.PAYMENT
        )

    if branch_id:
        vendor_base = vendor_base.filter(
            Q(vendor__branch_id=branch_id)
            | Q(vendor__branch__isnull=True, branch_id=branch_id)
        )
    vendor_cash_qs = vendor_base
    vendor_online_qs = vendor_base

    settlement_qs = CreditSettlement.objects.all()
    if branch_id:
        settlement_qs = settlement_qs.filter(
            Q(branch_id=branch_id)
            | Q(branch__isnull=True, credit_entry__branch_id=branch_id)
            | Q(
                branch__isnull=True,
                credit_entry__branch__isnull=True,
                credit_entry__cash_entry__branch_id=branch_id,
            )
        )
    if start_date:
        settlement_qs = settlement_qs.filter(settled_date__gte=start_date)
    if end_date:
        settlement_qs = settlement_qs.filter(settled_date__lte=end_date)

    return cash_qs, online_qs, vendor_cash_qs, vendor_online_qs, settlement_qs


def get_cash_balance_summary(
    queryset: Optional[QuerySet[CashExpenditure]] = None,
    branch_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    vendor_transaction_queryset: Optional[QuerySet[VendorTransaction]] = None,
) -> Dict[str, Any]:
    """
    Balance summary selector.

    - When branch_id is provided: all metrics (available balance, physical cash,
      online/digital, credit, delivery charge, and vendor paid) are scoped strictly
      to that branch.
    - When branch_id is None (no branch or superadmin all-branches view):
      all metrics reflect the overall company-wide totals across all branches.
    """
    cash_qs, online_qs, vendor_cash_qs, vendor_online_qs, settlement_qs = (
        _build_scoped_querysets(
            branch_id=branch_id,
            start_date=start_date,
            end_date=end_date,
            queryset=queryset,
            vendor_transaction_queryset=vendor_transaction_queryset,
        )
    )
    scoped_slice = _aggregate_balance_slice(
        cash_qs,
        online_qs,
        vendor_cash_qs,
        vendor_online_qs,
        settlement_qs=settlement_qs,
    )

    return {
        "total_cash_amount": scoped_slice["total_cash_amount"],
        "total_online_amount": scoped_slice["total_online_amount"],
        "total_cash_available_amount": scoped_slice["total_cash_available_amount"],
        "total_online_available_amount": scoped_slice["total_online_available_amount"],
        "total_credit_amount": scoped_slice["total_credit_amount"],
        "total_delivery_charge": scoped_slice["total_delivery_charge"],
        "total_vendor_paid_amount": scoped_slice["total_vendor_paid_amount"],
        "total_vendor_cash_paid": scoped_slice["total_vendor_cash_paid"],
        "total_vendor_online_paid": scoped_slice["total_vendor_online_paid"],
        "total_available_balance": scoped_slice["available_balance"],
        "available_balance": scoped_slice["available_balance"],
        "total_entries": scoped_slice["total_entries"],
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
        queryset = queryset.filter(
            Q(branch_id=branch_id)
            | Q(branch__isnull=True, cash_entry__branch_id=branch_id)
        )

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


def resolve_branch_for_audit(
    *,
    user: Optional[Any] = None,
    branch_id: Optional[int] = None,
    branch_name: Optional[str] = None,
    default_keyword: str = "sankh",
) -> Branch:
    """
    Resolve the target Branch for a branch actual-balance check.

    - Non-superadmin users are constrained to their accessible branches.
    - Explicit branch_id or branch_name is respected when permitted.
    - Otherwise defaults to the branch matching default_keyword (Sankhamul/Sankhmul).
    """
    branches = Branch.objects.all()
    if user is not None and not can_override_branch(user):
        accessible = get_accessible_branch_ids(user)
        if not accessible:
            raise NotFound("No accessible branch is assigned to this user.")
        branches = branches.filter(id__in=accessible)

    if branch_id is not None:
        branch = branches.filter(id=branch_id).first()
        if branch is None:
            raise NotFound(f"Branch with id={branch_id} was not found in your scope.")
        return branch

    if branch_name:
        term = str(branch_name).strip()
        branch = branches.filter(
            Q(name__icontains=term) | Q(slug__icontains=term)
        ).first()
        if branch is None:
            raise NotFound(f"No branch matching '{term}' was found.")
        return branch

    branch = branches.filter(
        Q(name__icontains=default_keyword) | Q(slug__icontains=default_keyword)
    ).first()
    if branch is None:
        if user is not None and not can_override_branch(user):
            fallback = branches.first()
            if fallback is not None:
                return fallback
        raise NotFound(
            f"Default branch matching '{default_keyword}' was not found. "
            "Pass ?branch=<id> or ?branch_name=<name> to specify a branch."
        )
    return branch


def _aggregate_branch_cash_flow(
    branch_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Aggregate all CashExpenditure records for a branch."""
    qs = CashExpenditure.objects.filter(branch_id=branch_id)
    if start_date:
        qs = qs.filter(date__gte=start_date)
    if end_date:
        qs = qs.filter(date__lte=end_date)

    agg = qs.aggregate(
        total_entries=Count("id"),
        total_cash_in=Coalesce(Sum("cash_amount"), 0.0),
        total_online_in=Coalesce(Sum("online_amount"), 0.0),
        total_delivery_charge=Coalesce(Sum("delivery_charge"), 0.0),
        standalone_delivery_charge=Coalesce(
            Sum("delivery_charge", filter=Q(cash_amount=0.0, online_amount=0.0)),
            0.0,
        ),
        total_cash_flow_credit=Coalesce(Sum("credit_amount"), 0.0),
    )

    total_cash_in = round(float(agg["total_cash_in"] or 0.0), 2)
    total_online_in = round(float(agg["total_online_in"] or 0.0), 2)
    total_gross_collected = round(total_cash_in + total_online_in, 2)
    total_delivery_charge = round(float(agg["total_delivery_charge"] or 0.0), 2)
    standalone_delivery_charge = round(
        float(agg["standalone_delivery_charge"] or 0.0), 2
    )
    total_cash_flow_credit = round(float(agg["total_cash_flow_credit"] or 0.0), 2)
    net_cash_flow = round(total_gross_collected - standalone_delivery_charge, 2)

    return {
        "total_entries": agg["total_entries"],
        "total_cash_in": total_cash_in,
        "total_online_in": total_online_in,
        "total_gross_collected": total_gross_collected,
        "total_delivery_charge": total_delivery_charge,
        "standalone_delivery_charge": standalone_delivery_charge,
        "total_cash_flow_credit": total_cash_flow_credit,
        "net_cash_flow": net_cash_flow,
    }


def _aggregate_branch_credits(
    branch_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggregate all CreditEntry (linked + standalone) and CreditSettlement records
    for a branch. Settlements are grouped by settled_date for cash inflow accuracy.
    """
    credit_qs = CreditEntry.objects.filter(
        Q(branch_id=branch_id) | Q(branch__isnull=True, cash_entry__branch_id=branch_id)
    )
    if start_date:
        credit_qs = credit_qs.filter(
            Q(date__gte=start_date) | Q(cash_entry__date__gte=start_date)
        )
    if end_date:
        credit_qs = credit_qs.filter(
            Q(date__lte=end_date) | Q(cash_entry__date__lte=end_date)
        )

    entry_agg = credit_qs.aggregate(
        total_entries=Count("id"),
        pending_count=Count("id", filter=Q(status=CreditEntry.Status.PENDING)),
        settled_count=Count("id", filter=Q(status=CreditEntry.Status.SETTLED)),
        total_credit_given=Coalesce(Sum("credit_amount"), 0.0),
        linked_credit_given=Coalesce(
            Sum("credit_amount", filter=Q(cash_entry__isnull=False)), 0.0
        ),
        standalone_credit_given=Coalesce(
            Sum("credit_amount", filter=Q(cash_entry__isnull=True)), 0.0
        ),
    )

    # Settled amount against the filtered credit entries (for accurate remaining due)
    settled_against_entries_agg = CreditSettlement.objects.filter(
        credit_entry__in=credit_qs
    ).aggregate(
        settled_cash=Coalesce(Sum("cash_settled"), 0.0),
        settled_online=Coalesce(Sum("online_settled"), 0.0),
    )
    settled_against_entries = round(
        float(settled_against_entries_agg["settled_cash"] or 0.0)
        + float(settled_against_entries_agg["settled_online"] or 0.0),
        2,
    )

    # Actual cash/online received from credit settlements in the period (linked + standalone)
    settlement_qs = CreditSettlement.objects.filter(
        Q(branch_id=branch_id)
        | Q(branch__isnull=True, credit_entry__branch_id=branch_id)
        | Q(
            branch__isnull=True,
            credit_entry__branch__isnull=True,
            credit_entry__cash_entry__branch_id=branch_id,
        )
    )
    if start_date:
        settlement_qs = settlement_qs.filter(settled_date__gte=start_date)
    if end_date:
        settlement_qs = settlement_qs.filter(settled_date__lte=end_date)

    settlement_agg = settlement_qs.aggregate(
        settlement_count=Count("id"),
        settled_cash=Coalesce(Sum("cash_settled"), 0.0),
        settled_online=Coalesce(Sum("online_settled"), 0.0),
    )

    total_credit_given = round(float(entry_agg["total_credit_given"] or 0.0), 2)
    linked_credit_given = round(float(entry_agg["linked_credit_given"] or 0.0), 2)
    standalone_credit_given = round(
        float(entry_agg["standalone_credit_given"] or 0.0), 2
    )
    settled_cash = round(float(settlement_agg["settled_cash"] or 0.0), 2)
    settled_online = round(float(settlement_agg["settled_online"] or 0.0), 2)
    total_credit_settled = round(settled_cash + settled_online, 2)
    total_credit_outstanding = round(total_credit_given - settled_against_entries, 2)

    return {
        "total_entries": entry_agg["total_entries"],
        "pending_count": entry_agg["pending_count"],
        "settled_count": entry_agg["settled_count"],
        "settlement_count": settlement_agg["settlement_count"],
        "total_credit_given": total_credit_given,
        "linked_credit_given": linked_credit_given,
        "standalone_credit_given": standalone_credit_given,
        "settled_cash": settled_cash,
        "settled_online": settled_online,
        "total_credit_settled": total_credit_settled,
        "total_credit_outstanding": total_credit_outstanding,
    }


def _aggregate_branch_vendors(
    branch_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggregate all VendorTransaction records belonging to a branch's vendors
    (matching Vendor list/summary branch resolution with transaction.branch fallback).
    """
    qs = VendorTransaction.objects.filter(
        Q(vendor__branch_id=branch_id)
        | Q(vendor__branch__isnull=True, branch_id=branch_id)
    )
    if start_date:
        qs = qs.filter(date__gte=start_date)
    if end_date:
        qs = qs.filter(date__lte=end_date)

    agg = qs.aggregate(
        total_entries=Count("id"),
        bill_count=Count(
            "id", filter=Q(transaction_type=VendorTransaction.TransactionType.BILL)
        ),
        payment_count=Count(
            "id", filter=Q(transaction_type=VendorTransaction.TransactionType.PAYMENT)
        ),
        total_billed=Coalesce(
            Sum(
                "amount",
                filter=Q(transaction_type=VendorTransaction.TransactionType.BILL),
            ),
            0.0,
        ),
        total_paid=Coalesce(
            Sum(
                "amount",
                filter=Q(transaction_type=VendorTransaction.TransactionType.PAYMENT),
            ),
            0.0,
        ),
        cash_paid=Coalesce(
            Sum(
                "amount",
                filter=Q(
                    transaction_type=VendorTransaction.TransactionType.PAYMENT,
                    payment_method__iexact=VendorTransaction.PaymentMethod.CASH,
                ),
            ),
            0.0,
        ),
        online_paid=Coalesce(
            Sum(
                "amount",
                filter=Q(
                    transaction_type=VendorTransaction.TransactionType.PAYMENT,
                    payment_method__iexact=VendorTransaction.PaymentMethod.ONLINE,
                ),
            ),
            0.0,
        ),
    )

    total_billed = round(float(agg["total_billed"] or 0.0), 2)
    total_paid = round(float(agg["total_paid"] or 0.0), 2)
    cash_paid = round(float(agg["cash_paid"] or 0.0), 2)
    online_paid = round(float(agg["online_paid"] or 0.0), 2)
    other_paid = round(max(total_paid - cash_paid - online_paid, 0.0), 2)
    effective_online_paid = round(online_paid + other_paid, 2)
    total_remaining_due = round(total_billed - total_paid, 2)

    return {
        "total_entries": agg["total_entries"],
        "bill_count": agg["bill_count"],
        "payment_count": agg["payment_count"],
        "total_billed": total_billed,
        "total_paid": total_paid,
        "cash_paid": cash_paid,
        "online_paid": online_paid,
        "other_paid": other_paid,
        "effective_online_paid": effective_online_paid,
        "total_remaining_due": total_remaining_due,
    }


def get_branch_actual_balance(
    *,
    user: Optional[Any] = None,
    branch_id: Optional[int] = None,
    branch_name: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    default_keyword: str = "sankh",
) -> Dict[str, Any]:
    """
    Reconcile actual cash/online balance for a single branch (defaults to Sankhamul)
    by checking all CashExpenditure rows, all CreditEntry/CreditSettlement records
    (including standalone credits), and all VendorTransaction records.
    """
    branch = resolve_branch_for_audit(
        user=user,
        branch_id=branch_id,
        branch_name=branch_name,
        default_keyword=default_keyword,
    )

    cash_flow = _aggregate_branch_cash_flow(
        branch.id, start_date=start_date, end_date=end_date
    )
    credits = _aggregate_branch_credits(
        branch.id, start_date=start_date, end_date=end_date
    )
    vendors = _aggregate_branch_vendors(
        branch.id, start_date=start_date, end_date=end_date
    )

    total_inflows = round(
        cash_flow["total_cash_in"]
        + cash_flow["total_online_in"]
        + credits["total_credit_settled"],
        2,
    )
    standalone_delivery_charge = cash_flow["standalone_delivery_charge"]
    total_outflows = round(vendors["total_paid"] + standalone_delivery_charge, 2)

    cash_available_before_delivery = round(
        cash_flow["total_cash_in"] + credits["settled_cash"] - vendors["cash_paid"],
        2,
    )
    online_available_before_delivery = round(
        cash_flow["total_online_in"]
        + credits["settled_online"]
        - vendors["effective_online_paid"],
        2,
    )

    actual_available_balance = round(total_inflows - total_outflows, 2)
    balance_with_pending_credits = round(
        actual_available_balance + credits["total_credit_outstanding"], 2
    )
    net_position_after_vendor_dues = round(
        balance_with_pending_credits - vendors["total_remaining_due"], 2
    )

    formula_breakdown = (
        f"(Cash {cash_flow['total_cash_in']} + Online {cash_flow['total_online_in']} "
        f"+ Credit Settled {credits['total_credit_settled']}) "
        f"- (Vendor Paid {vendors['total_paid']} + Standalone Delivery {standalone_delivery_charge}) "
        f"= {actual_available_balance}"
    )

    # Compare against existing /accounting/balance/ logic to highlight calculation differences
    existing_summary = get_cash_balance_summary(
        branch_id=branch.id,
        start_date=start_date,
        end_date=end_date,
    )
    existing_branch_slice_balance = round(
        existing_summary["available_balance"],
        2,
    )
    existing_company_balance = round(existing_summary["available_balance"], 2)

    standalone_settlement_agg = CreditSettlement.objects.filter(
        credit_entry__cash_entry__isnull=True
    ).filter(
        Q(branch_id=branch.id)
        | Q(branch__isnull=True, credit_entry__branch_id=branch.id)
    )
    if start_date:
        standalone_settlement_agg = standalone_settlement_agg.filter(
            settled_date__gte=start_date
        )
    if end_date:
        standalone_settlement_agg = standalone_settlement_agg.filter(
            settled_date__lte=end_date
        )
    standalone_settled_totals = standalone_settlement_agg.aggregate(
        cash=Coalesce(Sum("cash_settled"), 0.0),
        online=Coalesce(Sum("online_settled"), 0.0),
    )
    standalone_settled_missed = round(
        float(standalone_settled_totals["cash"] or 0.0)
        + float(standalone_settled_totals["online"] or 0.0),
        2,
    )

    vendor_branch_mismatch_count = VendorTransaction.objects.filter(
        (Q(vendor__branch_id=branch.id) & ~Q(branch_id=branch.id))
        | (Q(branch_id=branch.id) & ~Q(vendor__branch_id=branch.id))
    ).count()

    balance_before_delivery_charge = round(total_inflows - vendors["total_paid"], 2)
    diff_vs_company_summary = round(
        actual_available_balance - existing_company_balance, 2
    )
    diff_vs_branch_summary = round(
        actual_available_balance - existing_branch_slice_balance, 2
    )

    findings = []
    if standalone_settled_missed > 0:
        findings.append(
            f"Rs. {standalone_settled_missed} from standalone credit settlements is "
            "excluded by /accounting/balance/ because cash_entry is null."
        )
    if (
        abs(diff_vs_company_summary) > 0.01
        and existing_company_balance != existing_branch_slice_balance
    ):
        findings.append(
            f"/accounting/balance/ returns company-wide available_balance "
            f"({existing_company_balance}) across all branches instead of "
            f"{branch.name}-only ({actual_available_balance})."
        )
    if (
        vendors["payment_count"] > cash_flow["total_entries"]
        and actual_available_balance < 0
    ):
        findings.append(
            f"Vendor payments ({vendors['payment_count']} payments totaling Rs. {vendors['total_paid']}) "
            f"plus standalone delivery charges (Rs. {standalone_delivery_charge}) exceed recorded "
            f"Cash Flow inflows across {cash_flow['total_entries']} entries (Rs. {total_inflows})."
        )
    if actual_available_balance < 0 <= balance_before_delivery_charge:
        findings.append(
            f"Balance before standalone delivery charges is positive (Rs. {balance_before_delivery_charge}), "
            f"but subtracting Rs. {standalone_delivery_charge} in standalone delivery charges makes it "
            f"Rs. {actual_available_balance}."
        )
    if vendor_branch_mismatch_count > 0:
        findings.append(
            f"{vendor_branch_mismatch_count} vendor transaction(s) have a transaction branch "
            "different from their vendor's branch."
        )

    return {
        "branch": {
            "id": branch.id,
            "name": branch.name,
            "slug": branch.slug,
        },
        "start_date": str(start_date) if start_date else None,
        "end_date": str(end_date) if end_date else None,
        "cash_flow": cash_flow,
        "credits": credits,
        "vendors": vendors,
        "balance": {
            "total_inflows": total_inflows,
            "total_outflows": total_outflows,
            "cash_available_before_delivery": cash_available_before_delivery,
            "online_available_before_delivery": online_available_before_delivery,
            "balance_before_delivery_charge": balance_before_delivery_charge,
            "actual_available_balance": actual_available_balance,
            "balance_with_pending_credits": balance_with_pending_credits,
            "net_position_after_vendor_dues": net_position_after_vendor_dues,
            "formula_breakdown": formula_breakdown,
        },
        "diagnostics": {
            "existing_summary_branch_balance": existing_branch_slice_balance,
            "existing_summary_company_available_balance": existing_company_balance,
            "difference_vs_branch_summary": diff_vs_branch_summary,
            "difference_vs_company_summary": diff_vs_company_summary,
            "standalone_credit_settlements_missed_in_summary": standalone_settled_missed,
            "vendor_branch_mismatch_count": vendor_branch_mismatch_count,
            "findings": findings,
        },
    }
