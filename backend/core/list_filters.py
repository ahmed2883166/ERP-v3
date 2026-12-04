"""مساعدات مشتركة لفلترة قوائم الـ ViewSets (بحث الحالة + نطاق التاريخ).

الاستخدام في أي ViewSet:
    from rest_framework.filters import SearchFilter
    from core.list_filters import filter_by_status, filter_by_date_range

    class SalesInvoiceViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
        filter_backends = [SearchFilter]
        search_fields = ["number", "customer__name"]

        def get_queryset(self):
            qs = super().get_queryset()
            qs = filter_by_status(qs, self.request)          # ?status=POSTED
            qs = filter_by_date_range(qs, self.request, "date")  # ?date_from=&date_to=
            return qs

قيم التاريخ غير الصالحة تُتجاهل (لا تُرفَض القائمة كلها بسببها).
"""

from datetime import date


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        return None


def filter_by_status(qs, request, field="status"):
    """فلترة حسب ?status=VALUE على الحقل المحدد (افتراضيًا status)."""
    value = request.query_params.get("status")
    if value:
        return qs.filter(**{field: value})
    return qs


def filter_by_date_range(qs, request, field="date"):
    """فلترة حسب ?date_from=YYYY-MM-DD و ?date_to=YYYY-MM-DD على الحقل المحدد."""
    date_from = _parse_date(request.query_params.get("date_from"))
    date_to = _parse_date(request.query_params.get("date_to"))
    if date_from is not None:
        qs = qs.filter(**{f"{field}__gte": date_from})
    if date_to is not None:
        qs = qs.filter(**{f"{field}__lte": date_to})
    return qs
