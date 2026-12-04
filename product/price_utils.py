"""Helpers for resolving and mutating optional per-branch product prices."""

from __future__ import annotations

from typing import Optional

from django.db.models import FloatField, OuterRef, Subquery, Value

from product.models import ProductBranchPrice


def resolve_price_branch_id(request) -> Optional[int]:
    """
    Branch used for storefront price resolution.

    Accepts ``?branch=`` / ``?branch_id=`` for any caller (anonymous customers),
    then falls back to authenticated branch scope.
    """
    if request is None:
        return None

    query_params = getattr(request, "query_params", None)
    raw = None
    if query_params is not None:
        for key in ("branch", "branch_id"):
            val = query_params.get(key)
            if val not in (None, ""):
                raw = val
                break
    elif hasattr(request, "GET"):
        for key in ("branch", "branch_id"):
            val = request.GET.get(key)
            if val not in (None, ""):
                raw = val
                break

    if raw not in (None, "", "all", "All", "ALL"):
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass

    from common.branch_scope import resolve_request_branch_id

    return resolve_request_branch_id(request)


def get_product_price_for_branch(product, branch_id: Optional[int]) -> float:
    """
    Return branch override price if set, otherwise the original Product.price.
    """
    base = float(getattr(product, "price", 0) or 0)
    if not branch_id:
        if hasattr(product, "branch_price") and product.branch_price is not None:
            return float(product.branch_price)
        return base

    if hasattr(product, "branch_price") and product.branch_price is not None:
        return float(product.branch_price)

    row = (
        ProductBranchPrice.objects.filter(
            product_id=getattr(product, "pk", product),
            branch_id=int(branch_id),
        )
        .only("price")
        .first()
    )
    return float(row.price) if row else base


def annotate_branch_price(queryset, branch_id: Optional[int]):
    """Annotate products with branch_price (NULL when no override / no branch)."""
    if not branch_id:
        return queryset.annotate(
            branch_price=Value(None, output_field=FloatField())
        )

    price_sq = ProductBranchPrice.objects.filter(
        product_id=OuterRef("pk"),
        branch_id=int(branch_id),
    ).values("price")[:1]

    return queryset.annotate(
        branch_price=Subquery(price_sq, output_field=FloatField())
    )


def set_product_branch_price(
    product_id: int, branch_id: int, price: float
) -> ProductBranchPrice:
    obj, _ = ProductBranchPrice.objects.update_or_create(
        product_id=product_id,
        branch_id=branch_id,
        defaults={"price": float(price)},
    )
    return obj


def delete_product_branch_price(product_id: int, branch_id: int) -> None:
    ProductBranchPrice.objects.filter(
        product_id=product_id, branch_id=branch_id
    ).delete()


def sync_product_branch_prices(
    product_id: int,
    branch_prices: list,
    *,
    allowed_branch_ids: Optional[set] = None,
) -> None:
    """
    Upsert/clear overrides from a list of ``{branch_id, price}`` dicts.

    - ``price`` null/empty → delete override (fall back to original)
    - ``price`` number → upsert override
    - If ``allowed_branch_ids`` is set, only those branches may be written
    """
    for entry in branch_prices or []:
        if not isinstance(entry, dict):
            continue
        raw_branch = entry.get("branch_id", entry.get("branch"))
        try:
            branch_id = int(raw_branch)
        except (TypeError, ValueError):
            continue

        if allowed_branch_ids is not None and branch_id not in allowed_branch_ids:
            continue

        raw_price = entry.get("price", ...)
        if raw_price is ...:
            continue
        if raw_price is None or raw_price == "":
            delete_product_branch_price(product_id, branch_id)
            continue
        try:
            price_val = float(raw_price)
        except (TypeError, ValueError):
            continue
        set_product_branch_price(product_id, branch_id, price_val)
