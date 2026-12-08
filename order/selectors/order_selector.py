from django.db.models import Q

from account.models import User
from common.branch_scope import can_override_branch, is_admin_like
from order.models import Order


def get_customer_orders_queryset(customer_id: int):
    """
    Optimized queryset to retrieve all orders for a specific customer.
    Pre-fetches branch, user, created_by, assigned rider, offers, promo code,
    items with products, extras, nps transactions, and status history.
    Also includes any unlinked guest orders matching the customer's registered phone number.
    """
    customer = User.objects.filter(id=customer_id).first()
    if not customer:
        return Order.objects.none()

    q = Q(user_id=customer_id)
    if (
        customer.phone_number
        and customer.phone_number.strip()
        and customer.phone_number.strip() != "N/A"
    ):
        q |= Q(user__isnull=True, phone_number=customer.phone_number.strip())

    return (
        Order.objects
        .filter(q)
        .select_related(
            "branch",
            "user",
            "created_by",
            "assigned_to_rider",
            "offer",
            "promo_code",
        )
        .prefetch_related(
            "items__product",
            "items__selected_extras",
            "nps_transactions",
            "status_history__changed_by",
        )
        .order_by("-created_at")
    )


def get_order_by_id_with_relations(order_id: int):
    """
    Optimized selector to retrieve a single order by ID with all related objects
    (branch, user, created_by, assigned rider, offers, promo code, items with products,
    extras, nps transactions, and status history) to prevent N+1 queries.
    """
    return (
        Order.objects
        .select_related(
            "branch",
            "user",
            "created_by",
            "assigned_to_rider",
            "offer",
            "promo_code",
        )
        .prefetch_related(
            "items__product",
            "items__selected_extras",
            "nps_transactions",
            "status_history__changed_by",
        )
        .filter(id=order_id)
        .first()
    )


def get_order_by_number_with_relations(order_number: str):
    """
    Optimized selector to retrieve a single order by order_number with all related objects.
    """
    return (
        Order.objects
        .select_related(
            "branch",
            "user",
            "created_by",
            "assigned_to_rider",
            "offer",
            "promo_code",
        )
        .prefetch_related(
            "items__product",
            "items__selected_extras",
            "nps_transactions",
            "status_history__changed_by",
        )
        .filter(order_number=order_number)
        .first()
    )


_BRANCH_UNSET = object()


def get_orders_for_user_queryset(
    user, status_filter=None, branch_id=_BRANCH_UNSET
):
    """
    Optimized selector to retrieve orders tailored to the authenticated user's role and branch scope.

    Pass ``branch_id`` from ``resolve_request_branch_id(request)`` so superadmins
    can scope to one branch or see all (``None``). When omitted, falls back to
    ``user.branch_id``.

    Role-based scoping rules:
    - Rider / kitchen: unchanged role-specific rules (use user.branch_id for rider pickup).
    - Admin-like with a branch: that branch (+ admin-linked orders).
    - Superadmin / Django superuser with no branch: all orders.
    - Branch admin with no branch: orders linked to that admin only.
    """
    base_queryset = (
        Order.objects
        .select_related(
            "branch",
            "user",
            "created_by",
            "assigned_to_rider",
            "offer",
            "promo_code",
        )
        .prefetch_related(
            "items__product",
            "items__selected_extras",
            "nps_transactions",
            "status_history__changed_by",
        )
        .order_by("-created_at")
    )

    if not (user and user.is_authenticated):
        return base_queryset.none()

    admin_like = is_admin_like(user)
    company_wide = can_override_branch(user)
    user_role = getattr(user, "role", None)
    user_branch_id = getattr(user, "branch_id", None)

    if branch_id is _BRANCH_UNSET:
        effective_branch_id = user_branch_id
    else:
        effective_branch_id = branch_id

    # ── Rider-specific scoping ────────────────────────────────────────────────
    if user_role == "rider":
        # Pool statuses riders can claim (self-assign) from their branch.
        pickup_pool_statuses = {
            Order.OrderStatus.READY_FOR_PICKUP,
            Order.OrderStatus.CONFIRMED,
        }
        cleaned_status = (
            str(status_filter).strip().upper() if status_filter else None
        )
        rider_branch = effective_branch_id or user_branch_id

        if cleaned_status in pickup_pool_statuses:
            qs = base_queryset.filter(status=cleaned_status)
            if rider_branch:
                qs = qs.filter(branch_id=rider_branch)
            # Available to claim, or already assigned to this rider.
            return qs.filter(
                Q(assigned_to_rider__isnull=True) | Q(assigned_to_rider=user)
            )

        return base_queryset.filter(assigned_to_rider=user)

    # ── Kitchen-specific scoping ──────────────────────────────────────────────
    if user_role == "kitchen":
        return base_queryset.filter(
            only_save=False,
        )

    # ── Scoping for other roles with an effective branch ──────────────────────
    if effective_branch_id:
        if admin_like:
            # Superadmin viewing a selected branch: strict branch filter only.
            # (Do not OR created_by/user — that leaked other-branch orders.)
            if company_wide:
                return base_queryset.filter(branch_id=effective_branch_id)
            # Branch admin: own branch + orders linked to them
            return base_queryset.filter(
                Q(branch_id=effective_branch_id)
                | Q(created_by=user)
                | Q(user=user)
            )
        if user_role == "customer":
            return base_queryset.filter(user=user)
        return base_queryset.filter(branch_id=effective_branch_id)

    # ── No effective branch ───────────────────────────────────────────────────
    if company_wide:
        return base_queryset

    if admin_like:
        return base_queryset.filter(Q(created_by=user) | Q(user=user))

    return base_queryset.filter(user=user)
