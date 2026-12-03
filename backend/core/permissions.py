"""مساعِدات النطاق حسب الشركة — كل بيانات شركة معزولة عن غيرها."""
from .models import Company


def company_from_request(request):
    """الشركة النشطة للطلب: ?company= للمشرف العام، وإلا شركة المستخدم."""
    user = request.user
    if not user or not user.is_authenticated:
        return None
    company_id = request.query_params.get("company") or request.data.get("company")
    if user.is_superuser and company_id:
        try:
            return Company.objects.get(pk=company_id)
        except Company.DoesNotExist:
            return None
    return user.company


class CompanyScopedMixin:
    """ViewSet يقتصر على شركة المستخدم (أو ?company= للمشرف)."""

    company_field = "company"

    def get_company(self):
        return company_from_request(self.request)

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if company is None:
            return qs.none()
        return qs.filter(**{self.company_field: company})

    def perform_create(self, serializer):
        company = self.get_company()
        if company is not None and "company" in serializer.fields:
            serializer.save(company=company)
        else:
            serializer.save()
