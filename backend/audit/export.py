"""تصدير سجل التدقيق إلى ملف (CSV/Excel) — نفس صفوف الشاشة ونفس فلاترها.

التصدير يقرأ من نفس `get_queryset` الذي يقرأ منه العرض، فالصلاحية ونطاق
الفرع والفلاتر واحدة، ولا مسار موازٍ يرى ما لا تراه الشاشة. والأعمدة هي
نفس أعمدة الشاشة: الجملة العربية كما تُقرأ، لا الأكواد الخام.
"""

from __future__ import annotations

import datetime

from django.http import HttpResponse
from django.utils import timezone

CSV_CONTENT_TYPE = "text/csv; charset=utf-8"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_FORMATS = ("csv", "xlsx")

# حد الصفوف في الملف: السجل ينمو بلا سقف، وتصدير مليون صف يُسقط الخادم.
MAX_EXPORT_ROWS = 20000


def requested_format(request) -> str | None:
    """صيغة التصدير المطلوبة (?export=csv|xlsx) أو None."""
    raw = request.query_params.get("export")
    if raw is None:
        return None
    value = str(raw).strip().lower()
    return value if value in EXPORT_FORMATS else None


def _when(value) -> str:
    """الوقت بصيغة الشاشة: dd/mm/yyyy hh:mm بالتوقيت المحلي."""
    if not isinstance(value, datetime.datetime):
        return str(value or "")
    return timezone.localtime(value).strftime("%d/%m/%Y %H:%M")


def _changes_text(changes) -> str:
    """تغييرات الحدث سطرًا واحدًا: «السعر: 100 ← 120؛ الكمية: 5 ← 8»."""
    parts = []
    for change in changes or []:
        label = change.get("label") or change.get("field") or ""
        parts.append(f"{label}: {change.get('old') or '—'} ← {change.get('new') or '—'}")
    return "؛ ".join(parts)


def build_document(rows, *, presentation, title, total=None, truncated_note=""):
    """مستند التصدير من صفوف السجل المعروضة."""
    from reports.export_engine import TEXT, Column, Document, Section

    columns = [
        Column("when", "الوقت", TEXT),
        Column("user", "المستخدم", TEXT),
        Column("module", "الموديول", TEXT),
        Column("action", "الحركة", TEXT),
        Column("document", "المستند", TEXT),
        Column("sentence", "الحدث", TEXT),
        Column("changes", "قبل/بعد", TEXT),
    ]
    data = []
    for entry in rows:
        item = presentation.get(entry.pk) or {}
        document = item.get("label") or ""
        resource = item.get("resource_label") or entry.resource_type
        data.append(
            {
                "when": _when(entry.created_at),
                "user": item.get("user_name") or "",
                "module": item.get("module_label") or "",
                "action": entry.get_action_display(),
                "document": f"{resource} {document}".strip(),
                "sentence": item.get("sentence") or "",
                "changes": _changes_text(item.get("changes")),
            }
        )
    notes = []
    if truncated_note:
        notes.append(truncated_note)
    elif total is not None:
        notes.append(f"عدد الأحداث في الملف: {len(data):,} من {total:,}.")
    return Document(title=title, sections=[Section(title="", columns=columns, rows=data)], notes=notes)


def export_response(
    request,
    rows,
    *,
    presentation,
    user,
    title="سجل التدقيق",
    branch_name="كل الفروع",
    total=None,
):
    """ردّ ملف CSV أو xlsx — أو None إن لم يُطلب تصدير."""
    fmt = requested_format(request)
    if fmt is None:
        return None
    from reports.export_engine import Header, render_csv, render_xlsx

    company = getattr(getattr(request, "user", None), "company", None)
    exported_by = ""
    if user is not None and getattr(user, "is_authenticated", False):
        exported_by = (user.get_full_name() or "").strip() or getattr(user, "username", "") or ""
    header = Header(
        company_name=getattr(company, "name", "") or "",
        branch_name=branch_name,
        currency=getattr(getattr(company, "currency", None), "code", "") or "",
        exported_by=exported_by,
        exported_at=timezone.localtime(),
        company_tax_number=getattr(company, "tax_number", "") or "",
    )
    note = ""
    if total is not None and total > len(rows):
        note = f"هذا الملف يحمل أول {len(rows):,} حدث من {total:,} — ضيّق الفترة أو الفلاتر لتصدير الباقي."
    document = build_document(rows, presentation=presentation, title=title, total=total, truncated_note=note)
    stamp = timezone.localtime().strftime("%Y-%m-%d")
    if fmt == "xlsx":
        payload = render_xlsx(document, header)
        content_type = XLSX_CONTENT_TYPE
    else:
        payload = render_csv(document, header)
        content_type = CSV_CONTENT_TYPE
    response = HttpResponse(payload, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="audit-log-{stamp}.{fmt}"'
    if total is not None:
        # العدد الكلي قبل السقف — لتقرأه الواجهة أو أي عميل آخر.
        response["X-Total-Count"] = str(total)
        response["Access-Control-Expose-Headers"] = "X-Total-Count, Content-Disposition"
    return response
