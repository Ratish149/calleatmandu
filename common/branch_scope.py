"""
Resolve effective branch scope for API requests.

Normal staff/admins are locked to ``user.branch_id``.
``superadmin`` (and Django ``is_superuser``) may override via:
  - ``X-Branch-ID`` header, or
  - ``?branch=`` / ``?branch_id=`` query param

Omitting the override (or sending ``all``) means company-wide / all branches.
"""

from __future__ import annotations

from typing import Optional

ADMIN_LIKE_ROLES = frozenset({"admin", "superadmin"})


def is_admin_like(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return getattr(user, "role", None) in ADMIN_LIKE_ROLES


def can_override_branch(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return getattr(user, "role", None) == "superadmin"


def _parse_branch_raw(raw) -> Optional[int]:
    if raw in (None, "", "all", "All", "ALL"):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _extract_override_raw(request) -> Optional[object]:
    if request is None:
        return None

    headers = getattr(request, "headers", None)
    if headers is not None:
        header_val = headers.get("X-Branch-ID")
        if header_val not in (None, ""):
            return header_val

    query_params = getattr(request, "query_params", None)
    if query_params is not None:
        for key in ("branch", "branch_id"):
            val = query_params.get(key)
            if val not in (None, ""):
                return val
    elif hasattr(request, "GET"):
        for key in ("branch", "branch_id"):
            val = request.GET.get(key)
            if val not in (None, ""):
                return val

    return None


def resolve_request_branch_id(request) -> Optional[int]:
    """
    Effective branch for list/filter/create defaults.

    - Privileged users: header/query override, else ``None`` (all branches).
    - Everyone else: always ``user.branch_id`` (client override ignored).
    """
    user = getattr(request, "user", None) if request is not None else None

    if can_override_branch(user):
        raw = _extract_override_raw(request)
        if raw is None:
            return None
        return _parse_branch_raw(raw)

    if user is not None and getattr(user, "is_authenticated", False):
        return getattr(user, "branch_id", None)
    return None


def resolve_request_branch(request):
    """Return the Branch instance for the effective branch id, or None."""
    from account.models import Branch

    branch_id = resolve_request_branch_id(request)
    if not branch_id:
        return None
    return Branch.objects.filter(pk=branch_id).first()
