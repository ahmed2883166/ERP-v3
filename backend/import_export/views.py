"""واجهات استيراد وتصدير Excel — كل إجراء يعلن صلاحيته عبر required_permission.

التدفق (بلا حالة محفوظة على الخادم — الملف يُرفَع مع كل خطوة):
  1. POST upload/   — ملف + كيان → الأعمدة المكتشفة وعدد الصفوف وعينة.
  2. POST preview/  — ملف + كيان + مطابقة → أول 10 صفوف صالحة + الأخطاء.
  3. POST import/   — ملف + كيان + مطابقة → الاستيراد الفعلي + تقرير الأخطاء.
  4. GET  export/?entity=…   — ملف Excel بالبيانات الحالية.
  5. GET  template/?entity=… — قالب فارغ (عناوين فقط).
"""

import json

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
from django.http import HttpResponse
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import branch_from_request, can_view_all_branches, company_from_request
from permissions.services import user_has_permission_in_request

from .services import (
    entities_list,
    entity_def,
    entity_import_permissions,
    entity_permission,
    export_workbook,
    preview_import,
    read_workbook,
    run_import,
    template_workbook,
)

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _service_error(func):
    """غلاف يحول أخطاء الخدمات إلى 400 بدل 500.

    DatabaseError (ومنها DataError لقيمة تتجاوز عمودًا) تُترجم إلى رسالة
    نظيفة: تفاصيل SQL لا تخرج للعميل، والمعاملة تكون قد تراجعت في
    run_import فلا يبقى صف محفوظ من ملف فاشل.
    """

    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            return Response(
                {"detail": exc.messages[0] if exc.messages else str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError:
            return Response(
                {"detail": "تعذّر حفظ البيانات — تحقق من القيم المدخلة (قيمة أو نص خارج الحد المسموح)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    wrapper.__name__ = func.__name__
    return wrapper


def _company_or_400(request):
    company = company_from_request(request)
    if company is None:
        raise DjangoValidationError("الشركة غير محددة.")
    return company


def _require_entity_permission(request, company, entity_key):
    """تصدير بيانات كيان يتطلب صلاحية الموديول الذي يملكها.

    import_export:view لا تكفي: كيان الموظفين يحمل الرواتب، فيتطلب
    hr:view — وإلا صار بإمكان أي دور يرى الاستيراد/التصدير فقط أن
    يُنزل ملفًا بكل رواتب الشركة.
    """
    from permissions.services import user_has_permission_in_request

    module_code, action = entity_permission(entity_key)
    if not user_has_permission_in_request(request, company, module_code, action):
        raise PermissionDenied(
            f"ليس لديك صلاحية تصدير بيانات «{entity_def(entity_key)['label_ar']}» — تحتاج {module_code}:{action}."
        )


def _require_import_permissions(request, company, entity_key):
    """استيراد ينشئ أكثر من سجل الاستيراد — بصلاحيات ما ينشئه.

    استيراد عميل/مورّد برصيد افتتاحي يرحّل قيدًا محاسبيًا ويسجّل رصيدًا
    في دفتر الشريك، فلا تكفي import_export:create وحدها.
    """
    from permissions.services import user_has_permission_in_request

    missing = [
        f"{module_code}:{action}"
        for module_code, action in entity_import_permissions(entity_key)
        if not user_has_permission_in_request(request, company, module_code, action)
    ]
    if missing:
        raise PermissionDenied(
            f"ليس لديك صلاحية استيراد «{entity_def(entity_key)['label_ar']}» — تحتاج " + " و".join(missing) + "."
        )


def _parse_upload(request):
    """ملف + كيان + مطابقة من طلب multipart — مع التحقق الأولي."""
    company = _company_or_400(request)
    entity_key = request.data.get("entity") or ""
    entity_def(entity_key)
    uploaded = request.FILES.get("file")
    if uploaded is None:
        raise DjangoValidationError("لم يُرفَع أي ملف.")
    return company, entity_key, uploaded


def _parse_mapping(request):
    raw = request.data.get("mapping") or "{}"
    mapping = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(mapping, dict):
        raise DjangoValidationError("المطابقة غير صالحة.")
    return {k: (int(v) if v is not None else None) for k, v in mapping.items()}


def _jsonable_rows(rows):
    """صفوف خام بصيغة JSON آمنة للعرض في الواجهة."""
    out = []
    for row in rows[:3]:
        out.append(
            {
                "row_no": row["row_no"],
                "values": [_json_value(v) for v in row["values"]],
            }
        )
    return out


def _json_value(value):
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


class EntitiesView(APIView):
    """قائمة الكيانات وحقولها — لبناء شاشة المطابقة."""

    required_permission = ("import_export", "view")

    def get(self, request):
        return Response({"entities": entities_list()})


class UploadView(APIView):
    """رفع ملف واكتشاف أعمدته — لا يستورد شيئًا."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        company, entity_key, uploaded = _parse_upload(request)
        columns, rows = read_workbook(uploaded)
        return Response(
            {
                "entity": entity_key,
                "columns": columns,
                "total_rows": len(rows),
                "sample_rows": _jsonable_rows(rows),
            }
        )


class PreviewView(APIView):
    """معاينة الاستيراد — تحقق كامل بلا إنشاء أي سجل.

    المعاينة تعرض أول صفوف الملف كما ستُستورد (ومنها رواتب الموظفين)،
    فتتطلب صلاحية الكيان نفسها كالتصدير — لا import_export:create وحدها.
    """

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        company, entity_key, uploaded = _parse_upload(request)
        _require_entity_permission(request, company, entity_key)
        mapping = _parse_mapping(request)
        _, rows = read_workbook(uploaded)
        return Response(preview_import(entity_key, company, mapping, rows, branch=branch_from_request(request)))


class ImportRunView(APIView):
    """الاستيراد الفعلي — الصفوف الصالحة تُنشَأ، والفاسدة تُدرَج في التقرير."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        company, entity_key, uploaded = _parse_upload(request)
        _require_import_permissions(request, company, entity_key)
        mapping = _parse_mapping(request)
        _, rows = read_workbook(uploaded)
        return Response(
            run_import(
                entity_key,
                company,
                mapping,
                rows,
                branch=branch_from_request(request),
                actor=request.user,
                file_name=getattr(uploaded, "name", ""),
            )
        )


def _xlsx_response(buf, filename):
    response = HttpResponse(buf.getvalue(), content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


class ExportView(APIView):
    """تصدير بيانات الكيان الحالية كملف Excel."""

    required_permission = ("import_export", "view")

    @_service_error
    def get(self, request):
        company = _company_or_400(request)
        entity_key = request.query_params.get("entity") or ""
        entity_def(entity_key)
        _require_entity_permission(request, company, entity_key)
        # التصدير داخل نطاق الفرع: مستخدم فرع لا يُنزل بيانات فرع آخر.
        branch = branch_from_request(request)
        buf = export_workbook(
            entity_key,
            company,
            branch=branch,
            # الشريك كيان على مستوى الشركة، فأرقامه المالية (رصيد افتتاحي/حد
            # ائتمان) تخص الشركة كلها — تُصدَّر فارغة لمن لا يملك كل الفروع.
            hide_partner_money=not can_view_all_branches(request.user, company),
            # راتب الموظف في التصدير لمشاهدي المرتبات وحدهم (بند 18/12 LM-003).
            hide_salary=not user_has_permission_in_request(request, company, "hr", "view_payroll"),
        )
        # تصدير ملف بيانات كيان أثرٌ يُسأل عنه بعدين: من نزّل رواتب/أرصدة
        # ومتى. كان التصدير بلا أي سطر في سجل التدقيق.
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="export",
            resource_type="import_export",
            label=f"تصدير {entity_def(entity_key)['label_ar']}",
            branch=branch,
            details={
                "entity": entity_key,
                "size": len(buf.getvalue()),
                "format": "xlsx",
                "branch": getattr(branch, "pk", None),
            },
        )
        return _xlsx_response(buf, f"{entity_key}-export.xlsx")


class TemplateView(APIView):
    """قالب فارغ للكيان — عناوين فقط، يُملأ ويُستورَد كما هو."""

    required_permission = ("import_export", "view")

    @_service_error
    def get(self, request):
        _company_or_400(request)
        entity_key = request.query_params.get("entity") or ""
        entity_def(entity_key)
        buf = template_workbook(entity_key)
        return _xlsx_response(buf, f"{entity_key}-template.xlsx")


# ---------------------------------------------------------------------------
# الأرصدة الافتتاحية — معاينة إلزامية، ملف أخطاء، وحفظ «الكل أو لا شيء»
# ---------------------------------------------------------------------------
def _parse_opening_request(request):
    """كيان افتتاحي + ملف + صلاحية عرض الكيان."""
    from .opening import opening_entity_def, opening_import_permissions, opening_permission

    company = _company_or_400(request)
    entity_key = request.data.get("entity") or ""
    opening_entity_def(entity_key)
    module_code, action = opening_permission(entity_key)
    if not user_has_permission_in_request(request, company, module_code, action):
        raise PermissionDenied(f"ليس لديك صلاحية «{module_code}:{action}» لعرض أرصدة هذا الكيان الافتتاحية.")
    uploaded = request.FILES.get("file")
    if uploaded is None:
        raise DjangoValidationError("لم يُرفَع أي ملف.")
    return company, entity_key, uploaded, opening_import_permissions(entity_key)


class OpeningEntitiesView(APIView):
    """أنواع الأرصدة الافتتاحية الأربعة وحقولها — للشاشة."""

    required_permission = ("import_export", "view")

    def get(self, request):
        from .opening import opening_entities_list

        return Response({"entities": opening_entities_list()})


class OpeningUploadView(APIView):
    """رفع ملف واكتشاف أعمدته — لبناء شاشة المطابقة قبل المعاينة."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        _, entity_key, uploaded, _ = _parse_opening_request(request)
        columns, rows = read_workbook(uploaded)
        return Response(
            {
                "entity": entity_key,
                "columns": columns,
                "total_rows": len(rows),
                "sample_rows": _jsonable_rows(rows),
            }
        )


class OpeningPreviewView(APIView):
    """معاينة إلزامية: حالة كل سطر (صحيح/تحذير/خطأ) قبل أي حفظ."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        from .opening import preview_opening_import

        company, entity_key, uploaded, _ = _parse_opening_request(request)
        mapping = _parse_mapping(request)
        columns, rows = read_workbook(uploaded)
        payload = preview_opening_import(
            entity_key,
            company,
            mapping,
            rows,
            columns,
            branch=branch_from_request(request),
        )
        return Response(payload)


class OpeningImportView(APIView):
    """الحفظ الفعلي — لا يتم إلا بعد confirm=true وبلا أي سطر فاسد."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        from .opening import run_opening_import

        company, entity_key, uploaded, import_permissions = _parse_opening_request(request)
        missing = [
            f"{module_code}:{action}"
            for module_code, action in import_permissions
            if not user_has_permission_in_request(request, company, module_code, action)
        ]
        if missing:
            raise PermissionDenied("ليس لديك صلاحية حفظ الأرصدة الافتتاحية — تحتاج " + " و".join(missing) + ".")
        confirm = str(request.data.get("confirm") or "").lower() in ("1", "true", "yes", "on")
        mapping = _parse_mapping(request)
        columns, rows = read_workbook(uploaded)
        return Response(
            run_opening_import(
                entity_key,
                company,
                mapping,
                rows,
                columns,
                branch=branch_from_request(request),
                actor=request.user,
                file_name=getattr(uploaded, "name", ""),
                confirm=confirm,
            )
        )


class OpeningErrorsFileView(APIView):
    """ملف الأخطاء: نفس الملف بأعمدة «الحالة» و«سبب الخطأ» ليُصحَّح ويُعاد رفعه."""

    required_permission = ("import_export", "create")

    @_service_error
    def post(self, request):
        from .opening import errors_workbook

        company, entity_key, uploaded, _ = _parse_opening_request(request)
        mapping = _parse_mapping(request)
        columns, rows = read_workbook(uploaded)
        buf = errors_workbook(
            entity_key,
            company,
            mapping,
            rows,
            columns,
            branch=branch_from_request(request),
        )
        return _xlsx_response(buf, f"{entity_key}-errors.xlsx")


class OpeningTemplateView(APIView):
    """قالب Excel عربي جاهز لنوع واحد من الأرصدة الافتتاحية."""

    required_permission = ("import_export", "view")

    @_service_error
    def get(self, request):
        from .opening import opening_entity_def, template_workbook as opening_template

        _company_or_400(request)
        entity_key = request.query_params.get("entity") or ""
        opening_entity_def(entity_key)
        return _xlsx_response(opening_template(entity_key), f"{entity_key}-template.xlsx")
