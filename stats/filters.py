from datetime import timedelta

import django_filters
from django.utils import timezone

from order.models import Order


class SalesStatsFilter(django_filters.FilterSet):
    period = django_filters.ChoiceFilter(
        choices=[
            ("daily", "Current Month Daily"),
            ("weekly", "Weekly (Last 12 Weeks)"),
            ("monthly", "Monthly (Last 12 Months)"),
        ],
        method="filter_by_period",
        help_text=(
            "Preset period filter: 'daily' (current month), 'weekly' (last 12 weeks), "
            "'monthly' (last 12 months). Ignored for date filtering when start_date/end_date are set."
        ),
    )
    start_date = django_filters.DateFilter(
        field_name="created_at__date",
        lookup_expr="gte",
        help_text="Filter sales starting from date (YYYY-MM-DD).",
    )
    end_date = django_filters.DateFilter(
        field_name="created_at__date",
        lookup_expr="lte",
        help_text="Filter sales up to date (YYYY-MM-DD).",
    )

    class Meta:
        model = Order
        fields = ["period", "start_date", "end_date"]

    def filter_by_period(self, queryset, name, value):
        # Custom date range wins — period is only used for aggregation grouping.
        if self.data.get("start_date") or self.data.get("end_date"):
            return queryset

        today = timezone.localtime(timezone.now()).date()
        if value == "daily":
            start = today.replace(day=1)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        elif value == "weekly":
            start = today - timedelta(weeks=12)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        elif value == "monthly":
            start = today - timedelta(days=365)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        return queryset

    @property
    def qs(self):
        parent_qs = super().qs
        data = self.data
        # Default to last 12 months when no explicit period or date filter is supplied
        if (
            not data.get("period")
            and not data.get("start_date")
            and not data.get("end_date")
        ):
            today = timezone.localtime(timezone.now()).date()
            start = today - timedelta(days=365)
            return parent_qs.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        return parent_qs


class PeakHoursFilter(SalesStatsFilter):
    """
    Filter for Peak Order Hours API.
    Defaults to the current calendar month if no filter parameter is passed.
    """

    def filter_by_period(self, queryset, name, value):
        # Custom date range wins — period is only a preset window for peak hours.
        if self.data.get("start_date") or self.data.get("end_date"):
            return queryset

        today = timezone.localtime(timezone.now()).date()
        if value == "daily":
            start = today.replace(day=1)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        elif value == "weekly":
            start = today - timedelta(days=6)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        elif value == "monthly":
            start = today - timedelta(days=29)
            return queryset.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        return queryset

    @property
    def qs(self):
        parent_qs = super(SalesStatsFilter, self).qs
        data = self.data
        # Default to current calendar month if no explicit filter parameters are supplied
        if (
            not data.get("period")
            and not data.get("start_date")
            and not data.get("end_date")
        ):
            today = timezone.localtime(timezone.now()).date()
            start = today.replace(day=1)
            return parent_qs.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        return parent_qs


class RevenueBreakdownFilter(django_filters.FilterSet):
    """
    FilterSet for Revenue Breakdown API:
    Allows filtering by start_date and end_date only.
    Defaults to the current calendar month when neither is provided.
    """

    start_date = django_filters.DateFilter(
        field_name="created_at__date",
        lookup_expr="gte",
        help_text="Filter sales starting from date (YYYY-MM-DD).",
    )
    end_date = django_filters.DateFilter(
        field_name="created_at__date",
        lookup_expr="lte",
        help_text="Filter sales up to date (YYYY-MM-DD).",
    )

    class Meta:
        model = Order
        fields = ["start_date", "end_date"]

    @property
    def qs(self):
        parent_qs = super().qs
        data = self.data
        if not data.get("start_date") and not data.get("end_date"):
            today = timezone.localtime(timezone.now()).date()
            start = today.replace(day=1)
            return parent_qs.filter(
                created_at__date__gte=start, created_at__date__lte=today
            )
        return parent_qs
