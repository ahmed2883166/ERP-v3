"""مساعِدات النطاق حسب الشركة — كل بيانات شركة معزولة عن غيرها.

والنطاق حسب الفرع: الفرع النشط للطلب يأتي من ترويسة X-Branch أو
من ?branch=، وإلا من فرع المستخدم، وإلا بلا تصفية (كل الفروع —
للمدير صراحة بقيمة all، ولمن بلا فرع). قيمة غير صالحة تُتجاهل
(بلا تصفية) حتى لا يكسر عميل قديم القوائم.
"""

from django.db.models import Q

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


def branch_from_request(request, explicit_only=False):
    """الفرع النشط للطلب — None تعني كل فروع الشركة.

    explicit_only: للتقارير — بلا اختيار صريح (X-Branch/?branch=)
    النطاق هو الشركة كلها شاملًا القيود بلا فرع، لا فرع المستخدم
    الافتراضي؛ وإلا اختفت القيود بلا فرع من تقرير لم يُطلب له فرع.
    """
    user = request.user
    if not user or not user.is_authenticated:
        return None
    raw = request.headers.get("X-Branch") or request.query_params.get("branch")
    if raw is not None:
        raw = str(raw).strip()
        if raw.lower() in ("", "all", "0"):
            return None
        company = company_from_request(request)
        if company is None:
            return None
        try:
            branch_id = int(raw)
        except (TypeError, ValueError):
            return None
        return company.branches.filter(pk=branch_id).first()
    return None if explicit_only else getattr(user, "branch", None)


class BranchScopedMixin:
    """ViewSet تُصفّى قوائمه بالفرع النشط (إن وُجد).

    branch_field: حقل الفرع على النموذج (افتراضيًا "branch"؛
    لحركات الخزينة "treasury_account__branch"). الصفوف بلا فرع
    (قديمة أُنشئت قبل الميزة) تظهر في كل الفروع حتى تُنسَب لفرع.
    """

    branch_field = "branch"

    def get_active_branch(self):
        return branch_from_request(self.request)

    def apply_branch_filter(self, qs):
        branch = self.get_active_branch()
        if branch is None:
            return qs
        return qs.filter(Q(**{self.branch_field: branch}) | Q(**{f"{self.branch_field}__isnull": True}))

    def get_branch_for_create(self):
        """فرع الإنشاء الافتراضي: النشط، وإلا فرع المستخدم، وإلا None."""
        branch = self.get_active_branch()
        if branch is not None:
            return branch
        return getattr(self.request.user, "branch", None)


def default_branch_for_create(serializer, attrs):
    """ملء الفرع عند إنشاء مستند إن لم يُرسل: النشط، وإلا فرع
    المستخدم؛ وإن تعذّر فخطأ واضح (لا فرع صامت أبدًا). التعديل
    الجزئي لا يمس الفرع (يُملأ عند الإنشاء فقط)."""
    from rest_framework import serializers as drf_serializers

    if serializer.instance is not None or "branch" in attrs:
        return attrs
    request = serializer.context.get("request")
    branch = branch_from_request(request) if request is not None else None
    if branch is None:
        raise drf_serializers.ValidationError({"branch": "اختر الفرع."})
    attrs["branch"] = branch
    return attrs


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
