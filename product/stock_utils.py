"""Helpers for resolving and mutating branch-scoped product stock."""

from __future__ import annotations

from typing import Optional

from django.db.models import IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from product.models import ProductBranchStock


def resolve_inventory_branch_id(branch_id: Optional[int]) -> Optional[int]:
    """
    Map an operational branch to the branch that owns its product stock.

    If Branch.inventory_branch is set (e.g. Juneli → Sankhamul), stock
    reads/writes/deductions use the inventory branch. Otherwise returns
    the same branch_id.
    """
    if not branch_id:
        return None

    from account.models import Branch

    current_id = int(branch_id)
    seen = set()
    for _ in range(5):
        if current_id in seen:
            break
        seen.add(current_id)
        linked_id = (
            Branch.objects.filter(pk=current_id)
            .values_list("inventory_branch_id", flat=True)
            .first()
        )
        # Branch missing
        if linked_id is None and not Branch.objects.filter(pk=current_id).exists():
            return int(branch_id)
        if not linked_id:
            return current_id
        current_id = int(linked_id)
    return current_id


def resolve_stock_branch_id(request) -> Optional[int]:
    """
    Resolve which branch's stock to use:
    1. ?branch=<id> query param if valid
    2. else authenticated user's branch_id
    3. else None

    Result is then mapped through inventory_branch sharing.
    """
    if request is None:
        return None

    raw = None
    query_params = getattr(request, "query_params", None)
    if query_params is not None:
        raw = query_params.get("branch")
    elif hasattr(request, "GET"):
        raw = request.GET.get("branch")

    branch_id = None
    if raw not in (None, ""):
        try:
            branch_id = int(raw)
        except (TypeError, ValueError):
            pass

    if branch_id is None:
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            branch_id = getattr(user, "branch_id", None)

    return resolve_inventory_branch_id(branch_id)


def get_product_stock_for_branch(product_id: int, branch_id: Optional[int]) -> int:
    stock_branch_id = resolve_inventory_branch_id(branch_id)
    if not stock_branch_id:
        return 0
    row = (
        ProductBranchStock.objects.filter(
            product_id=product_id, branch_id=stock_branch_id
        )
        .only("stock")
        .first()
    )
    return int(row.stock) if row else 0


def annotate_branch_stock(queryset, branch_id: Optional[int]):
    """Annotate products with branch_stock for the given branch (0 if missing)."""
    stock_branch_id = resolve_inventory_branch_id(branch_id)
    if not stock_branch_id:
        return queryset.annotate(branch_stock=Value(0, output_field=IntegerField()))

    stock_sq = ProductBranchStock.objects.filter(
        product_id=OuterRef("pk"),
        branch_id=stock_branch_id,
    ).values("stock")[:1]

    return queryset.annotate(
        branch_stock=Coalesce(
            Subquery(stock_sq, output_field=IntegerField()),
            Value(0),
            output_field=IntegerField(),
        )
    )


def set_product_branch_stock(
    product_id: int, branch_id: int, stock: int
) -> ProductBranchStock:
    stock_branch_id = resolve_inventory_branch_id(branch_id) or branch_id
    obj, _ = ProductBranchStock.objects.update_or_create(
        product_id=product_id,
        branch_id=stock_branch_id,
        defaults={"stock": max(0, int(stock))},
    )
    return obj


def lock_branch_stock(product_id: int, branch_id: int) -> ProductBranchStock:
    """Select-for-update get_or_create of a ProductBranchStock row."""
    stock_branch_id = resolve_inventory_branch_id(branch_id) or branch_id
    obj, _ = ProductBranchStock.objects.select_for_update().get_or_create(
        product_id=product_id,
        branch_id=stock_branch_id,
        defaults={"stock": 0},
    )
    return obj


def deduct_branch_stock(
    product_id: int,
    branch_id: Optional[int],
    qty: int,
    product_name: str = "product",
) -> None:
    """Atomically deduct qty from shared/inventory branch stock. Raises ValueError if insufficient."""
    if qty <= 0:
        return
    stock_branch_id = resolve_inventory_branch_id(branch_id)
    if not stock_branch_id:
        raise ValueError(
            f"Cannot deduct stock for '{product_name}': no branch assigned."
        )
    row = lock_branch_stock(product_id, stock_branch_id)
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
    """Atomically restore qty to shared/inventory branch stock. No-op if branch missing or qty <= 0."""
    if qty <= 0:
        return
    stock_branch_id = resolve_inventory_branch_id(branch_id)
    if not stock_branch_id:
        return
    row = lock_branch_stock(product_id, stock_branch_id)
    row.stock = row.stock + qty
    row.save(update_fields=["stock", "updated_at"])
