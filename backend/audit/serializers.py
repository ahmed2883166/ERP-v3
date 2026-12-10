from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import AuditLog
from .services import resource_label


class AuditLogSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    resource_label = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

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
