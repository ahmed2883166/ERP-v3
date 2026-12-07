from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from core.permissions import company_from_request

from .models import CostCenter


class CostCenterSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = CostCenter
        fields = ["id", "company", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "company", "created_at"]

    def validate(self, attrs):
        # الكود فريد لكل شركة — والتحقق الافتراضي من unique_together
        # لا يعمل هنا لأن الشركة read_only وتُسند في perform_create
        # (بعد التحقق)، فيُفحص التكرار صراحةً ليُرجع 400 بدل 500.
        request = self.context.get("request")
        company = company_from_request(request) if request is not None else None
        code = attrs.get("code", getattr(self.instance, "code", None))
        if company is not None and code:
            qs = CostCenter.objects.filter(company=company, code=code)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({"code": "يوجد مركز تكلفة بهذا الكود في الشركة."})
        return attrs
