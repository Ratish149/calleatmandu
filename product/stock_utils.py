"""Helpers for resolving and mutating branch-scoped product stock."""

from __future__ import annotations

from typing import Optional

from django.db.models import IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from product.models import ProductBranchStock


def resolve_stock_branch_id(request) -> Optional[int]:
    """
    Resolve which branch's stock to use:
    1. ?branch=<id> query param if valid
    2. else authenticated user's branch_id
    3. else None
    """
    if request is None:
        return None

    raw = None
    query_params = getattr(request, "query_params", None)
    if query_params is not None:
        raw = query_params.get("branch")
    elif hasattr(request, "GET"):
        raw = request.GET.get("branch")

    if raw not in (None, ""):
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass

    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return getattr(user, "branch_id", None)
    return None


def get_product_stock_for_branch(product_id: int, branch_id: Optional[int]) -> int:
    if not branch_id:
        return 0
    row = (
        ProductBranchStock.objects.filter(product_id=product_id, branch_id=branch_id)
        .only("stock")
        .first()
    )
    return int(row.stock) if row else 0


def annotate_branch_stock(queryset, branch_id: Optional[int]):
    """Annotate products with branch_stock for the given branch (0 if missing)."""
    if not branch_id:
        return queryset.annotate(branch_stock=Value(0, output_field=IntegerField()))

    stock_sq = ProductBranchStock.objects.filter(
        product_id=OuterRef("pk"),
        branch_id=branch_id,
    ).values("stock")[:1]

    return queryset.annotate(
        branch_stock=Coalesce(
            Subquery(stock_sq, output_field=IntegerField()),
            Value(0),
            output_field=IntegerField(),
        )
    )


def set_product_branch_stock(product_id: int, branch_id: int, stock: int) -> ProductBranchStock:
    obj, _ = ProductBranchStock.objects.update_or_create(
        product_id=product_id,
        branch_id=branch_id,
        defaults={"stock": max(0, int(stock))},
    )
    return obj


def lock_branch_stock(product_id: int, branch_id: int) -> ProductBranchStock:
    """Select-for-update get_or_create of a ProductBranchStock row."""
    obj, _ = ProductBranchStock.objects.select_for_update().get_or_create(
        product_id=product_id,
        branch_id=branch_id,
        defaults={"stock": 0},
    )
    return obj


def deduct_branch_stock(
    product_id: int,
    branch_id: Optional[int],
    qty: int,
    product_name: str = "product",
) -> None:
    """Atomically deduct qty from branch stock. Raises ValueError if insufficient."""
    if qty <= 0:
        return
    if not branch_id:
        raise ValueError(
            f"Cannot deduct stock for '{product_name}': no branch assigned."
        )
    row = lock_branch_stock(product_id, branch_id)
    if row.stock < qty:
        raise ValueError(
            f"Insufficient stock for '{product_name}'. "
            f"Available: {row.stock}, requested: {qty}."
        )
    row.stock = row.stock - qty
    row.save(update_fields=["stock", "updated_at"])


def restore_branch_stock(
    product_id: int,
    branch_id: Optional[int],
    qty: int,
) -> None:
    """Atomically restore qty to branch stock. No-op if branch missing or qty <= 0."""
    if qty <= 0 or not branch_id:
        return
    row = lock_branch_stock(product_id, branch_id)
    row.stock = row.stock + qty
    row.save(update_fields=["stock", "updated_at"])
