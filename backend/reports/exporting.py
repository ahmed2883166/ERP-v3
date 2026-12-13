"""وصل التصدير بالواجهات: الترويسة من الطلب، واختيار التقرير، وردّ الملف.

التصدير يمرّ من نفس دالة العرض التي تعرض التقرير على الشاشة (`?export=xlsx`
أو `?export=csv` على المسار نفسه)، فيأخذ نفس الفلاتر ونفس نطاق الفرع ونفس
الصلاحية التي تحكم العرض — لا مسار تصدير موازٍ يمكن أن يتساهل في شيء.
"""

from __future__ import annotations

import datetime

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from core.permissions import company_from_request

from .export_engine import Header, render_csv, render_xlsx
from .export_specs import build_document

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_CONTENT_TYPE = "text/csv; charset=utf-8"
EXPORT_FORMATS = {"xlsx": XLSX_CONTENT_TYPE, "csv": CSV_CONTENT_TYPE}
EXPORT_PARAM = "export"

# الفلاتر الظاهرة في الترويسة. المعرّفات الرقمية (شريك/حساب/مركز تكلفة)
# لا تُعرض هنا لأن رقمها لا يعني شيئًا للقارئ — أسماءها تظهر في سطور
# الملخص داخل الملف نفسه.
FILTER_LABELS = (
    ("date_from", "من تاريخ"),
    ("date_to", "إلى تاريخ"),
    ("as_of", "في تاريخ"),
    ("report_date", "تاريخ التقرير"),
    ("compare_year", "سنة المقارنة"),
    ("group", "تجميع الفترة"),
    ("month", "الشهر"),
    ("fiscal_year", "السنة المالية"),
    ("limit", "الحد الأقصى"),
)


def requested_format(request):
    """صيغة التصدير المطلوبة (xlsx/csv) أو None إن لم يُطلب تصدير."""
    params = getattr(request, "query_params", None)
    if params is None:
        params = getattr(request, "GET", {})
    raw = params.get(EXPORT_PARAM)
    if raw is None:
        return None
    return str(raw).strip().lower()


def _dmy(value) -> str:
    """تاريخ التقرير في الترويسة بصيغة الشاشة dd/mm/yyyy (لا ISO)."""
    if not value:
        return ""
    try:
        return datetime.date.fromisoformat(str(value)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return str(value)


def period_label(payload) -> str:
    """وصف فترة التقرير من نتيجته نفسها (لا من الطلب) — كما تعرضها الشاشة."""
    if not isinstance(payload, dict):
        return ""
    date_from = _dmy(payload.get("date_from"))
    date_to = _dmy(payload.get("date_to"))
    as_of = _dmy(payload.get("as_of"))
    if date_from and date_to:
        label = f"من {date_from} إلى {date_to}"
    elif date_to:
        label = f"حتى {date_to}"
    elif as_of:
        label = f"في {as_of}"
    else:
        label = ""
    compare_year = payload.get("compare_year")
    if compare_year:
        label = f"{label} — مقارنة بسنة {compare_year}" if label else f"مقارنة بسنة {compare_year}"
    return label


def filter_rows(request):
    """سطور الفلاتر المطلوبة فعلًا (المُمرَّرة في الطلب) بعناوين عربية."""
    params = getattr(request, "query_params", None)
    if params is None:
        params = getattr(request, "GET", {})
    rows = []
    for key, label in FILTER_LABELS:
        value = params.get(key)
        if value in (None, ""):
            continue
        rows.append((label, str(value)))
    return rows


def build_header(request, company, branch) -> Header:
    """ترويسة الملف: الشركة والفرع والعملة ومَن أعدّه ومتى."""
    user = getattr(request, "user", None)
    exported_by = ""
    if user is not None and getattr(user, "is_authenticated", False):
        exported_by = (user.get_full_name() or "").strip() or getattr(user, "username", "") or ""
    currency = getattr(getattr(company, "currency", None), "code", "") or ""
    return Header(
        company_name=company.name,
        branch_name=getattr(branch, "name", None) or "كل الفروع",
        currency=currency,
        exported_by=exported_by,
        exported_at=timezone.localtime(),
        company_tax_number=getattr(company, "tax_number", "") or "",
    )


def file_response(request, document, key, *, company=None, branch=None):
    """ملف تصدير من مستند جاهز — مشترك بين التقارير وقوائم الفواتير."""
    fmt = requested_format(request)
    if fmt is None:
        return None
    if fmt not in EXPORT_FORMATS:
        return Response(
            {"detail": "صيغة التصدير غير مدعومة — المتاح xlsx أو csv."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    company = company if company is not None else company_from_request(request)
    if company is None:
        return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
    if not document.filters:
        document.filters = filter_rows(request)
    header = build_header(request, company, branch)
    body = render_xlsx(document, header) if fmt == "xlsx" else render_csv(document, header)
    response = HttpResponse(body, content_type=EXPORT_FORMATS[fmt])
    filename = f"{key}-{timezone.localdate().isoformat()}.{fmt}"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Report-Export"] = key
    return response


def export_response(request, payload, key, *, company=None, branch=None):
    """ردّ ملف التصدير إن طُلب، وإلا None ليكمل العرض العادي.

    branch: النطاق الذي استخدمه العرض نفسه — لا يُعاد حسابه هنا حتى لا
    يختلف نطاق الملف عن نطاق الشاشة.
    """
    fmt = requested_format(request)
    if fmt is None:
        return None
    if fmt not in EXPORT_FORMATS:
        return Response(
            {"detail": "صيغة التصدير غير مدعومة — المتاح xlsx أو csv."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    company = company if company is not None else company_from_request(request)
    if company is None:
        return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
    document = build_document(key, payload)
    if not document.period:
        document.period = period_label(payload)
    if not document.filters:
        document.filters = filter_rows(request)
    header = build_header(request, company, branch)
    body = render_xlsx(document, header) if fmt == "xlsx" else render_csv(document, header)
    response = HttpResponse(body, content_type=EXPORT_FORMATS[fmt])
    filename = f"{key}-{timezone.localdate().isoformat()}.{fmt}"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Report-Export"] = key
    return response
