from typing import Any, Optional

from django.db.models import QuerySet
from rest_framework import serializers

from common.branch_scope import can_override_branch, get_accessible_branch_ids

from ..models import NPSConfig, NPSTransaction


def get_nps_config(
    branch_id: Optional[int] = None,
    raise_exception: bool = True,
) -> Optional[NPSConfig]:
    """
    Retrieves the active NPSConfig for a specific branch (with global fallback
    when no branch-specific config exists).

    If raise_exception=True:
    - Raises serializers.ValidationError if configuration is missing or inactive.

    If raise_exception=False:
    - Returns active NPSConfig or None.
    """
    base_qs = NPSConfig.objects.select_related("branch")

    if branch_id is not None:
        config = base_qs.filter(branch_id=branch_id).first()
        if config is None:
            config = base_qs.filter(branch__isnull=True).first()
    else:
        config = base_qs.filter(branch__isnull=True).first() or base_qs.first()

    if not config:
        if raise_exception:
            raise serializers.ValidationError("NPS payment system is not configured.")
        return None

    if not config.is_enabled:
        if raise_exception:
            raise serializers.ValidationError("NPS payment system is disabled.")
        return None

    return config


def get_nps_configs_queryset(
    user: Optional[Any] = None,
    branch_id: Optional[int] = None,
) -> QuerySet[NPSConfig]:
    """
    Returns branch-scoped NPSConfig queryset for management APIs.
    """
    queryset = NPSConfig.objects.select_related("branch").all()

    if branch_id is not None:
        return queryset.filter(branch_id=branch_id)

    if user is not None and not can_override_branch(user):
        accessible = get_accessible_branch_ids(user)
        if accessible:
            return queryset.filter(branch_id__in=accessible)
        return queryset.none()

    return queryset


def get_nps_transactions_queryset(
    user: Optional[Any] = None,
    branch_id: Optional[int] = None,
) -> QuerySet[NPSTransaction]:
    """
    Returns branch-scoped NPSTransaction queryset (via linked order.branch).
    """
    queryset = NPSTransaction.objects.select_related("order", "order__branch").all()

    if branch_id is not None:
        return queryset.filter(order__branch_id=branch_id)

    if user is not None and not can_override_branch(user):
        accessible = get_accessible_branch_ids(user)
        if accessible:
            return queryset.filter(order__branch_id__in=accessible)
        return queryset.none()

    return queryset

