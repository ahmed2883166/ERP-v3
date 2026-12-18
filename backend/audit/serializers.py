from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import AuditLog, DocumentNote
from .services import resource_label


# أحداث النسخ: اسمها (اسم ملف) وتفاصيلها (مسار الوجهة الثانية ونص خطأ)
# بيانات إدارة — تُعرض لمن يملك backup:manage وحده (16/12 بند 4/8).
BACKUP_RESOURCE_TYPES = frozenset({"backup", "restore", "reset", "backup_settings"})
BACKUP_SENSITIVE_DETAIL_KEYS = frozenset({"secondary", "secondary_dir", "previous_secondary_dir", "path"})
BACKUP_LABELS = {
    "backup": "نسخة احتياطية",
    "restore": "استعادة نسخة",
    "reset": "تصفير البرنامج",
    "backup_settings": "إعدادات النسخة الثانية",
}


# مفاتيح تفاصيل تحمل أجر موظف أو راتبه: تُحجب عن قارئ السجل بلا
# hr:view_payroll (الرقم القومي والحساب البنكي لا يدخلان اللقطة أصلًا).
PAYROLL_SENSITIVE_DETAIL_KEYS = frozenset(
    {
        "basic_salary",
        "insurance_wage",
        "insurance_wage_snapshot",
        "salary",
        "previous_salary",
        "new_salary",
    }
)


def _scrub_payroll_details(value):
    """يحذف حقول الأجر من تفاصيل حدث التدقيق، بأي عمق كانت.

    التفاصيل ليست مسطحة: التعديل قائمة ``changes`` عناصرها
    ``{"field": ..., "key": ..., "old": ..., "new": ...}`` والإنشاء/الحذف
    قاموس ``snapshot``. فالمفاتيح العليا وحدها لا تكفي — نمشي في القواميس
    والقوائم، ونحذف أي مفتاح حساس، وأي عنصر قائمته ``field`` أو ``key``
    ضمن الحقول الحساسة.
    """
    if isinstance(value, dict):
        return {
            key: _scrub_payroll_details(item)
            for key, item in value.items()
            if key not in PAYROLL_SENSITIVE_DETAIL_KEYS
        }
    if isinstance(value, list):
        cleaned = []
        for item in value:
            if isinstance(item, dict) and (
                item.get("field") in PAYROLL_SENSITIVE_DETAIL_KEYS
                or item.get("key") in PAYROLL_SENSITIVE_DETAIL_KEYS
            ):
                continue
            cleaned.append(_scrub_payroll_details(item))
        return cleaned
    return value


class AuditLogSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    resource_label = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    label = serializers.SerializerMethodField()
    details = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "user",
            "user_name",
            "branch",
            "branch_name",
            "action",
            "action_label",
            "resource_type",
            "resource_label",
            "object_id",
            "label",
            "details",
            "created_at",
        ]
        read_only_fields = fields

    def get_user_name(self, obj):
        if obj.user is None:
            return "—"
        name = (obj.user.get_full_name() or "").strip()
        return name or obj.user.username

    def get_resource_label(self, obj):
        return resource_label(obj.resource_type)

    def _backup_visible(self):
        """افتراضي: مرئي (استدعاء مباشر بلا طلب) — والحجب من الـview."""
        return bool(self.context.get("backup_manage", True))

    def get_label(self, obj):
        if obj.resource_type in BACKUP_RESOURCE_TYPES and not self._backup_visible():
            return BACKUP_LABELS.get(obj.resource_type, "عملية نسخ احتياطي")
        return obj.label

    def get_details(self, obj):
        details = obj.details or {}
        if obj.resource_type in BACKUP_RESOURCE_TYPES and not self._backup_visible():
            return {key: value for key, value in details.items() if key not in BACKUP_SENSITIVE_DETAIL_KEYS}
        # سجل التدقيق مفتوح لدور «مشاهدة فقط» (audit:view)، وتفاصيل أي تعديل
        # موظف كانت تحمل الراتب وأجر التأمين (بند 18/12 LM-003): تُحجب عمن
        # لا يملك مشاهدة المرتبات.
        if not self.context.get("payroll_visible", False):
            # تفاصيل HR متداخلة: التعديل {"changes": [{"field": "basic_salary", ...}]}
            # والإنشاء/الحذف {"snapshot": {...}} — الفلتر يمشي في العمق.
            return _scrub_payroll_details(details)
        return details


class DocumentNoteSerializer(serializers.ModelSerializer):
    """ملاحظة داخلية على مستند — نص وكاتب ووقت."""

    user_name = serializers.SerializerMethodField()
    user_initial = serializers.SerializerMethodField()

    class Meta:
        model = DocumentNote
        fields = ["id", "body", "user", "user_name", "user_initial", "created_at"]
        read_only_fields = fields

    def get_user_name(self, obj):
        if obj.user is None:
            return "—"
        name = (obj.user.get_full_name() or "").strip()
        return name or obj.user.username

    def get_user_initial(self, obj):
        return self.get_user_name(obj)[:1] or "؟"
