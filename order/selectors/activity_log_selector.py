from typing import Optional

from django.db.models import Q, QuerySet

from order.models import ActivityLog


def get_activity_logs_queryset(
    branch_id: Optional[int] = None,
) -> QuerySet[ActivityLog]:
    """
    Optimized base queryset to retrieve activity logs.
    Pre-fetches user and order to eliminate N+1 queries.
    When branch_id is provided, only returns logs for that branch:
    - order-linked logs filtered by order.branch
    - non-order logs filtered by acting user's branch
    """
    qs = (
        ActivityLog.objects.select_related("user", "order", "order__branch")
        .order_by("-created_at", "-id")
    )
    if branch_id:
        qs = qs.filter(
            Q(order__branch_id=branch_id)
            | Q(order__isnull=True, user__branch_id=branch_id)
        )
    return qs


def get_order_activity_logs_queryset(
    order_identifier: str,
    branch_id: Optional[int] = None,
) -> QuerySet[ActivityLog]:
    """
    Retrieves all activity logs associated with a specific order (by ID or order_number).
    Optionally scoped to the given branch.
    """
    qs = get_activity_logs_queryset(branch_id=branch_id)
    if order_identifier.isdigit():
        return qs.filter(order_id=int(order_identifier))
    return qs.filter(order__order_number__iexact=order_identifier)


def get_entity_activity_logs_queryset(
    entity_type: str,
    record_id: Optional[str] = None,
    branch_id: Optional[int] = None,
) -> QuerySet[ActivityLog]:
    """
    Retrieves activity logs filtered by entity type (and optionally record ID).
    """
    qs = get_activity_logs_queryset(branch_id=branch_id).filter(entity_type=entity_type)
    if record_id:
        qs = qs.filter(record_id=str(record_id))
    return qs
