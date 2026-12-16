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
