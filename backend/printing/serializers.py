from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import PrintTemplateSetting


class PrintTemplateSettingSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = PrintTemplateSetting
        fields = ["id", "company", "doc_type", "template"]
        read_only_fields = ["company"]
