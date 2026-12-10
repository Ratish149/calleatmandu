from django.db.models import Q
from django_filters import rest_framework as django_filters

from .models import NPSConfig, NPSTransaction


class NPSConfigFilterSet(django_filters.FilterSet):
    branch = django_filters.NumberFilter(field_name="branch_id")
    is_sandbox = django_filters.BooleanFilter()
    is_enabled = django_filters.BooleanFilter()
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = NPSConfig
        fields = ["branch", "is_sandbox", "is_enabled", "search"]

    def filter_search(self, queryset, name, value):
        if not value:
            return queryset
        term = str(value).strip()
        return queryset.filter(
            Q(merchant_name__icontains=term)
            | Q(merchant_id__icontains=term)
            | Q(branch__name__icontains=term)
        )


class NPSTransactionFilterSet(django_filters.FilterSet):
    merchant_txn_id = django_filters.CharFilter(lookup_expr="icontains")
    status = django_filters.CharFilter(lookup_expr="iexact")
    branch = django_filters.NumberFilter(field_name="order__branch_id")
    start_date = django_filters.DateTimeFilter(
        field_name="created_at", lookup_expr="gte"
    )
    end_date = django_filters.DateTimeFilter(field_name="created_at", lookup_expr="lte")

    class Meta:
        model = NPSTransaction
        fields = ["merchant_txn_id", "status", "branch", "start_date", "end_date"]
