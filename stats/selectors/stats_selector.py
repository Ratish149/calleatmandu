from datetime import datetime, time, timedelta
from typing import Any, Dict, Optional, Tuple, Union

from django.db.models import ExpressionWrapper, F, FloatField, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from order.models import Order, OrderItem


def _parse_date(value: Optional[Union[datetime, str]]):
    """Parse YYYY-MM-DD string or date/datetime into a date, else None."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return datetime.strptime(value.strip(), "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return None
    if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
        return value.date() if isinstance(value, datetime) else value
    return None


def get_night_service_shift_range(
    target_date: Optional[Union[datetime, str]] = None,
) -> Tuple[datetime, datetime]:
    """
    Returns (start_dt, end_dt) for the night service shift:
    Starts at 6:00 PM (18:00:00) and ends at 4:00 AM (04:00:00) the following morning
    in the application's timezone (Asia/Kathmandu).

    - If `target_date` is explicitly provided (date object or 'YYYY-MM-DD' string):
      The shift runs from target_date at 18:00:00 to (target_date + 1 day) at 04:00:00.
    - If `target_date` is not provided (None):
      The operating day rolls over at 6:00 PM (18:00:00) when the night service opens.
      - Before 6:00 PM (including afternoon, morning, and late night before 04:00 AM):
        The shift represents the service that started yesterday at 18:00:00 and ended
        today at 04:00:00, ensuring afternoon/daytime views do not show 0 orders.
      - From 6:00 PM onwards:
        The new night service shift begins today at 18:00:00 and runs until tomorrow at 04:00:00.
    """
    tz = timezone.get_current_timezone()
    now_local = timezone.localtime(timezone.now(), tz)

    parsed_date = _parse_date(target_date)

    if parsed_date:
        shift_date = parsed_date
    else:
        # Rollover happens at 18:00 (6:00 PM).
        # Before 18:00 (afternoon, morning, or early hours), show the shift that started yesterday at 18:00.
        if now_local.time() < time(18, 0, 0):
            shift_date = now_local.date() - timedelta(days=1)
        else:
            shift_date = now_local.date()

    start_naive = datetime.combine(shift_date, time(18, 0, 0))
    end_naive = datetime.combine(shift_date + timedelta(days=1), time(4, 0, 0))

    start_dt = timezone.make_aware(start_naive, tz)
    end_dt = timezone.make_aware(end_naive, tz)

    return start_dt, end_dt


def resolve_stats_date_range(
    start_date: Optional[Union[datetime, str]] = None,
    end_date: Optional[Union[datetime, str]] = None,
):
    """
    Resolve start/end dates for dashboard stats.
    Defaults to the current calendar month (1st → today) when neither is provided.
    """
    today = timezone.localtime(timezone.now()).date()
    parsed_start = _parse_date(start_date)
    parsed_end = _parse_date(end_date)

    if parsed_start is None and parsed_end is None:
        parsed_start = today.replace(day=1)
        parsed_end = today
    elif parsed_start is None:
        parsed_start = parsed_end.replace(day=1) if parsed_end else today.replace(day=1)
    elif parsed_end is None:
        parsed_end = today

    if parsed_start > parsed_end:
        parsed_start, parsed_end = parsed_end, parsed_start

    return parsed_start, parsed_end


def get_dashboard_stats(
    branch_id: Optional[int] = None,
    target_date: Optional[Union[datetime, str]] = None,
    start_date: Optional[Union[datetime, str]] = None,
    end_date: Optional[Union[datetime, str]] = None,
) -> Dict[str, Any]:
    """
    Selector to aggregate dashboard statistics:
    - total_orders_today: Count of orders created during the night service shift (6:00 PM to 4:00 AM next day).
      In daytime / afternoon, reflects the night service that started yesterday at 18:00.
    - total_revenue_today: Sum of revenue from non-cancelled orders created during the night service shift.
    - total_revenue / total_profit / total_orders: scoped to start_date–end_date (defaults to current month).
    - shift_start / shift_end: night service shift window used for "today" metrics.
    - start_date / end_date: the applied range for the totals.
    """
    start_dt, end_dt = get_night_service_shift_range(target_date=target_date)
    range_start, range_end = resolve_stats_date_range(
        start_date=start_date, end_date=end_date
    )

    order_qs = Order.objects.filter(only_save=False)
    if branch_id:
        order_qs = order_qs.filter(branch_id=branch_id)

    today_orders_qs = order_qs.filter(created_at__gte=start_dt, created_at__lte=end_dt)
    total_orders_today = today_orders_qs.count()

    today_revenue_aggregate = today_orders_qs.exclude(
        status=Order.OrderStatus.CANCELLED
    ).aggregate(total=Sum("total_amount"))
    total_revenue_today = round(float(today_revenue_aggregate["total"] or 0.0), 2)

    range_qs = order_qs.filter(
        created_at__date__gte=range_start,
        created_at__date__lte=range_end,
    )

    revenue_aggregate = range_qs.exclude(status=Order.OrderStatus.CANCELLED).aggregate(
        total=Sum("total_amount")
    )
    total_revenue = round(float(revenue_aggregate["total"] or 0.0), 2)

    cost_expr = ExpressionWrapper(
        F("quantity") * Coalesce(F("product__cost_price"), 0.0),
        output_field=FloatField(),
    )
    cost_aggregate = OrderItem.objects.filter(
        order__in=range_qs.exclude(status=Order.OrderStatus.CANCELLED)
    ).aggregate(total_cost=Coalesce(Sum(cost_expr), 0.0))
    total_cost = round(float(cost_aggregate["total_cost"] or 0.0), 2)
    total_profit = round(total_revenue - total_cost, 2)

    total_orders = range_qs.count()

    return {
        "total_orders_today": total_orders_today,
        "total_revenue_today": total_revenue_today,
        "total_revenue": total_revenue,
        "total_profit": total_profit,
        "total_orders": total_orders,
        "shift_start": start_dt,
        "shift_end": end_dt,
        "start_date": range_start.isoformat(),
        "end_date": range_end.isoformat(),
    }
