from rest_framework import serializers

from .models import PrintTemplateSetting


class PrintTemplateSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = PrintTemplateSetting
        fields = ["id", "company", "doc_type", "template"]
        read_only_fields = ["company"]
