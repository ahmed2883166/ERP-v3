"""واجهات الضرائب: نسب خصم المنبع وإقرارات القيمة المضافة وتقريرها."""

import datetime

from django.db import transaction
from django.http import HttpResponse

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audit_changes, audit_values, log_action
from core.api_guards import CountryFeatureViewMixin, country_feature_block
from core.permissions import (
    CompanyScopedMixin,
    can_view_all_branches,
    assert_company_wide_admin,
    assert_treasury_in_branch,
    branch_from_request,
    company_from_request,
    report_branch_from_request,
)
from reports.exporting import export_response
from treasury.models import TreasuryAccount

from .eta_export import (
    XLSX_CONTENT_TYPE,
    build_purchase_file,
    build_sales_file,
    purchase_file_name,
    reconcile as reconcile_eta,
    sales_file_name,
)
from .models import (
    TaxCode,
    VatFilingPenaltyPolicy,
    VatReturn,
    VatReturnPayment,
    WhtSettlement,
    WhtSettlementPayment,
    WithholdingTaxRate,
)
from .serializers import (
    VatFilingPenaltyPolicySerializer,
    VatReturnAmendmentSerializer,
    TaxCodeSerializer,
    VatReturnSerializer,
    WhtSettlementSerializer,
    WithholdingTaxRateSerializer,
)
from accounting.models import ChartOfAccount

from .services import (
    amend_vat_return,
    cancel_vat_payment,
    cancel_wht_settlement_payment,
    create_vat_return,
    create_wht_settlement,
    pay_wht_settlement,
    pay_vat_return,
    reopen_vat_return_by_offset,
    reverse_vat_settlement,
    refresh_vat_return,
    seed_tax_codes,
    seed_wht_rates,
    settle_vat_return,
    settle_vat_return_by_offset,
    submit_vat_return,
    vat_preview,
    withholding_tax_report,
)

READ = ("tax", "view")
MANAGE = ("tax", "manage")
# قيم علم التأكيد المقبولة في جسم الطلب — نفس قيم core.confirmations.
_TRUE_FLAGS = {"1", "true", "yes"}


class _CompanyWideSettingsMixin:
    """أكواد الضرائب ونسب الخصم إعداد للشركة كلها لا للفرع.

    القراءة تبقى بصلاحية tax:view وحدها (المحاسب الفرعي يحتاجها)، أما
    الكتابة فتغيّر ضريبة كل الفروع، فلا تكفيها tax:manage: تُشترط نفس
    علامة النطاق المستخدمة في الإعدادات المحاسبية (كل الفروع/مدير الشركة).
    """

    settings_action = "تعديل إعدادات الضرائب"
    # نوع المورد في سجل التدقيق وحقوله: تضبطه الواجهات التي تعدّل إعدادًا
    # ضريبيًا حسّاسًا (كود ضريبي/نسبته، نسبة خصم منبع). القيمة None تعني
    # أن المسار له تدقيقه الخاص (إقرارات القيمة المضافة).
    audit_resource_type = None
    audit_fields = ()

    def _assert_company_wide_settings(self, action=None):
        assert_company_wide_admin(
            self.request.user,
            self.get_company(),
            action=action or self.settings_action,
        )

    def _audit_settings_change(self, action, instance, *, before=None):
        """سطر تدقيق لإعداد ضريبي: من عدّل، ومتى، وما تغيّر (قبل ← بعد)."""
        if not self.audit_resource_type:
            return None
        details = {"event": f"{self.audit_resource_type}_{action}"}
        if action == "update":
            changes = audit_changes(before or {}, audit_values(instance, self.audit_fields))
            if not changes:
                return None
            details["changes"] = changes
        else:
            details["snapshot"] = audit_values(instance, self.audit_fields)
        return log_action(
            user=self.request.user,
            company=getattr(instance, "company", None) or self.get_company(),
            action=action,
            resource_type=self.audit_resource_type,
            object_id=instance.pk,
            label=str(instance),
            details={
                **details,
                "actor_id": self.request.user.pk,
                "actor_username": self.request.user.username,
            },
        )

    def perform_create(self, serializer):
        self._assert_company_wide_settings()
        instance = serializer.save(company=self.get_company())
        self._audit_settings_change("create", instance)

    def perform_update(self, serializer):
        self._assert_company_wide_settings()
        before = audit_values(serializer.instance, self.audit_fields)
        instance = serializer.save()
        self._audit_settings_change("update", instance, before=before)

    def perform_destroy(self, instance):
        self._assert_company_wide_settings("حذف إعدادات الضرائب")
        self._audit_settings_change("delete", instance)
        instance.delete()


