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


def filter_overdue_unpaid(qs, request, *, allocation_related, allocation_scope, total_field="total"):
    """فلترة ?due=overdue — مرحّلة تجاوزت الاستحقاق وما زال عليها متبقٍّ.

    السداد يُقرأ من التخصيصات المخزَّنة (تخصيص إيصال العميل/دفعة المورد)
    بتجميع واحد — نفس تعريف بطاقة تنبيه لوحة التحكم، فلا يفتح الرابط
    قائمة بعدد مختلف عن عدد البطاقة.

    allocation_related: اسم العلاقة العكسية على الفاتورة (receipt_allocations /
    payment_allocations)، وallocation_scope: شرط اعتماد الإيصال/الدفعة.
    """
    if (request.query_params.get("due") or "").strip() != "overdue":
        return qs

    from django.db.models import DecimalField, F, Sum
    from django.db.models.functions import Coalesce

    from core.clock import today as clock_today

    money = DecimalField(max_digits=18, decimal_places=2)
    paid = Coalesce(
        Sum(f"{allocation_related}__amount", filter=allocation_scope),
        0,
        output_field=money,
    )
    return (
        qs.filter(status="POSTED", due_date__lt=clock_today())
        .annotate(_paid=paid)
        .filter(**{f"{total_field}__gt": F("_paid")})
    )
