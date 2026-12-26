"""واجهات سجل التدقيق — قراءة فقط (لا إنشاء ولا تعديل ولا حذف)."""

import datetime

from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin, branch_read_scope, branch_scope_q

from .export import MAX_EXPORT_ROWS, export_response, requested_format
from .models import AuditLog
from .sentences import build_presentation, module_label, module_of, resource_types_of_module
from .serializers import AuditLogSerializer, visible_details
from .services import resource_label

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


def _day_start(value):
    """بداية يوم بتوقيت الشركة كـdatetime واعٍ — للتصفية على العمود المفهرس."""
    naive = datetime.datetime.combine(value, datetime.time.min)
    if timezone.is_naive(naive):
        return timezone.make_aware(naive, timezone.get_current_timezone())
    return naive


class AuditLogViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user", "company", "branch")
    serializer_class = AuditLogSerializer
    permission_map = {
        "list": ("audit", "view"),
        "retrieve": ("audit", "view"),
        "filters": ("audit", "view"),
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

    def _presentation(self, entries):
        """جملة وتغييرات كل حدث في الصفحة — دفعة واحدة، لا استعلام لكل صف."""
        context = self.get_serializer_context()
        payroll_visible = bool(context["payroll_visible"])
        backup_visible = bool(context["backup_manage"])
        serializer = AuditLogSerializer(context={"payroll_visible": payroll_visible, "backup_manage": backup_visible})
        return build_presentation(
            entries,
            details_of=lambda entry: visible_details(
                entry,
                payroll_visible=payroll_visible,
                backup_visible=backup_visible,
            ),
            label_of=serializer.get_label,
        )

    def _present_resource_types(self):
        """أنواع المستندات التي لها أحداث في شركة المستخدم (استعلام واحد).

        تُقرأ من السجل نفسه لا من قائمة ثابتة، فموديول لم يُذكر في الخريطة
        (الطبي، المطعم…) يُنسب لتطبيق موديله ويبقى قابلًا للتصفية.
        """
        if not hasattr(self, "_present_types"):
            scoped = CompanyScopedMixin.get_queryset(self)
            self._present_types = set(scoped.values_list("resource_type", flat=True).distinct())
        return self._present_types

    def _resource_types_of_module(self, module):
        """أنواع المستندات التي يملكها موديول — المعروفة والمقروءة من السجل."""
        known = set(resource_types_of_module(module))
        known.update(name for name in self._present_resource_types() if module_of(name) == module)
        return sorted(known)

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
        action_name = params.get("action")
        if action_name:
            qs = qs.filter(action=action_name)
        resource_type = params.get("resource_type")
        if resource_type:
            qs = qs.filter(resource_type=resource_type)
        # الموديول كما يسمّيه المستخدم (المبيعات، المشتريات، الخزينة…):
        # يُترجم إلى أنواع المستندات التي يملكها، لا إلى كود نوع واحد.
        module = (params.get("module") or "").strip()
        if module:
            resource_types = self._resource_types_of_module(module)
            if not resource_types:
                # موديول بلا أنواع معروفة: لا أحداث له.
                return qs.none()
            qs = qs.filter(resource_type__in=resource_types)
        object_id = params.get("object_id")
        if object_id:
            qs = qs.filter(object_id=_int_param(object_id, "object_id"))
        # المستند: رقمه أو بيانه («SI-00012»، «فاتورة بيع 12»).
        search = (params.get("q") or "").strip()
        if search:
            qs = qs.filter(label__icontains=search)
        # الفترة على العمود نفسه (`created_at >=`) لا على دالة فيه
        # (`created_at__date__gte`): الدالة تُلغي فهرس (company, created_at)
        # فيصير السجل الضخم مسحًا كاملًا. بداية اليوم بتوقيت الشركة ونهايته.
        date_from = params.get("date_from")
        if date_from:
            qs = qs.filter(created_at__gte=_day_start(_date_param(date_from, "date_from")))
        date_to = params.get("date_to")
        if date_to:
            qs = qs.filter(created_at__lt=_day_start(_date_param(date_to, "date_to") + datetime.timedelta(days=1)))
        return qs

    def list(self, request, *args, **kwargs):
        """قائمة الأحداث — أو ملف التصدير إن طُلب (?export=csv|xlsx)."""
        queryset = self.filter_queryset(self.get_queryset())
        if requested_format(request):
            # السقف معلن لا صامت: الملف يقول «أول ٢٠٠٠٠ من N» وترويسة
            # X-Total-Count تحمل العدد الكلي، فلا يحسب المستخدم أن ما في
            # يده هو السجل كله.
            total = queryset.count()
            rows = list(queryset[:MAX_EXPORT_ROWS])
            branch = branch_read_scope(request)
            response = export_response(
                request,
                rows,
                presentation=self._presentation(rows),
                user=request.user,
                branch_name=getattr(branch, "name", None) or "كل الفروع",
                total=total,
            )
            if response is not None:
                return response
        page = self.paginate_queryset(queryset)
        entries = page if page is not None else list(queryset)
        context = self.get_serializer_context()
        context["audit_presentation"] = self._presentation(entries)
        serializer = self.get_serializer(entries, many=True, context=context)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["get"])
    def filters(self, request):
        """خيارات التصفية المتاحة فعلًا في سجل هذه الشركة.

        القوائم الثابتة في الواجهة كانت تعرض أنواعًا لا أحداث لها وتخفي
        غيرها؛ هنا تُقرأ من السجل نفسه: موديولات وأنواع مستندات لها أحداث،
        وكل حركة لها حدث.
        """
        qs = self.filter_queryset(self.get_queryset())
        present = sorted(self._present_resource_types())
        modules = {}
        for resource_type in present:
            code = module_of(resource_type)
            modules.setdefault(code, []).append(resource_type)
        used_actions = set(qs.values_list("action", flat=True).distinct())
        return Response(
            {
                "modules": [
                    {
                        "value": code,
                        "label": module_label(code),
                        "resource_types": sorted(types),
                    }
                    for code, types in sorted(modules.items(), key=lambda item: module_label(item[0]))
                ],
                "resources": [
                    {
                        "value": resource_type,
                        "label": resource_label(resource_type),
                        "module": module_of(resource_type),
                    }
                    for resource_type in present
                ],
                "actions": [
                    {"value": value, "label": label, "used": value in used_actions}
                    for value, label in AuditLog.Action.choices
                ],
            }
        )
