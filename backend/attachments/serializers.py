from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Attachment


class AttachmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    uploaded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = [
            "id",
            "company",
            "content_type",
            "object_id",
            "file",
            "original_name",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "original_name",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
        ]

    def get_uploaded_by_name(self, obj):
        if obj.uploaded_by_id is None:
            return None
        name = (obj.uploaded_by.get_full_name() or "").strip()
        return name or obj.uploaded_by.username
