"""مسلسِلات حزم البلدان — قراءة فقط لخيارات الشاشة."""

from rest_framework import serializers


class CountryOptionSerializer(serializers.Serializer):
    """بلد قابل للاختيار في شاشة الشركة (بلا جداول فرعية)."""

    code = serializers.CharField()
    name_ar = serializers.CharField()
    name_en = serializers.CharField()
    currency_code = serializers.CharField()
