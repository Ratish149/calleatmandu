"""Helpers for resolving and mutating optional per-branch product take_order flags."""

from __future__ import annotations

from typing import Optional

from django.db.models import BooleanField, OuterRef, Subquery, Value

from product.models import ProductBranchTakeOrder
from product.price_utils import resolve_price_branch_id


def resolve_take_order_branch_id(request) -> Optional[int]:
    """
    Branch used for storefront/admin take_order resolution.

    Accepts ``?branch=`` / ``?branch_id=`` for any caller (anonymous customers),
    then falls back to authenticated branch scope (``X-Branch-ID`` or user.branch).
    """
    return resolve_price_branch_id(request)


def get_product_take_order_for_branch(product, branch_id: Optional[int]) -> bool:
    """
    Return branch override take_order if set, otherwise Product.take_order.
    """
    base = bool(getattr(product, "take_order", True))
    if hasattr(product, "branch_take_order") and product.branch_take_order is not None:
        return bool(product.branch_take_order)

    if not branch_id:
        return base

    row = (
        ProductBranchTakeOrder.objects.filter(
            product_id=getattr(product, "pk", product),
            branch_id=int(branch_id),
        )
        .only("take_order")
        .first()
    )
    return bool(row.take_order) if row is not None else base


def annotate_branch_take_order(queryset, branch_id: Optional[int]):
    """Annotate products with branch_take_order (NULL when no override / no branch)."""
    if not branch_id:
        return queryset.annotate(
            branch_take_order=Value(None, output_field=BooleanField())
        )

    take_order_sq = ProductBranchTakeOrder.objects.filter(
        product_id=OuterRef("pk"),
        branch_id=int(branch_id),
    ).values("take_order")[:1]

    return queryset.annotate(
        branch_take_order=Subquery(take_order_sq, output_field=BooleanField())
    )


def set_product_branch_take_order(
    product_id: int, branch_id: int, take_order: bool
) -> ProductBranchTakeOrder:
    obj, _ = ProductBranchTakeOrder.objects.update_or_create(
        product_id=product_id,
        branch_id=branch_id,
        defaults={"take_order": bool(take_order)},
    )
    return obj


def delete_product_branch_take_order(product_id: int, branch_id: int) -> None:
    ProductBranchTakeOrder.objects.filter(
        product_id=product_id, branch_id=branch_id
    ).delete()


def sync_product_branch_take_orders(
    product_id: int,
    branch_take_orders: list,
    *,
    allowed_branch_ids: Optional[set] = None,
) -> None:
    """
    Upsert/clear overrides from a list of ``{branch_id, take_order}`` dicts.

    - ``take_order`` null → delete override (fall back to Product.take_order)
    - ``take_order`` bool → upsert override
    - If ``allowed_branch_ids`` is set, only those branches may be written
    """
    for entry in branch_take_orders or []:
        if not isinstance(entry, dict):
            continue
        raw_branch = entry.get("branch_id", entry.get("branch"))
        try:
            branch_id = int(raw_branch)
        except (TypeError, ValueError):
            continue

        if allowed_branch_ids is not None and branch_id not in allowed_branch_ids:
            continue

        raw_val = entry.get("take_order", ...)
        if raw_val is ...:
            continue
        if raw_val is None or raw_val == "":
            delete_product_branch_take_order(product_id, branch_id)
            continue
        set_product_branch_take_order(product_id, branch_id, bool(raw_val))
