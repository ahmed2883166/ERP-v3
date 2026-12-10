"""واجهات الضرائب: نسب خصم المنبع وإقرارات القيمة المضافة وتقريرها."""

import datetime

from django.db import transaction

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import (
    CompanyScopedMixin,
    assert_company_wide_admin,
    assert_treasury_in_branch,
    branch_from_request,
    company_from_request,
)
from treasury.models import TreasuryAccount

from .models import TaxCode, VatReturn, WithholdingTaxRate
from .serializers import (
    TaxCodeSerializer,
    VatReturnSerializer,
    WithholdingTaxRateSerializer,
)
from .services import (
    create_vat_return,
    refresh_vat_return,
    seed_tax_codes,
    seed_wht_rates,
    settle_vat_return,
    submit_vat_return,
    vat_preview,
    withholding_tax_report,
)

READ = ("tax", "view")
MANAGE = ("tax", "manage")


class _CompanyWideSettingsMixin:
    """أكواد الضرائب ونسب الخصم إعداد للشركة كلها لا للفرع.

    القراءة تبقى بصلاحية tax:view وحدها (المحاسب الفرعي يحتاجها)، أما
    الكتابة فتغيّر ضريبة كل الفروع، فلا تكفيها tax:manage: تُشترط نفس
    علامة النطاق المستخدمة في الإعدادات المحاسبية (كل الفروع/مدير الشركة).
    """

    settings_action = "تعديل إعدادات الضرائب"

    def _assert_company_wide_settings(self, action=None):
        assert_company_wide_admin(
            self.request.user,
            self.get_company(),
            action=action or self.settings_action,
        )

    def perform_create(self, serializer):
        self._assert_company_wide_settings()
        serializer.save(company=self.get_company())

    def perform_update(self, serializer):
        self._assert_company_wide_settings()
        serializer.save()

    def perform_destroy(self, instance):
        self._assert_company_wide_settings("حذف إعدادات الضرائب")
        instance.delete()


class TaxCodeViewSet(_CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = TaxCode.objects.all()
    serializer_class = TaxCodeSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
    }

    def list(self, request, *args, **kwargs):
        company = self.get_company()
        if company is not None:
            # بذر الأكواد المصرية القياسية عند أول استخدام للشركة.
            seed_tax_codes(company)
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        # ?effective_on=YYYY-MM-DD — الأكواد السارية في ذلك التاريخ فقط.
        effective_on = self.request.query_params.get("effective_on")
        if effective_on:
            try:
                day = datetime.date.fromisoformat(effective_on)
            except ValueError:
                return qs.none()
            qs = qs.filter(is_active=True)
            qs = qs.exclude(valid_from__gt=day).exclude(valid_to__lt=day)
        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)
        return qs


class WithholdingTaxRateViewSet(_CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = WithholdingTaxRate.objects.all()
    serializer_class = WithholdingTaxRateSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
    }

    def list(self, request, *args, **kwargs):
        company = self.get_company()
        if company is not None:
            # بذر النسب القياسية عند أول استخدام للشركة.
            seed_wht_rates(company)
        return super().list(request, *args, **kwargs)


class VatReturnViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = VatReturn.objects.select_related("settlement_entry", "filed_record").all()
    serializer_class = VatReturnSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "preview": READ,
        "refresh": MANAGE,
        "submit": MANAGE,
        "settle": MANAGE,
    }

    def create(self, request, *args, **kwargs):
        """إنشاء إقرار مسودة عن شهر: {period_start, period_end}."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            period_start = datetime.date.fromisoformat(request.data.get("period_start", ""))
            period_end = datetime.date.fromisoformat(request.data.get("period_end", ""))
        except ValueError:
            return Response({"detail": "تواريخ الفترة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            obj = create_vat_return(company, period_start, period_end, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(obj).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """تعديل المسودة فقط: التسوية وسببها (الأرقام من الفواتير).

        داخل معاملة مع قفل صف الإقرار وإعادة فحص الحالة من الصف
        المقفل: تقديم متزامن سبق التعديل يجعل الحالة SUBMITTED في
        قاعدة البيانات، فلا يعيد التعديلُ الإقرارَ مسودةً ولا يغيّر
        أرقامه بعد التقديم (الكائن المجلوب قد يكون قديم الحالة)."""
        instance = self.get_object()
        allowed = {"adjustment", "adjustment_reason"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        with transaction.atomic():
            locked = VatReturn.objects.select_for_update().get(pk=instance.pk)
            if locked.status != VatReturn.Status.DRAFT:
                return Response({"detail": "لا يمكن تعديل إقرار مقدَّم."}, status=status.HTTP_400_BAD_REQUEST)
            serializer = self.get_serializer(locked, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            from .services import _to_cents

            locked.net_payable = _to_cents(locked.output_tax - locked.input_tax + locked.adjustment)
            locked.save(update_fields=["net_payable"])
            return Response(self.get_serializer(locked).data)

    @action(detail=False, methods=["get"])
    def preview(self, request):
        """معاينة أرقام إقرار عن فترة بلا إنشاء: ?period_start=&period_end=."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            period_start = datetime.date.fromisoformat(request.query_params.get("period_start", ""))
            period_end = datetime.date.fromisoformat(request.query_params.get("period_end", ""))
        except ValueError:
            return Response({"detail": "تواريخ الفترة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(vat_preview(company, period_start, period_end))

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        """إعادة ملء مسودة من الفواتير المرحّلة (مع الاحتفاظ بالتسوية)."""
        instance = self.get_object()
        try:
            refresh_vat_return(instance)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        instance = self.get_object()
        try:
            submit_vat_return(instance, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        """تسوية إقرار مقدَّم: {treasury_account, settlement_date} — دفع
        المستحق أو استرداد الرصيد الدائن بتاريخ التسوية الفعلي."""
        instance = self.get_object()
        raw_date = request.data.get("settlement_date")
        if not raw_date:
            return Response({"detail": "تاريخ التسوية الفعلي إلزامي."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            settlement_date = datetime.date.fromisoformat(str(raw_date))
        except ValueError:
            return Response({"detail": "تاريخ التسوية غير صحيح (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        account_id = request.data.get("treasury_account")
        try:
            account = TreasuryAccount.objects.get(pk=account_id, company=instance.company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الفرع: مستخدم محدود بفرع لا يسوّي إقراره على خزينة فرع
        # آخر ولو عرف رقم الحساب. الحساب بلا فرع (قديم) يبقى متاحًا.
        assert_treasury_in_branch(account, branch_from_request(request))
        try:
            settle_vat_return(instance, treasury_account=account, settlement_date=settlement_date, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)


class WithholdingTaxReportView(APIView):
    """تقرير خصم المنبع — GET ?company=&date_from=&date_to=."""

    required_permission = READ

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            date_from = datetime.date.fromisoformat(request.query_params.get("date_from", ""))
            date_to = datetime.date.fromisoformat(request.query_params.get("date_to", ""))
        except ValueError:
            return Response({"detail": "تواريخ الفترة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(withholding_tax_report(company, date_from, date_to))
