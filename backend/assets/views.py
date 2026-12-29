"""واجهات الأصول الثابتة — كل ViewSet يعلن permission_map لموديول assets."""

import functools

from accounting.models import JournalEntry
from core.document_guards import assert_not_treasury_linked
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import CharField, OuterRef, Q, Subquery
from django.db.models.functions import Cast
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audit_values, log_model_change
from core.list_filters import filter_by_date_range, filter_by_status
from reports.exporting import export_response
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    assert_treasury_in_branch,
    branch_from_request,
    branch_read_scope,
    can_view_all_branches,
    fill_branch,
    scope_branch_read,
    write_branch_from_request,
)
from permissions.permissions import ModulePermission

from .models import (
    Asset,
    AssetAdjustment,
    AssetCategory,
    AssetComponent,
    AssetCount,
    AssetDepreciation,
    AssetDisposal,
    AssetImpairmentReversal,
    AssetInsuranceClaim,
    AssetMovement,
    AssetPhysicalInventory,
    AssetProduction,
    AssetReplacement,
)
from .serializers import (
    AssetAdjustmentReversalDocumentSerializer,
    AssetAdjustmentReversalSerializer,
    AssetAcquireInvoiceSerializer,
    AssetAdjustmentSerializer,
    AssetCategorySerializer,
    AssetChangeEstimateSerializer,
    AssetComponentSerializer,
    AssetCountCreateSerializer,
    AssetCountMarkLineSerializer,
    AssetDepreciationRunSerializer,
    AssetCountLineSerializer,
    AssetCountSerializer,
    AssetDepreciationSerializer,
    AssetDisposeComponentSerializer,
    AssetDisposeSerializer,
    AssetEstimateChangeSerializer,
    AssetDisposalSerializer,
    AssetImpairSerializer,
    AssetImpairmentReversalCreateSerializer,
    AssetImpairmentReversalSerializer,
    AssetInsuranceApproveSerializer,
    AssetInsuranceClaimCreateSerializer,
    AssetInsuranceCollectSerializer,
    AssetInsuranceReverseCollectionSerializer,
    AssetInsuranceSettleSerializer,
    AssetInsuranceClaimSerializer,
    AssetMovementCreateSerializer,
    AssetMovementSerializer,
    AssetPhysicalInventoryCreateSerializer,
    AssetPhysicalLineMarkSerializer,
    AssetPhysicalLineResolveSerializer,
    AssetPhysicalInventoryLineSerializer,
    AssetPhysicalInventorySerializer,
    AssetProductionCreateSerializer,
    AssetProductionSerializer,
    AssetReplaceComponentSerializer,
    AssetReversalDateSerializer,
    AssetReplacementSerializer,
    AssetRevalueSerializer,
    AssetSerializer,
    AssetTreasuryActionSerializer,
)
from .services import (
    sync_category_accounts_to_assets,
    unlinked_asset_accounts,
    ASSET_ACCOUNT_ROOTS,
    acquire_asset_cash,
    acquire_asset_via_invoice,
    cancel_asset_acquisition,
    cancel_asset_movement,
    change_asset_estimate,
    complete_asset_count,
    approve_insurance_claim,
    collect_insurance_claim,
    create_impairment_reversal,
    create_insurance_claim,
    complete_asset_movement,
    reverse_asset_movement,
    complete_physical_inventory,
    count_summary,
    create_asset_count,
    create_asset_movement,
    create_physical_inventory,
    depreciation_schedule,
    dispose_asset,
    dispose_component,
    movement_history,
    physical_inventory_summary,
    post_impairment_reversal,
    prime_asset_list_values,
    record_impairment,
    record_production,
    reject_insurance_claim,
    record_revaluation,
    register_reconciliation,
    register_report,
    replace_component,
    reverse_disposal,
    reverse_asset_adjustment,
    reverse_impairment_reversal,
    reverse_insurance_approval,
    reverse_insurance_collection,
    reverse_replacement,
    resolve_physical_line,
    run_monthly_depreciation,
    seed_asset_categories,
    update_physical_line,
    dispute_insurance_claim,
    settle_insurance_claim,
)

READ = ("assets", "view")

# بيانات الأصل الأساسية التي يُتتبَّع تعديلها في سجل التدقيق (قديم ← جديد).
# حركات الاقتناء والإهلاك والاستبعاد تُسجَّل في assets/services.py، لكنها
# سجل حركات لا يُظهر من غيّر اسم الأصل أو موقعه أو عهدته أو بياناته.
_ASSET_MASTER_AUDIT_FIELDS = (
    "code",
    "name_ar",
    "description",
    "branch",
    "category",
    "location",
    "custodian",
    "serial_number",
    "acquisition_date",
    "depreciation_start_date",
    "original_cost",
    "salvage_value",
    "useful_life_months",
    "depreciation_method",
    "declining_rate",
    "total_units",
    "insurance_company",
    "insurance_policy_no",
    "insurance_expiry",
    "asset_account",
    "accumulated_depreciation_account",
    "depreciation_expense_account",
    "disposal_gain_account",
    "disposal_loss_account",
    "status",
)

# حقول فئة الأصل التي يُتتبَّع تعديلها: الفئة تحدد الحسابات الافتراضية
# للأصل، فتغييرها تغيير إداري يجب أن يُعرف فاعله.
_ASSET_CATEGORY_AUDIT_FIELDS = (
    "code",
    "name_ar",
    "asset_account",
    "accumulated_depreciation_account",
    "depreciation_expense_account",
    "disposal_gain_account",
    "disposal_loss_account",
    "is_active",
)


def _assert_treasury_branch(view, treasury_id):
    """حساب الخزينة المرسل يجب أن يكون داخل الفرع النشط للطلب.

    الـViewSet مصفّى بالفرع، لكن رقم حساب الخزينة يأتي من جسم الطلب:
    مستخدم فرع يرسل حساب خزينة فرع آخر كان يحرّك رصيده بينما يُنسب
    القيد لفرع المستند. الحساب بلا فرع (قديم) يبقى متاحًا كما في
    مسار حركات الخزينة نفسه.
    """
    if not treasury_id:
        return
    from treasury.models import TreasuryAccount as TreasuryAccountModel

    try:
        account = TreasuryAccountModel.objects.filter(pk=treasury_id, company=view.get_company()).first()
    except (TypeError, ValueError):
        account = None
    if account is None:
        raise DRFValidationError({"detail": "حساب الخزينة غير موجود."})
    assert_treasury_in_branch(account, branch_from_request(view.request))


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


class AssetCategoryViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """فئات الأصول: كيان على مستوى الشركة كلها بلا حقل فرع.

    الفئة تحمل الحسابات الافتراضية (أصل/مجمع/مصرف/ربح/خسارة استبعاد)
    لكل الفروع، فتعديلها أو تعطيلها من مستخدم فرعي يمسّ اقتناء وإهلاك
    أصول الشركة كلها. لذلك الكتابة عليها تحتاج صلاحية كل الفروع —
    نفس قاعدة الموازنات ومراكز التكلفة وقوائم الأسعار (CompanyWideWriteMixin)،
    والقراءة تبقى كما هي.
    """

    settings_action = "تعديل فئات الأصول (كيان على مستوى الشركة)"
    queryset = AssetCategory.objects.all()
    serializer_class = AssetCategorySerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
        "sync_accounts": ("assets", "edit"),
        "unlinked": READ,
        "adopt": ("assets", "create"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if company is not None:
            seed_asset_categories(company)
        return qs

    @action(detail=False, methods=["get"])
    def unlinked(self, request):
        """حسابات دليل في شجرة الأصول بلا فئة أصول تربطها."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(unlinked_asset_accounts(company))

    @action(detail=False, methods=["post"])
    def adopt(self, request):
        """إنشاء فئة أصول من حساب دليل غير مربوط (فردي أو «ربط الكل»)."""
        self.assert_company_wide_write("إنشاء فئة أصول (كيان على مستوى الشركة)")
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.models import ChartOfAccount

        if request.data.get("all"):
            rows = unlinked_asset_accounts(company)
        else:
            account = (
                ChartOfAccount.objects.filter(pk=request.data.get("account"), company=company).first()
                if request.data.get("account")
                else None
            )
            if account is None:
                return Response({"detail": "حساب الدليل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            field = request.data.get("field")
            if field not in ASSET_ACCOUNT_ROOTS:
                return Response({"detail": "حدّد الحقل الذي يُربط به الحساب."}, status=status.HTTP_400_BAD_REQUEST)
            rows = [{"id": account.pk, "code": account.code, "name_ar": account.name_ar, "field": field}]
        created, linked, already, payload = [], [], [], []
        for row in rows:
            account = ChartOfAccount.objects.get(pk=row["id"])
            category, is_new = AssetCategory.objects.get_or_create(
                company=company,
                code=f"cat-{account.code}"[:32],
                defaults={"name_ar": row["name_ar"], row["field"]: account},
            )
            if is_new:
                log_model_change(
                    instance=category,
                    fields=_ASSET_CATEGORY_AUDIT_FIELDS,
                    action="create",
                    resource_type="asset_category",
                    user=request.user,
                    label=f"{category.code} — {category.name_ar}",
                )
                created.append(category)
            elif getattr(category, f"{row['field']}_id", None) != account.pk:
                # الفئة موجودة بالكود من قبل (فئة أنشأها المستخدم بنفس الكود،
                # أو حسابان يتساويان بعد قص الكود على ٣٢ حرفًا). الحقل يُربط
                # فعلاً هنا بدل ما الطلب يقول «تم الربط» وهو لم يربط شيئًا.
                before = audit_values(category, _ASSET_CATEGORY_AUDIT_FIELDS)
                setattr(category, row["field"], account)
                category.save(update_fields=[row["field"]])
                log_model_change(
                    instance=category,
                    fields=_ASSET_CATEGORY_AUDIT_FIELDS,
                    action="update",
                    resource_type="asset_category",
                    user=request.user,
                    label=f"{category.code} — {category.name_ar}",
                    before=before,
                )
                linked.append(category)
            else:
                already.append(category)
            payload.append(AssetCategorySerializer(category, context=self.get_serializer_context()).data)
        if not payload:
            return Response({"detail": "لا توجد حسابات غير مربوطة."}, status=status.HTTP_400_BAD_REQUEST)
        if not linked and not created:
            # كل الصفوف كانت مربوطة بالحساب نفسه بالفعل: لا تغيير حدث، ولا
            # يصح أن يقرأ المستخدم «تم ربط الحساب» على لا شيء.
            return Response(
                {"detail": ("الحساب مربوط بالفئة «" + already[0].name_ar + "» بالفعل — مفيش حاجة اتغيرت.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(payload, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="sync-accounts")
    def sync_accounts(self, request, pk=None):
        """مزامنة حسابات الفئة على أصولها (زر المزامنة اليدوي).

        افتراضيًا يحدّث الأصول التي ورثت حسابات الفئة فقط ويترك المحددة
        يدويًا ويخبر بعددها؛ force=true يفرضها على الجميع بقرار صريح.
        """
        self.assert_company_wide_write("مزامنة حسابات فئة أصول على أصولها")
        category = self.get_object()
        before = audit_values(category, _ASSET_CATEGORY_AUDIT_FIELDS)
        result = sync_category_accounts_to_assets(category, force=bool(request.data.get("force")))
        # الفئة نفسها لم تتغيّر بالمزامنة، لكن الحدث يُسجَّل بفاعله: تعديل
        # حسابات أصولها إجراء إداري يجب أن يُعرف صاحبه.
        log_model_change(
            instance=category,
            fields=_ASSET_CATEGORY_AUDIT_FIELDS,
            action="update",
            resource_type="asset_category",
            user=request.user,
            label=f"{category.code} — {category.name_ar}",
            before=before,
        )
        return Response(result)

    def perform_create(self, serializer):
        """إنشاء فئة يُسجَّل بلقطة كاملة وفاعل — كبيانات الأصل نفسها."""
        self.assert_company_wide_write("إنشاء فئة أصول (كيان على مستوى الشركة)")
        super().perform_create(serializer)
        category = serializer.instance
        log_model_change(
            instance=category,
            fields=_ASSET_CATEGORY_AUDIT_FIELDS,
            action="create",
            resource_type="asset_category",
            user=self.request.user,
            label=f"{category.code} — {category.name_ar}",
        )

    def perform_update(self, serializer):
        """تعديل الفئة يُسجَّل بالقيم القديمة والجديدة، ولا حدث إن لم يتغيّر شيء."""
        self.assert_company_wide_write("تعديل فئة أصول (كيان على مستوى الشركة)")
        before = audit_values(serializer.instance, _ASSET_CATEGORY_AUDIT_FIELDS)
        category = serializer.save()
        log_model_change(
            instance=category,
            fields=_ASSET_CATEGORY_AUDIT_FIELDS,
            action="update",
            resource_type="asset_category",
            user=self.request.user,
            label=f"{category.code} — {category.name_ar}",
            before=before,
        )

    def perform_destroy(self, instance):
        self.assert_company_wide_write("حذف فئة أصول (كيان على مستوى الشركة)")
        # المعرّف والوسم يُحفظان قبل الحذف لأن الصف يختفي بعده.
        category_id, company, label = instance.pk, instance.company, f"{instance.code} — {instance.name_ar}"
        super().perform_destroy(instance)
        log_model_change(
            instance=instance,
            fields=_ASSET_CATEGORY_AUDIT_FIELDS,
            action="delete",
            resource_type="asset_category",
            user=self.request.user,
            company=company,
            object_id=category_id,
            label=label,
        )


class AssetViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Asset.objects.select_related("category", "branch", "company").prefetch_related(
        "components", "depreciations"
    )
    serializer_class = AssetSerializer
    filter_backends = [SearchFilter]
    search_fields = ["code", "name_ar", "serial_number", "custodian", "category__name_ar"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
        "acquire_cash": ("assets", "post"),
        "acquire_invoice": ("assets", "post"),
        "cancel_acquisition": ("assets", "post"),
        "dispose": ("assets", "post"),
        "dispose_component": ("assets", "post"),
        "replace_component": ("assets", "post"),
        "record_production": ("assets", "post"),
        "impair": ("assets", "post"),
        "revalue": ("assets", "post"),
        "schedule": READ,
        "estimate_changes": READ,
        "change_estimate": ("assets", "post"),
        "movements": READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "acquisition_date")
        return self.apply_branch_filter(qs)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset()).prefetch_related(None).prefetch_related("components")
        page = self.paginate_queryset(queryset)
        assets = page if page is not None else list(queryset)
        prime_asset_list_values(assets, self.get_company())
        serializer = self.get_serializer(assets, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        """إنشاء أصل جديد يُسجَّل بلقطة كاملة وفاعل — قبل أي اقتناء."""
        # فرع الأصل: مستخدم محدود بفرع ينشئ في فرعه وحده.
        fill_branch(serializer, self)
        super().perform_create(serializer)
        asset = serializer.instance
        log_model_change(
            instance=asset,
            fields=_ASSET_MASTER_AUDIT_FIELDS,
            action="create",
            resource_type="asset",
            user=self.request.user,
            label=f"{asset.code} — {asset.name_ar}",
        )

    def _assert_branch_change_allowed(self, serializer):
        """نقل الأصل بين الفروع بحركة نقل لا بتعديل بياناته.

        مستخدم محدود بفرع لا ينقل أصله إلى فرع آخر بتعديل الحقل، وإلا
        صار التعديل طريقًا يلتف على حركة النقل وسجلها. صاحب branch:all
        يعمل كما كان.
        """
        new_branch = serializer.validated_data.get("branch")
        if new_branch is None or new_branch.pk == serializer.instance.branch_id:
            return
        if not can_view_all_branches(self.request.user, self.get_company()):
            raise DRFValidationError({"branch": "نقل الأصل إلى فرع آخر يكون بحركة نقل، لا بتعديل بيانات الأصل."})

    def perform_update(self, serializer):
        """تعديل بيانات الأصل الأساسية يُسجَّل بالقيم القديمة والجديدة.

        اللقطة تُؤخذ قبل الحفظ؛ والهوك لا يكتب حدثًا إن لم يتغيّر شيء فعلًا.
        """
        before = audit_values(serializer.instance, _ASSET_MASTER_AUDIT_FIELDS)
        self._assert_branch_change_allowed(serializer)
        asset = serializer.save()
        log_model_change(
            instance=asset,
            fields=_ASSET_MASTER_AUDIT_FIELDS,
            action="update",
            resource_type="asset",
            user=self.request.user,
            label=f"{asset.code} — {asset.name_ar}",
            before=before,
        )

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.is_acquired:
            raise DjangoValidationError("لا يمكن حذف أصل سُجّل اقتناؤه — استبعده بدلًا من ذلك.")
        if instance.depreciations.exists() or instance.disposals.exists():
            raise DjangoValidationError("لا يمكن حذف أصل له حركات إهلاك أو استبعاد.")
        # المعرّف والوسم يُحفظان قبل الحذف لأن الصف يختفي بعده.
        asset_id, company, label = instance.pk, instance.company, f"{instance.code} — {instance.name_ar}"
        super().perform_destroy(instance)
        log_model_change(
            instance=instance,
            fields=_ASSET_MASTER_AUDIT_FIELDS,
            action="delete",
            resource_type="asset",
            user=self.request.user,
            company=company,
            object_id=asset_id,
            label=label,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def acquire_cash(self, request, pk=None):
        """اقتناء نقدي من أي حساب خزينة/بنك نشط."""
        asset = self.get_object()
        serializer = AssetTreasuryActionSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        account = serializer.validated_data["treasury_account"]
        _assert_treasury_branch(self, account.pk)
        asset = acquire_asset_cash(asset, account.pk, user=request.user)
        return Response(self.get_serializer(asset).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="cancel-acquisition")
    def cancel_acquisition(self, request, pk=None):
        """إلغاء اقتناء نقدي: عكس حركة الخزينة وقيدها ثم حذف الأصل.

        الاقتناء بالفاتورة لا يُلغى من هنا: فاتورة المورّد مستند قائم
        يُعكس بمساره (إشعار دائن / إلغاء فاتورة).
        """
        asset = self.get_object()
        cancel_asset_acquisition(asset, user=request.user)
        asset.refresh_from_db()
        return Response(self.get_serializer(asset).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def acquire_invoice(self, request, pk=None):
        """اقتناء بفاتورة مورّد (تُنشأ الفاتورة وتُرحّل: مدين الأصل / دائن 2000)."""
        asset = self.get_object()
        serializer = AssetAcquireInvoiceSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        invoice = acquire_asset_via_invoice(
            asset,
            supplier=data["supplier"],
            invoice_number=data.get("invoice_number") or None,
            invoice_date=data.get("invoice_date"),
            amount=data["amount"],
            tax_rate=data.get("tax_rate"),
            user=request.user,
        )
        return Response(
            {"invoice": invoice.id, "number": invoice.number, "asset": self.get_serializer(self.get_object()).data}
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def dispose(self, request, pk=None):
        """استبعاد الأصل كله (قسط جزئي حتى التاريخ + قيد بربح/خسارة)."""
        asset = self.get_object()
        serializer = AssetDisposeSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data.get("treasury_account")
        _assert_treasury_branch(self, account.pk if account else None)
        disposal = dispose_asset(
            asset,
            disposal_date=data["disposal_date"],
            proceeds=data.get("proceeds") or "0",
            treasury_account_id=account.pk if account else None,
            user=request.user,
        )
        return Response(AssetDisposalSerializer(disposal).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def dispose_component(self, request, pk=None):
        """استبعاد مكوّن واحد (جزئيه + قيد تقاعده + مزامنة تكلفة الأصل)."""
        asset = self.get_object()
        serializer = AssetDisposeComponentSerializer(
            data=request.data, context={**self.get_serializer_context(), "asset": asset}
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data.get("treasury_account")
        _assert_treasury_branch(self, account.pk if account else None)
        disposal = dispose_component(
            asset,
            data["component"],
            disposal_date=data["disposal_date"],
            proceeds=data.get("proceeds") or "0",
            treasury_account_id=account.pk if account else None,
            user=request.user,
        )
        return Response(AssetDisposalSerializer(disposal).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def replace_component(self, request, pk=None):
        """استبدال مكوّن — يرحّل رجل الشراء (نقدي/فاتورة/ضمان) ثم التقاعد."""
        asset = self.get_object()
        serializer = AssetReplaceComponentSerializer(
            data=request.data, context={**self.get_serializer_context(), "asset": asset}
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data.get("treasury_account")
        _assert_treasury_branch(self, account.pk if account else None)
        replacement = replace_component(
            asset,
            data["old_component"],
            replacement_date=data["replacement_date"],
            new_code=data["new_code"],
            new_name=data["new_name"],
            new_cost=data["new_cost"],
            new_life_months=data["new_life_months"],
            new_salvage=data.get("new_salvage") or "0",
            purchase_source=data["purchase_source"],
            treasury_account_id=account.pk if account else None,
            supplier=data.get("supplier"),
            invoice_number=data.get("invoice_number") or None,
            warranty=bool(data.get("is_warranty")),
            valuation_amount=data.get("valuation_amount"),
            user=request.user,
        )
        return Response(AssetReplacementSerializer(replacement).data)

    @action(detail=True, methods=["get"], url_path="estimate-changes")
    def estimate_changes(self, request, pk=None):
        """سجل تغييرات تقدير الإهلاك المؤرخة للأصل (الأحدث سريانًا أولًا)."""
        asset = self.get_object()
        changes = asset.estimate_changes.select_related("component", "created_by").order_by("-effective_date", "-id")
        return Response(AssetEstimateChangeSerializer(changes, many=True).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="change-estimate")
    def change_estimate(self, request, pk=None):
        """تغيير تقدير إهلاك مؤرخ بسبب إلزامي — أثره مستقبلي فقط."""
        asset = self.get_object()
        serializer = AssetChangeEstimateSerializer(
            data=request.data, context={**self.get_serializer_context(), "asset": asset}
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        record = change_asset_estimate(
            asset,
            component=data.get("component"),
            effective_date=data["effective_date"],
            reason=data["reason"],
            new_salvage_value=data.get("new_salvage_value"),
            new_remaining_life_months=data.get("new_remaining_life_months"),
            new_declining_rate=data.get("new_declining_rate"),
            new_remaining_units=data.get("new_remaining_units"),
            user=request.user,
        )
        return Response(AssetEstimateChangeSerializer(record).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def schedule(self, request, pk=None):
        """جدول إهلاك الأصل (وحداته + إسقاط شهري)."""
        asset = self.get_object()
        from django.utils.dateparse import parse_date

        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = parse_date(raw_as_of) if raw_as_of else None
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(depreciation_schedule(asset, as_of=as_of))

    @action(detail=True, methods=["get"])
    def movements(self, request, pk=None):
        """تاريخ نقل الأصل كاملًا (الأحدث أولًا)."""
        asset = self.get_object()
        return Response(AssetMovementSerializer(movement_history(asset), many=True).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def record_production(self, request, pk=None):
        """تسجيل إنتاج فعلي (أصول وحدات الإنتاج فقط)."""
        asset = self.get_object()
        serializer = AssetProductionCreateSerializer(data=request.data, context={"asset": asset})
        serializer.is_valid(raise_exception=True)
        production = record_production(
            asset,
            units=serializer.validated_data["units"],
            production_date=serializer.validated_data["production_date"],
            user=request.user,
            component=serializer.validated_data.get("component"),
            notes=serializer.validated_data.get("notes") or "",
        )
        return Response(AssetProductionSerializer(production).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def impair(self, request, pk=None):
        """انخفاض قيمة (اضمحلال) — قيد مدين مصروف / دائن مجمع."""
        asset = self.get_object()
        serializer = AssetImpairSerializer(data=request.data, context={**self.get_serializer_context(), "asset": asset})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        adjustment = record_impairment(
            asset,
            amount=data["amount"],
            event_date=data["event_date"],
            user=request.user,
            component=data.get("component"),
            notes=data.get("notes") or "",
        )
        return Response(AssetAdjustmentSerializer(adjustment).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def revalue(self, request, pk=None):
        """إعادة تقييم إلى قيمة دفترية جديدة."""
        asset = self.get_object()
        serializer = AssetRevalueSerializer(
            data=request.data, context={**self.get_serializer_context(), "asset": asset}
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        adjustment = record_revaluation(
            asset,
            new_book_value=data["new_book_value"],
            event_date=data["event_date"],
            user=request.user,
            component=data.get("component"),
            notes=data.get("notes") or "",
        )
        return Response(AssetAdjustmentSerializer(adjustment).data)


class AssetComponentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AssetComponent.objects.select_related("asset", "asset__company")
    serializer_class = AssetComponentSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
    }
    company_field = "asset__company"

    def get_queryset(self):
        # مكوّن الأصل فرعُه فرعُ أصله: قراءته وتعديله داخل الفرع.
        return scope_branch_read(self.request, super().get_queryset(), "asset__branch")

    def _assert_asset_in_branch(self, asset):
        """الأصل الأم داخل فرع المستخدم — وإلا 400 واضح."""
        branch = write_branch_from_request(self.request)
        if branch is not None and asset.branch_id != branch.pk:
            raise DRFValidationError({"asset": "الأصل تابع لفرع آخر خارج نطاقك."})

    def _carve_base_cost(self, asset, amount):
        """مكوّن يُضاف من هذه الشاشة تقسيم لتكلفة قائمة، لا تكلفة جديدة.

        التكلفة الإجمالية = الجزء الأساسي + المكونات. إضافة مكوّن بلا
        إنقاص الأساسي كانت تضاعف تكلفة الأصل (100 + 40 = 140) فيدفع
        الاقتناء 140 ويُهلِك عليها، والتكلفة الحقيقية 100. التكلفة
        الجديدة فعلًا تدخل بفاتورة/رسملة، لا بسطر مكوّن.
        """
        from decimal import Decimal as _Decimal

        amount = _Decimal(amount or 0)
        if amount == 0:
            return
        if amount > 0 and asset.base_cost < amount:
            raise DRFValidationError(
                f"تكلفة المكوّن ({amount}) أكبر من الجزء غير الموزّع من تكلفة الأصل ({asset.base_cost}). "
                "أضف التكلفة الجديدة بفاتورة اقتناء أو رسملة، لا بسطر مكوّن."
            )
        asset.base_cost = asset.base_cost - amount
        asset.save(update_fields=["base_cost"])

    def perform_create(self, serializer):
        asset = serializer.validated_data["asset"]
        if asset.company_id != self.get_company().id:
            raise DjangoValidationError("المكوّن يجب أن يتبع أصلًا من نفس الشركة.")
        self._assert_asset_in_branch(asset)
        self._carve_base_cost(asset, serializer.validated_data.get("original_cost"))
        obj = serializer.save()
        from .services import sync_asset_cost

        sync_asset_cost(obj.asset)

    def perform_update(self, serializer):
        asset = serializer.validated_data.get("asset") or serializer.instance.asset
        self._assert_asset_in_branch(asset)
        new_cost = serializer.validated_data.get("original_cost")
        if new_cost is not None and serializer.instance.asset_id == asset.pk:
            # تعديل تكلفة المكوّن كان لا يزامن الأصل إطلاقًا: الأصل يحمل
            # تكلفة قديمة والدفاتر تكلفة أخرى.
            self._carve_base_cost(asset, new_cost - serializer.instance.original_cost)
        super().perform_update(serializer)
        from .services import sync_asset_cost

        sync_asset_cost(asset)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.depreciations.exists():
            raise DjangoValidationError("لا يمكن حذف مكوّن له إهلاك مرحّل — استبعده بدلًا من ذلك.")
        asset = instance.asset
        # حذف المكوّن يعيد تكلفته للجزء غير الموزّع، وإلا نقصت تكلفة الأصل.
        asset.base_cost = asset.base_cost + instance.original_cost
        asset.save(update_fields=["base_cost"])
        super().perform_destroy(instance)
        from .services import maybe_retire_empty_asset, sync_asset_cost

        sync_asset_cost(asset)
        maybe_retire_empty_asset(asset)


class AssetDepreciationViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AssetDepreciation.objects.select_related("asset", "component", "journal_entry")
    serializer_class = AssetDepreciationSerializer
    permission_map = {"list": READ, "retrieve": READ}
    company_field = "asset__company"

    def get_queryset(self):
        # أقساط إهلاك فرع آخر ومبالغها خارج نطاق مستخدم الفرع.
        qs = scope_branch_read(self.request, super().get_queryset(), "asset__branch")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        # فلتر الفترة على الخادم: تقرير «حركة الإهلاك للفترة» كان يجيب كل
        # أقساط الشركة ويفلتر الشهر في المتصفح — حمل لا داعي له على شركة
        # بآلاف الأقساط.
        period_from = self.request.query_params.get("period_from")
        period_to = self.request.query_params.get("period_to")
        if period_from:
            qs = qs.filter(period_date__gte=period_from)
        if period_to:
            qs = qs.filter(period_date__lte=period_to)
        return qs


class AssetDisposalViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AssetDisposal.objects.select_related("asset", "component", "journal_entry")
    serializer_class = AssetDisposalSerializer
    permission_map = {"list": READ, "retrieve": READ, "reverse": ("assets", "reverse")}
    company_field = "asset__company"

    def get_queryset(self):
        return scope_branch_read(self.request, super().get_queryset(), "asset__branch")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس الاستبعاد بقيد عكسي وإعادة حالة الأصل/المكوّن."""
        disposal = reverse_disposal(
            self.get_object(),
            user=request.user,
            branch=write_branch_from_request(self.request),
            entry_date=request.data.get("entry_date") or None,
        )
        return Response(AssetDisposalSerializer(disposal).data)


class AssetReplacementViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AssetReplacement.objects.select_related("asset", "old_component", "new_component")
    serializer_class = AssetReplacementSerializer
    permission_map = {"list": READ, "retrieve": READ, "reverse": ("assets", "edit")}
    company_field = "asset__company"

    def get_queryset(self):
        return scope_branch_read(self.request, super().get_queryset(), "asset__branch")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس الاستبدال: عكس قيدي الشراء والتقاعد وإعادة المكوّن القديم."""
        replacement = reverse_replacement(
            self.get_object(), user=request.user, branch=write_branch_from_request(self.request)
        )
        return Response(AssetReplacementSerializer(replacement).data)


class AssetAdjustmentViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AssetAdjustment.objects.select_related("asset", "component", "journal_entry")
    serializer_class = AssetAdjustmentSerializer
    permission_map = {"list": READ, "retrieve": READ, "reverse": ("assets", "edit")}
    company_field = "asset__company"

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تعديل إعادة تقييم/اضمحلال بمستند عكس مرحّل — سبب مكتوب."""
        serializer = AssetAdjustmentReversalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reversal = reverse_asset_adjustment(
            self.get_object(),
            user=request.user,
            reason=serializer.validated_data["reason"],
            event_date=serializer.validated_data.get("event_date") or None,
        )
        return Response(AssetAdjustmentReversalDocumentSerializer(reversal).data, status=status.HTTP_201_CREATED)

    def get_queryset(self):
        qs = scope_branch_read(self.request, super().get_queryset(), "asset__branch")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        return qs


class AssetImpairmentReversalViewSet(
    CompanyScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """عكس اضمحلال: إنشاء مسودة بلقطة محسوبة، ثم ترحيل صريح (`post`)
    بقيد دخل، وإلغاء صريح (`reverse`) بقيد عكسي. لا تعديل ولا حذف —
    المسودة الخاطئة تُترك ولا تُرحَّل، والمرحّل يُلغى بقيد لا بحذف."""

    queryset = AssetImpairmentReversal.objects.select_related(
        "asset", "component", "impairment", "journal_entry", "reversal_journal"
    )
    serializer_class = AssetImpairmentReversalSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "post": ("assets", "post"),
        "reverse": ("assets", "reverse"),
    }
    company_field = "asset__company"

    def get_queryset(self):
        qs = scope_branch_read(self.request, super().get_queryset(), "asset__branch")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        return filter_by_status(qs, self.request)

    @_service_error
    def create(self, request, *args, **kwargs):
        serializer = AssetImpairmentReversalCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        reversal = create_impairment_reversal(
            data["asset"],
            recoverable_value=data["recoverable_value"],
            event_date=data["event_date"],
            user=request.user,
            component=data.get("component"),
            notes=data.get("notes") or "",
            branch=write_branch_from_request(request),
        )
        return Response(AssetImpairmentReversalSerializer(reversal).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        """ترحيل المسودة: إهلاك حتى التاريخ + إعادة حساب + قيد دخل."""
        reversal = post_impairment_reversal(
            self.get_object(), user=request.user, branch=write_branch_from_request(request)
        )
        return Response(AssetImpairmentReversalSerializer(reversal).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """إلغاء عكس مرحّل بقيد عكسي (تاريخ الإلغاء اختياري)."""
        serializer = AssetReversalDateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reversal = reverse_impairment_reversal(
            self.get_object(),
            user=request.user,
            reversal_date=serializer.validated_data.get("reversal_date") or None,
            branch=write_branch_from_request(request),
        )
        return Response(AssetImpairmentReversalSerializer(reversal).data)


class AssetProductionViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AssetProduction.objects.select_related("asset", "component")
    serializer_class = AssetProductionSerializer
    permission_map = {"list": READ, "retrieve": READ}
    company_field = "asset__company"

    def get_queryset(self):
        qs = scope_branch_read(self.request, super().get_queryset(), "asset__branch")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        return qs


class AssetCountViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    queryset = AssetCount.objects.prefetch_related("lines__asset")
    serializer_class = AssetCountSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        # الحذف كان مسارًا مفعّلًا بلا مدخل هنا، فيرد 403 «ليس لديك صلاحية»
        # لمدير الشركة وخريطته لا تُمنح أصلًا. الجرد المسودة يُحذف بصلاحية
        # حذف الأصول، والمكتمل تقرير مسجَّل لا يُحذف (انظر destroy).
        "destroy": ("assets", "delete"),
        "complete": ("assets", "post"),
        "summary": READ,
        "mark_line": ("assets", "post"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "complete":
            return qs.prefetch_related(None).select_for_update()
        return qs

    def get_serializer_context(self):
        # نطاق فرع الطلب يُمرَّر للمسلسل فيُصفّي أسطر الجرد وإحصاء المفقود
        # (كانت القائمة تُرجع أسطر كل الفروع). نفس نطاق الملخص والإنشاء.
        context = super().get_serializer_context()
        context["branch"] = branch_read_scope(self.request)
        return context

    def destroy(self, request, *args, **kwargs):
        """الجرد المكتمل تقرير مسجَّل في التدقيق — حذفه يُفقد الأثر."""
        count = self.get_object()
        if count.status != AssetCount.Status.DRAFT:
            return Response(
                {"detail": "الجرد المكتمل تقرير مسجَّل — لا يُحذف. أنشئ جردًا جديدًا بدلًا منه."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @_service_error
    def create(self, request, *args, **kwargs):
        serializer = AssetCountCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        count = create_asset_count(
            self.get_company(),
            count_date=data["count_date"],
            user=request.user,
            notes=data.get("notes") or "",
            branch=write_branch_from_request(request),
        )
        serializer = AssetCountSerializer(count, context=self.get_serializer_context())
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _assert_count_write_scope(self, count):
        branch = write_branch_from_request(self.request)
        if branch is None:
            return
        assets = Asset.objects.filter(count_lines__count=count)
        if self.action == "complete":
            # Keep branch ownership stable until the service builds its summary.
            asset_branches = list(assets.order_by("pk").select_for_update().values_list("branch_id", flat=True))
            in_scope = set(asset_branches) == {branch.pk}
        else:
            in_scope = assets.filter(branch=branch).exists() and not assets.exclude(branch=branch).exists()
        if not in_scope:
            raise PermissionDenied("لا يمكنك تعديل جرد يضم أصولاً خارج فرعك أو لا يضم أصولاً من فرعك.")

    def perform_update(self, serializer):
        self._assert_count_write_scope(serializer.instance)
        super().perform_update(serializer)

    @_service_error
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def complete(self, request, pk=None):
        count = self.get_object()
        self._assert_count_write_scope(count)
        return Response(complete_asset_count(count, user=request.user))

    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        return Response(count_summary(self.get_object(), branch=branch_read_scope(request)))

    @_service_error
    @action(detail=True, methods=["post"], url_path="lines/(?P<line_id>[^/.]+)/mark")
    def mark_line(self, request, pk=None, line_id=None):
        count = self.get_object()
        line = count.lines.get(pk=line_id)
        branch = write_branch_from_request(request)
        if branch is not None and line.asset.branch_id != branch.pk:
            raise DRFValidationError({"detail": "سطر أصل تابع لفرع آخر خارج نطاقك."})
        if count.status != AssetCount.Status.DRAFT:
            raise DjangoValidationError("الجرد مكتمل — لا يمكن تعديل الأسطر.")
        serializer = AssetCountMarkLineSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        line.found = data["found"]
        if "notes" in data:
            line.notes = data["notes"] or line.notes
        line.save(update_fields=["found", "notes"])
        return Response(AssetCountLineSerializer(line).data)


class DepreciationRunView(APIView):
    """تشغيل الإهلاك الشهري — POST {year, month}."""

    permission_classes = [ModulePermission]
    required_permission = ("assets", "post")

    @_service_error
    def post(self, request):
        company = getattr(request.user, "company", None)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = AssetDepreciationRunSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        year = serializer.validated_data["year"]
        month = serializer.validated_data["month"]
        return Response(
            run_monthly_depreciation(
                company,
                year,
                month,
                user=request.user,
                branch=write_branch_from_request(request),
            )
        )


class RegisterReportView(APIView):
    """تقرير سجل الأصول + الإجماليات."""

    permission_classes = [ModulePermission]
    required_permission = ("assets", "view")

    def get(self, request):
        company = getattr(request.user, "company", None)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_read_scope(request)
        from django.utils.dateparse import parse_date

        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = parse_date(raw_as_of) if raw_as_of else None
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = register_report(company, branch=branch, as_of=as_of)
        exported = export_response(request, payload, "asset-register", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class RegisterReconciliationView(APIView):
    """مطابقة سجل الأصول بأرصدة حسابات الفئات في الأستاذ (بند ٢٢٤)."""

    permission_classes = [ModulePermission]
    required_permission = ("assets", "view")

    def get(self, request):
        company = getattr(request.user, "company", None)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_read_scope(request)
        from django.utils.dateparse import parse_date

        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = parse_date(raw_as_of) if raw_as_of else None
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = register_reconciliation(company, branch=branch, as_of=as_of)
        exported = export_response(request, payload, "asset-register-reconciliation", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class AssetMovementViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    # قيد النقل بمصدره (asset_branch_transfer + معرّف الحركة) — Subquery واحد
    # على القائمة بدل استعلام لكل صف.
    _TRANSFER_ENTRY = JournalEntry.objects.filter(
        source_type="asset_branch_transfer",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    queryset = AssetMovement.objects.select_related(
        "asset", "from_branch", "to_branch", "from_employee", "to_employee"
    ).annotate(
        transfer_journal_id=Subquery(_TRANSFER_ENTRY.values("id")[:1]),
        transfer_journal_number=Subquery(_TRANSFER_ENTRY.values("number")[:1]),
    )
    serializer_class = AssetMovementSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
        "complete": ("assets", "post"),
        "cancel": ("assets", "post"),
        "reverse": ("assets", "post"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = self._scope_movement_branch(qs)
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "movement_date")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        return qs

    def _scope_movement_branch(self, qs):
        """نقل الأصل يخص فرع الأصل، وفرع الوجهة يرى الوارد إليه.

        صاحب «كل الفروع» يرى الكل كما كان ما لم يضيّق بترويسة.
        """
        request = self.request
        if can_view_all_branches(request.user, self.get_company()) and (
            request.headers.get("X-Branch") is None and request.query_params.get("branch") is None
        ):
            return qs
        branch = branch_from_request(request)
        if branch is None:
            return qs
        return qs.filter(Q(asset__branch=branch) | Q(from_branch=branch) | Q(to_branch=branch))

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = AssetMovementCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        movement = create_asset_movement(
            company,
            data["asset"],
            to_branch=data.get("to_branch"),
            to_employee=data.get("to_employee"),
            to_custodian=data.get("to_custodian") or None,
            to_location=data.get("to_location") or None,
            movement_date=data["movement_date"],
            reason=data.get("reason") or "",
            notes=data.get("notes") or "",
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetMovementSerializer(movement).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != AssetMovement.Status.OPEN:
            raise DjangoValidationError("لا يمكن حذف نقل مكتمل أو ملغى — سجّل النقل أثرٌ دائم.")
        return super().perform_destroy(instance)

    @_service_error
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        movement = complete_asset_movement(
            self.get_object(), user=request.user, branch=write_branch_from_request(request)
        )
        return Response(AssetMovementSerializer(movement).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        movement = cancel_asset_movement(
            self.get_object(), user=request.user, branch=write_branch_from_request(request)
        )
        return Response(AssetMovementSerializer(movement).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس نقل مكتمل: يعيد الأصل لحالته قبل النقل ويبقي المستند في السجل."""
        movement = reverse_asset_movement(
            self.get_object(),
            user=request.user,
            branch=write_branch_from_request(request),
            reason=(request.data.get("reason") or "").strip(),
        )
        return Response(AssetMovementSerializer(movement).data)


class AssetPhysicalInventoryViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AssetPhysicalInventory.objects.prefetch_related(
        "lines__asset", "lines__expected_branch", "lines__counted_branch"
    )
    serializer_class = AssetPhysicalInventorySerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
        "complete": ("assets", "post"),
        "mark_line": ("assets", "post"),
        "resolve_line": ("assets", "post"),
        "summary": READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "count_date")
        return self.apply_branch_filter(qs)

    def apply_branch_filter(self, qs):
        """جرد الفرع لمستخدم الفرع وحده — والجرد بلا فرع (كل الفروع) لا له.

        branch_scope_q تمرّر الصفوف بلا فرع في كل الفروع، فكان جرد على
        مستوى الشركة يظهر لمستخدم فرع ويستطيع إتمامه، فتُغلق فروق فروع
        أخرى بلا علمه. الإتمام يمر بـget_object فيُرفض معه 404.
        """
        from core.permissions import can_view_all_branches, company_from_request

        if can_view_all_branches(getattr(self.request, "user", None), company_from_request(self.request)):
            # صاحب كل الفروع (مدير الشركة) يرى الجرد العام وجرد كل فرع.
            return qs
        branch = self.get_active_branch()
        if branch is None:
            return qs.none()
        return qs.filter(branch=branch)

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = AssetPhysicalInventoryCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        branch = data.get("branch")
        scope = write_branch_from_request(request)
        if scope is not None:
            if branch is not None and branch.pk != scope.pk:
                return Response({"detail": "جرد فرع آخر خارج نطاقك."}, status=status.HTTP_400_BAD_REQUEST)
            branch = scope
        inventory = create_physical_inventory(
            company,
            count_date=data["count_date"],
            branch=branch,
            user=request.user,
            notes=data.get("notes") or "",
        )
        return Response(AssetPhysicalInventorySerializer(inventory).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != AssetPhysicalInventory.Status.DRAFT:
            raise DjangoValidationError("لا يمكن حذف جرد مكتمل — أثر الجرد دائم.")
        return super().perform_destroy(instance)

    @_service_error
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        return Response(complete_physical_inventory(self.get_object(), user=request.user))

    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        return Response(physical_inventory_summary(self.get_object()))

    @_service_error
    @action(detail=True, methods=["post"], url_path="lines/(?P<line_id>[^/.]+)/mark")
    def mark_line(self, request, pk=None, line_id=None):
        inventory = self.get_object()
        line = inventory.lines.get(pk=line_id)
        serializer = AssetPhysicalLineMarkSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        line = update_physical_line(
            line,
            counted_branch=data.get("counted_branch"),
            counted_location=data.get("counted_location") if "counted_location" in data else None,
            counted_custodian=data.get("counted_custodian") if "counted_custodian" in data else None,
            found=data.get("found") if "found" in data else None,
            notes=data.get("notes") if "notes" in data else None,
        )
        return Response(AssetPhysicalInventoryLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="lines/(?P<line_id>[^/.]+)/resolve")
    def resolve_line(self, request, pk=None, line_id=None):
        inventory = self.get_object()
        line = inventory.lines.get(pk=line_id)
        serializer = AssetPhysicalLineResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        line = resolve_physical_line(
            line,
            resolution=data.get("resolution") or "",
            note=data.get("note") or "",
            user=request.user,
        )
        return Response(AssetPhysicalInventoryLineSerializer(line).data)


class AssetInsuranceClaimViewSet(
    CompanyScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """مطالبات تأمين الأصول: إنشاء حادث/مطالبة بلا قيد، اعتماد يثبت
    الاستحقاق مرة واحدة، تحصيل جزئي/كامل للخزينة بلا إيراد ثانٍ."""

    queryset = AssetInsuranceClaim.objects.select_related("asset", "entitlement_journal").prefetch_related(
        "collections"
    )
    serializer_class = AssetInsuranceClaimSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "approve": ("assets", "post"),
        "collect": ("assets", "post"),
        "reject": ("assets", "post"),
        "reverse_approval": ("assets", "reverse"),
        "reverse_collection": ("assets", "reverse"),
        "dispute": ("assets", "post"),
        "settle": ("assets", "post"),
    }
    company_field = "asset__company"

    def get_queryset(self):
        qs = scope_branch_read(self.request, super().get_queryset(), "asset__branch")
        asset_id = self.request.query_params.get("asset")
        if asset_id:
            qs = qs.filter(asset_id=asset_id)
        return filter_by_status(qs, self.request)

    @_service_error
    def create(self, request, *args, **kwargs):
        serializer = AssetInsuranceClaimCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        claim = create_insurance_claim(
            data["asset"],
            incident_date=data["incident_date"],
            claimed_amount=data["claimed_amount"],
            incident_type=data["incident_type"],
            description=data.get("description") or "",
            damage_loss_amount=data.get("damage_loss_amount") or 0,
            post_damage_loss=bool(data.get("post_damage_loss")),
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        serializer = AssetInsuranceApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        claim = approve_insurance_claim(
            self.get_object(),
            approved_amount=data["approved_amount"],
            approval_date=data["approval_date"],
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        serializer = AssetInsuranceCollectSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data["treasury_account"]
        _assert_treasury_branch(self, account.pk)
        collect_insurance_claim(
            self.get_object(),
            amount=data["amount"],
            collection_date=data["collection_date"],
            treasury_account_id=account.pk,
            user=request.user,
            branch=write_branch_from_request(request),
        )
        claim = self.get_queryset().get(pk=pk)
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="reverse-approval")
    def reverse_approval(self, request, pk=None):
        claim = reverse_insurance_approval(
            self.get_object(),
            user=request.user,
            branch=write_branch_from_request(request),
            entry_date=request.data.get("entry_date") or None,
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="reverse-collection")
    def reverse_collection(self, request, pk=None):
        claim = self.get_object()
        serializer = AssetInsuranceReverseCollectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        collection = claim.collections.filter(pk=serializer.validated_data["collection"]).first()
        if collection is None:
            return Response({"detail": "التحصيل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        reverse_insurance_collection(
            collection,
            user=request.user,
            branch=write_branch_from_request(request),
            entry_date=request.data.get("entry_date") or None,
        )
        claim = self.get_queryset().get(pk=pk)
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        claim = reject_insurance_claim(self.get_object(), user=request.user, branch=write_branch_from_request(request))
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def dispute(self, request, pk=None):
        claim = dispute_insurance_claim(self.get_object(), user=request.user, branch=write_branch_from_request(request))
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        serializer = AssetInsuranceSettleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        claim = settle_insurance_claim(
            self.get_object(),
            settlement_amount=data["settlement_amount"],
            settlement_date=data["settlement_date"],
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)
