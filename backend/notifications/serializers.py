from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import EmailLog


class EmailLogSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = EmailLog
        fields = [
            "id",
            "to",
            "subject",
            "event",
            "related_type",
            "related_id",
            "status",
            "status_display",
            "error",
            "created_at",
        ]
        read_only_fields = fields
