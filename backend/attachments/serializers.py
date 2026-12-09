"""مسلسل المرفق — يعرض رابط التنزيل لا مسار التخزين.

المسار الداخلي (`media/attachments/<شركة>/<نوع>/<معرّف>/<ملف>`) كان يصل
للعميل في حقل `file`: يكشف اسم الملف الأصلي ومكانه، ويمنح مسارًا قابلًا
للتخمين لو خُدم مجلد media يومًا. التنزيل يمر بواجهة API وحدها.
"""

from rest_framework import serializers
from rest_framework.reverse import reverse

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Attachment


class AttachmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    uploaded_by_name = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = [
            "id",
            "company",
            "branch",
            "content_type",
            "object_id",
            "original_name",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
            "download_url",
        ]
        read_only_fields = [
            "company",
            "branch",
            "original_name",
            "size",
            "uploaded_by",
            "uploaded_by_name",
            "created_at",
            "download_url",
        ]

    def get_uploaded_by_name(self, obj):
        if obj.uploaded_by_id is None:
            return None
        name = (obj.uploaded_by.get_full_name() or "").strip()
        return name or obj.uploaded_by.username

    def get_download_url(self, obj):
        path = reverse("attachment-download", args=[obj.pk])
        request = self.context.get("request")
        return request.build_absolute_uri(path) if request is not None else path