class TaxCodeViewSet(_CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    # شاشة عامة: كل بلد يُدخل أكواده الضريبية (أكواد مصر تُبذر لمصر وحدها،
    # وأكواد أي بلد آخر تُدخل يدويًا) — ليست بندًا مرتبطًا ببلد.
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = TaxCode.objects.all()
    serializer_class = TaxCodeSerializer
    # النسبة والسرطان يحددان ضريبة كل فاتورة: تعديلهما حدث تدقيقي.
    audit_resource_type = "tax_code"
    audit_fields = (
        "company_id",
        "code",
        "name",
        "rate",
        "category",
        "is_recoverable",
        "valid_from",
        "valid_to",
        "is_active",
    )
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

    def perform_destroy(self, instance):
        """الكود المستخدم في مستندات مرحّلة لا يُحذف — يُوقف بدل الحذف."""
        from rest_framework.exceptions import ValidationError as DRFValidationError

        from .services import assert_tax_code_treatment_editable

        try:
            assert_tax_code_treatment_editable(instance, changes_treatment=False)
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from None
        super().perform_destroy(instance)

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


class WithholdingTaxRateViewSet(
    CountryFeatureViewMixin, _CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """نسب خصم المنبع — بند مصري: شركة غير مصرية تُرفض على السيرفر (400)."""

    country_feature = "withholding"
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = WithholdingTaxRate.objects.all()
    serializer_class = WithholdingTaxRateSerializer
    audit_resource_type = "withholding_tax_rate"
    audit_fields = ("company_id", "name", "rate", "is_active")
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


class VatReturnViewSet(CountryFeatureViewMixin, _CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """إقرارات القيمة المضافة — بند مصري: شركة غير مصرية تُرفض (400).

    قراءة بصلاحية tax:view، وكتابة لصاحب نطاق الشركة كلها.

    الإقرار يخص الشركة كلها (مفتاح الفترة واحد لكل الشركة، وأرقامه من
    فواتير كل الفروع، وسجل تقديمه يغلق الفترة على المصلحة للشركة)، فلا
    تكفيه tax:manage وحدها: محاسب فرع واحد بها كان يقدّم/يسوّي/يحذف
    إقرار الشركة كلها. نفس شرط أكواد الضرائب ونسب الخصم
    (assert_company_wide_admin): صلاحية كل الفروع أو مدير الشركة.
    """

    country_feature = "vat_return"
    settings_action = "تعديل إقرار القيمة المضافة"
    # تعديل المسودة وحذفها لهما تدقيقهما هنا (قبل ← بعد في التعديل،
    # ولقطة كاملة في الحذف). الإنشاء والتقديم والتسوية يسجّلها tax.services
    # نفسها، فلا تُكرَّر هنا.
    audit_resource_type = "vat_return"
    audit_fields = (
        "period_key",
        "period_start",
        "period_end",
        "status",
        "opening_balance",
        "output_tax",
        "input_tax",
        "adjustment",
        "adjustment_reason",
        "net_payable",
    )
    queryset = (
        VatReturn.objects.select_related("settlement_entry", "filed_record")
        .prefetch_related("payments__treasury_account", "payments__treasury_transaction__journal_entry")
        .all()
    )

    def initial(self, request, *args, **kwargs):
        """قراءة الإقرار أيضًا على مستوى الشركة كلها، لا دور فرع.

        الإقرار مستند قانوني على الشركة (مفتاح الفترة واحد وأرقامه من
        فواتير كل الفروع)، فمستخدم مربوط بفرع لا يراه ولا يمعاينه — قرار
        صاحب النظام. الكتابة تبقى محروسة بـassert_company_wide_admin.
        """
        super().initial(request, *args, **kwargs)
        if not can_view_all_branches(request.user, self.get_company()):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("إقرار القيمة المضافة مستند على مستوى الشركة كلها — يحتاج صلاحية كل الفروع.")

    serializer_class = VatReturnSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "preview": READ,
        # تصدير شيت مصلحة الضرائب قراءة: يبني ملفًا من أرقام الإقرار
        # نفسها ولا يغيّر أي حالة.
        "eta_file": READ,
        "eta_check": READ,
        "refresh": MANAGE,
        "submit": MANAGE,
        "amend": MANAGE,
        "amendments": READ,
        "settle": MANAGE,
        "reverse_settlement": MANAGE,
        "pay": MANAGE,
        "cancel_payment": MANAGE,
        "offset": MANAGE,
        # فتح إقرار مقفل مقابل رصيد دائن: صلاحية مستقلة عن manage — إلغاء
        # قرار محاسبي سبق الإقرار عنه.
        "reopen_offset": ("tax", "vat_reopen_offset"),
    }

    def create(self, request, *args, **kwargs):
        """إنشاء إقرار مسودة عن شهر: {period_start, period_end}."""
        self._assert_company_wide_settings("إنشاء إقرار القيمة المضافة")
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
        أرقامه بعد التقديم (الكائن المجلوب قد يكون قديم الحالة).

        التسوية بلا سبب مرفوضة: السبب هو ما يُسجَّل في التدقيق عند
        التقديم تفسيرًا لفرق الأرقام، فتسوية صامتة تترك فرقًا بلا
        تفسير في سجل لا يُعدَّل بعد التقديم."""
        self._assert_company_wide_settings("تعديل إقرار القيمة المضافة")
        instance = self.get_object()
        allowed = {"adjustment", "adjustment_reason"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        with transaction.atomic():
            locked = VatReturn.objects.select_for_update().get(pk=instance.pk)
            if locked.status != VatReturn.Status.DRAFT:
                return Response({"detail": "لا يمكن تعديل إقرار مقدَّم."}, status=status.HTTP_400_BAD_REQUEST)
            serializer = self.get_serializer(locked, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            # القيم بعد الدمج مع المحفوظ: تسوية سالبة/موجبة قائمة بالفعل
            # ومسح سببها في الطلب نفسه مرفوض أيضًا، لا إرسال التسوية وحدها.
            adjustment = serializer.validated_data.get("adjustment", locked.adjustment)
            reason = serializer.validated_data.get("adjustment_reason", locked.adjustment_reason)
            if adjustment != 0 and not (reason or "").strip():
                return Response(
                    {"detail": "سبب التسوية إلزامي عند وجود مبلغ تسوية."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            from .services import vat_net_payable

            before = audit_values(locked, self.audit_fields)
            serializer.save()
            # نفس معادلة المعاينة وإعادة الحساب، ومنها الرصيد الافتتاحي:
            # حسابها هنا بلا الافتتاحي كان يحفظ صافيًا أقل من الصحيح.
            # الحركات الأخرى على 2100 داخل الفترة جزء من الصافي كما في
            # إعادة الحساب (services: adjustment + other_movements)؛
            # إغفالها هنا كان يحفظ صافيًا أقل من الصحيح (1,500 بدل 2,000).
            locked.net_payable = vat_net_payable(
                locked.output_tax,
                locked.input_tax,
                locked.opening_balance,
                locked.adjustment + locked.other_movements,
            )
            locked.save(update_fields=["net_payable"])
            # سطر تدقيق بالقيم القديمة والجديدة: تعديل مسودة بلا أثر كان
            # يترك فرقًا أو سببًا مغيَّرًا بلا سجل يفسّره عند التقديم.
            self._audit_settings_change("update", locked, before=before)
            return Response(self.get_serializer(locked).data)

    def perform_destroy(self, instance):
        """الحذف للمسودة وحدها.

        الإقرار المقدَّم له سجل تقديم في التقويم الضريبي (يُبقي الفترة
        مقدَّمة) وقيد تسوية إن سُوّي، وحذفه يترك السجل والقيد معلَّقين
        بلا مستند يفسّرهما — فلا يُحذف إلا ما لم يُقدَّم. القفل يعيد
        قراءة الحالة من الصف: تقديم متزامن سبق الحذف يجعل الحالة
        SUBMITTED فلا يُحذف إقرار قُدّم للتو."""
        self._assert_company_wide_settings("حذف إقرار القيمة المضافة")
        with transaction.atomic():
            locked = VatReturn.objects.select_for_update().get(pk=instance.pk)
            if locked.status != VatReturn.Status.DRAFT:
                raise ValidationError({"detail": "لا يمكن حذف إقرار مقدَّم — الحذف للمسودة وحدها."})
            # اللقطة قبل الحذف: الصف يختفي فلا يُقرأ بعده.
            self._audit_settings_change("delete", locked)
            locked.delete()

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
        payload = vat_preview(company, period_start, period_end)
        # الإقرار على مستوى الشركة كلها (لا فرع)، فالترويسة "كل الفروع".
        exported = export_response(request, payload, "vat-return", company=company, branch=None)
        return exported if exported is not None else Response(payload)

    @action(detail=True, methods=["get"], url_path="eta-file")
    def eta_file(self, request, pk=None):
        """شيت مصلحة الضرائب (نموذج ١٠) جاهزًا للرفع: ?kind=sales|purchase.

        الملف يُبنى من فواتير الفترة نفسها التي بُني منها الإقرار، بلا أي
        تغيير في الحساب؛ وأرقامه تطابَق مع أرقام الإقرار في eta_check.
        """
        vat_return = self.get_object()
        company = self.get_company()
        kind = (request.query_params.get("kind") or "sales").strip().lower()
        if kind not in ("sales", "purchase"):
            return Response(
                {"detail": "نوع الملف غير صحيح — sales أو purchase."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if kind == "sales":
            content, collected = build_sales_file(company, vat_return.period_start, vat_return.period_end)
            filename = sales_file_name(vat_return.period_key)
        else:
            content, collected = build_purchase_file(company, vat_return.period_start, vat_return.period_end)
            filename = purchase_file_name(vat_return.period_key)
        log_action(
            user=request.user,
            company=company,
            action="export",
            resource_type="vat_eta_file",
            label=f"تنزيل شيت مصلحة الضرائب ({kind}) لإقرار {vat_return.period_key}",
            details={
                "kind": kind,
                "period_key": vat_return.period_key,
                "rows": collected["count"],
                "tax": str(collected["totals"]["tax"]),
            },
        )
        response = HttpResponse(content, content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=["get"], url_path="eta-check")
    def eta_check(self, request, pk=None):
        """مطابقة ملفات الشيت مع أرقام الإقرار، وسبب كل فرق (للشاشة)."""
        vat_return = self.get_object()
        return Response(reconcile_eta(self.get_company(), vat_return))

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        """إعادة ملء مسودة من الفواتير المرحّلة (مع الاحتفاظ بالتسوية)."""
        self._assert_company_wide_settings("تحديث إقرار القيمة المضافة")
        instance = self.get_object()
        try:
            refresh_vat_return(instance)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        self._assert_company_wide_settings("تقديم إقرار القيمة المضافة")
        instance = self.get_object()
        try:
            submit_vat_return(instance, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["get"])
    def amendments(self, request, pk=None):
        """تعديلات الإقرار — الأحدث أولًا."""
        instance = self.get_object()
        rows = instance.amendments.select_related("difference_account").order_by("-id")
        return Response(VatReturnAmendmentSerializer(rows, many=True).data)

    @action(detail=True, methods=["post"])
    def amend(self, request, pk=None):
        """إقرار معدّل: {corrected_net_payable, reason, difference_account}.

        يسجّل الرقم الصحيح ويقيّد الفرق عن آخر رقم مُعلن وحده؛ الأصلي لا يُمسّ.
        """
        self._assert_company_wide_settings("تعديل إقرار القيمة المضافة")
        instance = self.get_object()
        account_id = request.data.get("difference_account")
        if not account_id:
            return Response({"detail": "حساب فرق الإقرار إلزامي."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            account = ChartOfAccount.objects.get(pk=account_id, company=instance.company)
        except ChartOfAccount.DoesNotExist:
            return Response(
                {"detail": "حساب فرق الإقرار غير موجود في دليل حسابات الشركة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            amendment = amend_vat_return(
                instance,
                corrected_net_payable=request.data.get("corrected_net_payable"),
                reason=request.data.get("reason", ""),
                difference_account=account,
                user=request.user,
                entry_date=datetime.date.fromisoformat(request.data["entry_date"])
                if request.data.get("entry_date")
                else None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(VatReturnAmendmentSerializer(amendment).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        """تسوية إقرار مقدَّم: {treasury_account, settlement_date} — دفع
        المستحق أو استرداد الرصيد الدائن بتاريخ التسوية الفعلي."""
        self._assert_company_wide_settings("تسوية إقرار القيمة المضافة")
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
            settle_vat_return(
                instance,
                treasury_account=account,
                settlement_date=settlement_date,
                # تسوية جزئية: مبلغ اختياري ≤ المتبقي على الإقرار. بلا
                # مبلغ تُسوَّى كل المستحق كما كان.
                amount=request.data.get("amount"),
                user=request.user,
                # تأكيد الرصيد السالب يُمرَّر من الطلب نفسه (كما في دفع
                # المورّد): وسيط core.confirmations يقرأ الترويسة أو جسم
                # JSON وحدهما، فيضيع التأكيد القادم في جسم form-encoded
                # وتُرفض التسوية برغم موافقة المستخدم الصريحة. غير
                # المؤكَّد يبقى None فيعمل الوسيط كما هو.
                confirm_negative_treasury=(
                    True if str(request.data.get("confirm_negative_treasury")).strip().lower() in _TRUE_FLAGS else None
                ),
                # استرداد الرصيد الدائن إجراء صريح لا افتراضي: بلا هذا
                # العلم يُرحّل الرصيد افتتاحيًا للشهر التالي ولا يخرج نقدًا.
                allow_credit_refund=str(request.data.get("allow_credit_refund")).strip().lower() in _TRUE_FLAGS,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def reopen_offset(self, request, pk=None):
        """فتح إقرار أُقفل مقابل رصيد دائن (OFFSET) بسبب مكتوب.

        لا يُرحّل قيدًا ولا يمسّ 2100: المقاصة قرار لا سداد، ففتحها إلغاء
        قرار وإعادة الحالة المشتقة من الدفعات الحيّة.
        """
        self._assert_company_wide_settings("فتح إقرار مقفل مقابل رصيد دائن")
        instance = self.get_object()
        try:
            reopen_vat_return_by_offset(instance, reason=request.data.get("reason"), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def reverse_settlement(self, request, pk=None):
        """عكس تسوية إقرار مقدَّم — الحركة والقيد والتسوية اليدوية معًا."""
        self._assert_company_wide_settings("عكس تسوية إقرار القيمة المضافة")
        instance = self.get_object()
        try:
            reverse_vat_settlement(instance, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """سداد جزئي (أو كامل) لإقرار مقدَّم:
        {amount, treasury_account, payment_date, note}.

        الدفعة تُنسب لهذا الإقرار وحده؛ الزيادة على المتبقي مرفوضة،
        والإقفال المالي لا يقع قبل تمام السداد.
        """
        self._assert_company_wide_settings("سداد إقرار القيمة المضافة")
        instance = self.get_object()
        raw_date = request.data.get("payment_date") or request.data.get("settlement_date")
        try:
            payment_date = datetime.date.fromisoformat(str(raw_date))
        except (TypeError, ValueError):
            return Response({"detail": "تاريخ السداد غير صحيح (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=instance.company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(account, branch_from_request(request))
        try:
            pay_vat_return(
                instance,
                amount=request.data.get("amount"),
                treasury_account=account,
                payment_date=payment_date,
                user=request.user,
                confirm_negative_treasury=(
                    True if str(request.data.get("confirm_negative_treasury")).strip().lower() in _TRUE_FLAGS else None
                ),
                note=request.data.get("note", ""),
            )
        except (ValueError, ValidationError) as exc:
            detail = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"], url_path="cancel-payment")
    def cancel_payment(self, request, pk=None):
        """إلغاء دفعة سداد: {payment_id, reason} — عكس قيدها وإرجاع المتبقي."""
        self._assert_company_wide_settings("إلغاء دفعة إقرار القيمة المضافة")
        instance = self.get_object()
        try:
            payment = instance.payments.get(pk=request.data.get("payment_id"))
        except (VatReturnPayment.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الدفعة غير موجودة على هذا الإقرار."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            cancel_vat_payment(payment, reason=request.data.get("reason"), user=request.user)
        except (ValueError, ValidationError) as exc:
            detail = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)

        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"])
    def offset(self, request, pk=None):
        """إقفال إقرار مقدَّم مقابل رصيد دائن ناتج عن عكس: {reason}.

        إجراء صريح بلا حركة نقدية — يظهر فقط حين لا يغطي 2100 المستحق
        (رصيد صفر أو دائن بعد عكس مستند سبق إعلانه). القيد لا يُرحَّل
        لأن الدفتر صافٍ أصلًا؛ الأثر: حالة OFFSET + السبب + التدقيق.
        """
        self._assert_company_wide_settings("إقفال إقرار القيمة المضافة مقابل رصيد دائن")
        instance = self.get_object()
        try:
            settle_vat_return_by_offset(instance, reason=request.data.get("reason"), user=request.user)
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
        # بند مصري: تقرير خصم المنبع لا يُقدَّم لشركة غير مصرية.
        blocked = country_feature_block(company, "withholding")
        if blocked is not None:
            return blocked
        try:
            date_from = datetime.date.fromisoformat(request.query_params.get("date_from", ""))
            date_to = datetime.date.fromisoformat(request.query_params.get("date_to", ""))
        except ValueError:
            return Response({"detail": "تواريخ الفترة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        branch = report_branch_from_request(request)
        payload = withholding_tax_report(company, date_from, date_to, branch=branch)
        exported = export_response(request, payload, "wht-report", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class VatFilingPenaltyPolicyView(APIView):
    """سياسة غرامة تأخير تقديم الإقرار: قراءة وتحديث لشركة الطلب.

    GET بلا سياسة مضبوطة يرجّع أصفارًا (لا غرامة) — الشاشة تعرض القيم
    الحالية وتُحدّثها بـPUT. تعديل السياسة حدث تدقيقي (أرقام قانون).
    """

    permission_map = {"get": READ, "put": MANAGE, "patch": MANAGE}

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        policy = VatFilingPenaltyPolicy.objects.filter(company=company).first()
        if policy is None:
            return Response(
                {
                    "company": company.pk,
                    "fixed_amount": "0.00",
                    "percent_per_month": "0.000",
                    "expense_account": None,
                    "expense_account_name": None,
                    "payable_account": None,
                    "payable_account_name": None,
                }
            )
        return Response(VatFilingPenaltyPolicySerializer(policy).data)

    def put(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        policy = VatFilingPenaltyPolicy.objects.filter(company=company).first()
        serializer = VatFilingPenaltyPolicySerializer(policy, data=request.data, partial=policy is not None)
        serializer.is_valid(raise_exception=True)
        saved = serializer.save(company=company)
        for field, label in (("expense_account", "مصروف غرامات التأخير"), ("payable_account", "غرامات مستحقة للمصلحة")):
            account = getattr(saved, field, None)
            if account is not None and account.company_id != company.pk:
                raise ValidationError({field: f"حساب {label} تابع لشركة أخرى."})
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="vat_filing_penalty_policy",
            object_id=saved.pk,
            label="سياسة غرامة تأخير الإقرار",
            details={
                "fixed_amount": str(saved.fixed_amount),
                "percent_per_month": str(saved.percent_per_month),
            },
        )
        return Response(VatFilingPenaltyPolicySerializer(saved).data)


class WhtSettlementViewSet(_CompanyWideSettingsMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مستندات تسوية خصم المنبع: إنشاء لقطة الفترة، ثم سداد جزئي/كامل.

    الفترة شهرية ومستندها واحد لكل شركة (قيد وحدة)، والتسوية تخص الشركة
    كلها لأن الخصم على فواتير كل الفروع ورصيد 2130 واحد.
    """

    settings_action = "تسوية خصم المنبع"
    # المستند لقطة فترة صادرة لا تُعاد حسابها: لا تحديث بعد الإنشاء. كان
    # PUT/PATCH يُوجَّه إلى تحديث عام غير مسجَّل في permission_map فيرد 403
    # «ليس لديك صلاحية» لأي مدير؛ الصواب 405 «الطريقة غير مدعومة».
    http_method_names = ["get", "post", "delete", "head", "options"]
    serializer_class = WhtSettlementSerializer
    queryset = (
        WhtSettlement.objects.select_related("company")
        .prefetch_related("lines", "payments__treasury_account", "payments__treasury_transaction__journal_entry")
        .all()
    )
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        # المساران يُوجَّهان إلى تحديث عام لا وجود له في المستند؛ يُسجَّلان
        # هنا كي يصل حائز الصلاحية إلى 405 الصريحة بدل 403 المضللة.
        "update": MANAGE,
        "partial_update": MANAGE,
        "pay": MANAGE,
        "cancel_payment": MANAGE,
        "destroy": MANAGE,
    }

    def create(self, request, *args, **kwargs):
        self._assert_company_wide_settings("إنشاء تسوية خصم المنبع")
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            period_start = datetime.date.fromisoformat(request.data.get("period_start", ""))
            period_end = datetime.date.fromisoformat(request.data.get("period_end", ""))
        except ValueError:
            return Response({"detail": "تواريخ الفترة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            obj = create_wht_settlement(
                company, period_start, period_end, user=request.user, notes=request.data.get("notes", "")
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(obj).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        """الحذف للمسودة بلا أي دفعة — مستند سُدّد منه شيء لا يُحذف."""
        self._assert_company_wide_settings("حذف تسوية خصم المنبع")
        with transaction.atomic():
            locked = WhtSettlement.objects.select_for_update().get(pk=instance.pk)
            if locked.payments.exists():
                raise ValidationError({"detail": "لا يُحذف مستند سُدّد منه أي مبلغ — أبقِه للأثر."})
            locked.delete()

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """سداد المستند: {amount, treasury_account, payment_date, note}."""
        self._assert_company_wide_settings("سداد تسوية خصم المنبع")
        instance = self.get_object()
        try:
            payment_date = datetime.date.fromisoformat(str(request.data.get("payment_date")))
        except (TypeError, ValueError):
            return Response({"detail": "تاريخ السداد غير صحيح (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=instance.company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(account, branch_from_request(request))
        try:
            pay_wht_settlement(
                instance,
                amount=request.data.get("amount"),
                treasury_account=account,
                payment_date=payment_date,
                user=request.user,
                confirm_negative_treasury=(
                    True if str(request.data.get("confirm_negative_treasury")).strip().lower() in _TRUE_FLAGS else None
                ),
                note=request.data.get("note", ""),
            )
        except (ValueError, ValidationError) as exc:
            detail = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=["post"], url_path="cancel-payment")
    def cancel_payment(self, request, pk=None):
        """إلغاء دفعة سداد: {payment_id, reason} — عكس قيدها وإرجاع المتبقي."""
        self._assert_company_wide_settings("إلغاء دفعة تسوية خصم المنبع")
        instance = self.get_object()
        try:
            payment = instance.payments.get(pk=request.data.get("payment_id"))
        except (WhtSettlementPayment.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الدفعة غير موجودة على هذا المستند."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            cancel_wht_settlement_payment(payment, reason=request.data.get("reason"), user=request.user)
        except (ValueError, ValidationError) as exc:
            detail = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)
