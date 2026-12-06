"""
Resolve effective branch scope for API requests.

- ``superadmin`` (and Django ``is_superuser``) may view all branches or
  override via ``X-Branch-ID`` / ``?branch=``.
- Staff with multiple assigned branches may switch among those branches only
  (same header/query); they cannot view company-wide "all".
- Everyone else is locked to their primary / only accessible branch.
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
    """True when the user may view company-wide (all branches)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return getattr(user, "role", None) == "superadmin"


def get_accessible_branch_ids(user) -> list[int]:
    if not user or not getattr(user, "is_authenticated", False):
        return []
    getter = getattr(user, "get_accessible_branch_ids", None)
    if callable(getter):
        return list(getter())
    branch_id = getattr(user, "branch_id", None)
    return [branch_id] if branch_id else []


def can_select_branch(user) -> bool:
    """
    True when the client may send ``X-Branch-ID`` to pick a branch.

    Superadmins can pick any (or omit for all). Multi-branch staff may pick
    only among their assigned branches.
    """
    if can_override_branch(user):
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    switcher = getattr(user, "can_switch_branches", None)
    if callable(switcher):
        return bool(switcher())
    return len(get_accessible_branch_ids(user)) > 1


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


def _default_branch_id(user, accessible: list[int]) -> Optional[int]:
    if not accessible:
        return getattr(user, "branch_id", None) if user else None
    primary = getattr(user, "branch_id", None)
    if primary in accessible:
        return primary
    return accessible[0]


def resolve_request_branch_id(request) -> Optional[int]:
    """
    Effective branch for list/filter/create defaults.

    - Superadmin: header/query override, else ``None`` (all branches).
    - Multi-branch staff: header/query if in their access list, else primary.
    - Single-branch staff: their only accessible branch (client override ignored
      unless it matches that branch).
    """
    user = getattr(request, "user", None) if request is not None else None

    if can_override_branch(user):
        raw = _extract_override_raw(request)
        if raw is None:
            return None
        return _parse_branch_raw(raw)

    if user is None or not getattr(user, "is_authenticated", False):
        return None

    accessible = get_accessible_branch_ids(user)
    if len(accessible) > 1:
        raw = _extract_override_raw(request)
        if raw is not None:
            parsed = _parse_branch_raw(raw)
            if parsed is not None and parsed in accessible:
                return parsed
        return _default_branch_id(user, accessible)

    if len(accessible) == 1:
        return accessible[0]

    return getattr(user, "branch_id", None)


def resolve_request_branch(request):
    """Return the Branch instance for the effective branch id, or None."""
    from account.models import Branch

    branch_id = resolve_request_branch_id(request)
    if not branch_id:
        return None
    return Branch.objects.filter(pk=branch_id).first()
