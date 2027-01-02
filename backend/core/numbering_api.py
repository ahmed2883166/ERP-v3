"""آخر تاريخ مُرقَّم لكل نوع مستند — لتنبيه الشاشة قبل الحفظ.

حارس ترتيب التواريخ في ``core.numbering.assert_not_before_last_numbered``
يرفض الترحيل بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه. الرفض بعد
المحاولة يخلّي المستخدم يكتب المستند كله ثم يُرفض، فالشاشة تحتاج الجواب
قبل الحفظ: «أقدم تاريخ مسموح». هذا العرض قراءة فقط ويكرّر نفس استعلام
الحارس ونفس شرط «مُرقَّم» (رقم غير فارغ، ومستند خارج المسودة حيث ينطبق).
"""

from django.db.models import Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .permissions import company_from_request


def _spec(kind):
    """(model, date_field, label, extra_filter) لكل نوع؛ None لنوع غير معروف."""
    if kind == "customer_receipt":
        from retail.models import CustomerReceipt

        return CustomerReceipt, "receipt_date", "سند القبض", None
    if kind == "supplier_payment":
        from purchasing.models import SupplierPayment

        return SupplierPayment, "payment_date", "دفعة المورّد", None
    if kind == "sales_invoice":
        from retail.models import SalesInvoice

        return (
            SalesInvoice,
            "invoice_date",
            "فاتورة البيع",
            ~Q(
                status__in=[
                    SalesInvoice.Status.DRAFT,
                    SalesInvoice.Status.PENDING_APPROVAL,
                    SalesInvoice.Status.APPROVED,
                    SalesInvoice.Status.REJECTED,
                    SalesInvoice.Status.CANCELLED,
                ]
            ),
        )
    return None


class LastNumberedDateView(APIView):
    """GET /api/core/last-numbered-date/?kind=… — أقدم تاريخ مسموح للترحيل."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        kind = (request.query_params.get("kind") or "").strip()
        spec = _spec(kind)
        company = company_from_request(request)
        if spec is None or company is None:
            return Response({"kind": kind, "last_date": None, "label": ""})
        model, date_field, label, extra_filter = spec
        qs = model.objects.filter(company=company).exclude(number="").exclude(**{f"{date_field}__isnull": True})
        if extra_filter is not None:
            qs = qs.filter(extra_filter)
        last = qs.order_by(f"-{date_field}").values_list(date_field, flat=True).first()
        return Response({"kind": kind, "last_date": last.isoformat() if last else None, "label": label})
