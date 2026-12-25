"""واجهات سجل التدقيق — قراءة فقط (لا إنشاء ولا تعديل ولا حذف)."""

import datetime

from rest_framework import viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError

from core.permissions import CompanyScopedMixin, branch_read_scope, branch_scope_q

from .models import AuditLog
from .serializers import AuditLogSerializer

# أحداث إدارة الشركة نفسها (أدوار وصلاحيات، نسخ واستعادة وتصفير، إعدادات
# الشركة): لا فرع لها، فهي تظهر في كل الفروع بقاعدة الصف بلا فرع.
# مستخدم مقيّد بفرع يرى حركة فرعه لا قرارات إدارة الشركة: من أنشأ دورًا
# بصلاحيات كل الفروع، ومن أخذ نسخة كاملة، ومن صفّر البرنامج.
COMPANY_WIDE_RESOURCES = frozenset(
    {
        "role",
        "user_role",
        "backup",
        "restore",
        "reset",
        "company",
        # إعدادات على مستوى الشركة كلها: تغييرها قرار إدارة لا حركة فرع،
        # وكانت تمرّ للفرعي بقاعدة الصف بلا فرع (كشف إعدادات المحاسبة،
        # ومسار وجهة النسخ، والمستخدمين وسياسة الدخول، والسنة المالية،
        # والموديولات/الأنشطة المفعّلة، وسياسة اعتماد الخصم، وجداول
        # الضرائب والتأمينات).
        "accounting_settings",
        "backup_settings",
        "user",
        "login_security",
        "fiscal_year",
        "company_module",
        "company_activity",
        "discount_approval_policy",
        "tax_settings",
        "insurance_settings",
    }
)


def _int_param(value, label):
    """معرّف رقمي من الـquery string — نص غير رقمي = 400 لا 500."""
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DRFValidationError({label: "قيمة غير صالحة."}) from None


def _date_param(value, label):
    """تاريخ ISO من الـquery string — تاريخ غير صالح = 400 لا 500."""
    try:
        return datetime.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise DRFValidationError({label: "تاريخ غير صالح."}) from None


class AuditLogViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user", "company", "branch")
    serializer_class = AuditLogSerializer
    permission_map = {
        "list": ("audit", "view"),
        "retrieve": ("audit", "view"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        from permissions.services import user_has_permission, user_has_permission_in_request

        company = getattr(self.request.user, "company", None)
        # اسم ملف النسخة وتفاصيلها (مسار الوجهة الثانية) لصاحب backup:manage.
        context["backup_manage"] = bool(company and user_has_permission(self.request.user, company, "backup", "manage"))
        # تفاصيل تعديلات الموظفين تحمل الراتب وأجر التأمين: تظهر لمشاهدي
        # المرتبات وحدهم (بند 18/12 LM-003).
        context["payroll_visible"] = bool(
            company and user_has_permission_in_request(self.request, company, "hr", "view_payroll")
        )
        return context

    def get_queryset(self):
        qs = super().get_queryset()
        # نطاق الفرع: ?branch= أو X-Branch يضيّق صراحة، وإلا فرع المستخدم
        # المحدود بفرع؛ وصاحب كل الفروع يبقى على الشركة كلها بلا اختيار.
        # والأحداث بلا فرع (قديمة أو نظامية) تبقى ظاهرة في كل الفروع —
        # قاعدة المشروع نفسها (core.permissions.branch_scope_q).
        branch = branch_read_scope(self.request)
        if branch is not None:
            qs = qs.filter(branch_scope_q(branch))
            # مستندات HR على مستوى الشركة (دورة المرتبات وقواعدها وقرارات
            # الزيادة ودورات المكافآت) تحمل رواتب كل الفروع في تفاصيلها.
            from hr.audit_trail import HR_COMPANY_WIDE_RESOURCES

            qs = qs.exclude(resource_type__in=HR_COMPANY_WIDE_RESOURCES)
            qs = qs.exclude(resource_type__in=COMPANY_WIDE_RESOURCES)
        params = self.request.query_params
        user_id = params.get("user")
        if user_id:
            # معرّف غير رقمي كان يرمي ValueError → 500.
            qs = qs.filter(user_id=_int_param(user_id, "user"))
        action = params.get("action")
        if action:
            qs = qs.filter(action=action)
        resource_type = params.get("resource_type")
        if resource_type:
            qs = qs.filter(resource_type=resource_type)
        object_id = params.get("object_id")
        if object_id:
            qs = qs.filter(object_id=_int_param(object_id, "object_id"))
        date_from = params.get("date_from")
        if date_from:
            qs = qs.filter(created_at__date__gte=_date_param(date_from, "date_from"))
        date_to = params.get("date_to")
        if date_to:
            qs = qs.filter(created_at__date__lte=_date_param(date_to, "date_to"))
        return qs
