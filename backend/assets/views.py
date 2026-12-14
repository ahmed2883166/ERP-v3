"""واجهات الأصول الثابتة — كل ViewSet يعلن permission_map لموديول assets."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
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
    AssetAdjustmentSerializer,
    AssetCategorySerializer,
    AssetComponentSerializer,
    AssetCountLineSerializer,
    AssetCountSerializer,
    AssetDepreciationSerializer,
    AssetEstimateChangeSerializer,
    AssetDisposalSerializer,
    AssetImpairmentReversalSerializer,
    AssetInsuranceClaimSerializer,
    AssetMovementSerializer,
    AssetPhysicalInventoryLineSerializer,
    AssetPhysicalInventorySerializer,
    AssetProductionCreateSerializer,
    AssetProductionSerializer,
    AssetReplacementSerializer,
    AssetSerializer,
)
from .services import (
    acquire_asset_cash,
    acquire_asset_via_invoice,
    cancel_asset_movement,
    change_asset_estimate,
    complete_asset_count,
    approve_insurance_claim,
    collect_insurance_claim,
    create_impairment_reversal,
    create_insurance_claim,
    complete_asset_movement,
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
    record_impairment,
    record_production,
    reject_insurance_claim,
    record_revaluation,
    register_report,
    replace_component,
    reverse_disposal,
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


class AssetCategoryViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AssetCategory.objects.all()
    serializer_class = AssetCategorySerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
        "destroy": ("assets", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if company is not None:
            seed_asset_categories(company)
        return qs

    def perform_create(self, serializer):
        """إنشاء فئة يُسجَّل بلقطة كاملة وفاعل — كبيانات الأصل نفسها."""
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
        _assert_treasury_branch(self, request.data.get("treasury_account"))
        asset = acquire_asset_cash(asset, request.data.get("treasury_account"), user=request.user)
        return Response(self.get_serializer(asset).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def acquire_invoice(self, request, pk=None):
        """اقتناء بفاتورة مورّد (تُنشأ الفاتورة وتُرحّل: مدين الأصل / دائن 2000)."""
        from partners.models import Supplier

        asset = self.get_object()
        company = self.get_company()
        try:
            supplier = Supplier.objects.get(pk=request.data.get("supplier"), company=company)
        except (Supplier.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "المورّد غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        invoice = acquire_asset_via_invoice(
            asset,
            supplier=supplier,
            invoice_number=request.data.get("invoice_number") or None,
            invoice_date=request.data.get("invoice_date") or None,
            amount=request.data.get("amount"),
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
        _assert_treasury_branch(self, request.data.get("treasury_account"))
        disposal = dispose_asset(
            asset,
            disposal_date=request.data.get("disposal_date"),
            proceeds=request.data.get("proceeds") or "0",
            treasury_account_id=request.data.get("treasury_account"),
            user=request.user,
        )
        return Response(AssetDisposalSerializer(disposal).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def dispose_component(self, request, pk=None):
        """استبعاد مكوّن واحد (جزئيه + قيد تقاعده + مزامنة تكلفة الأصل)."""
        asset = self.get_object()
        try:
            component = AssetComponent.objects.get(pk=request.data.get("component"), asset=asset)
        except (AssetComponent.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "المكوّن غير موجود لهذا الأصل."}, status=status.HTTP_400_BAD_REQUEST)
        _assert_treasury_branch(self, request.data.get("treasury_account"))
        disposal = dispose_component(
            asset,
            component,
            disposal_date=request.data.get("disposal_date"),
            proceeds=request.data.get("proceeds") or "0",
            treasury_account_id=request.data.get("treasury_account"),
            user=request.user,
        )
        return Response(AssetDisposalSerializer(disposal).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def replace_component(self, request, pk=None):
        """استبدال مكوّن — يرحّل رجل الشراء (نقدي/فاتورة/ضمان) ثم التقاعد."""
        from partners.models import Supplier

        asset = self.get_object()
        try:
            old_component = AssetComponent.objects.get(pk=request.data.get("old_component"), asset=asset)
        except (AssetComponent.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "المكوّن القديم غير موجود لهذا الأصل."}, status=status.HTTP_400_BAD_REQUEST)
        _assert_treasury_branch(self, request.data.get("treasury_account"))
        supplier = None
        supplier_id = request.data.get("supplier")
        if supplier_id:
            try:
                supplier = Supplier.objects.get(pk=supplier_id, company=self.get_company())
            except (Supplier.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "المورّد غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        replacement = replace_component(
            asset,
            old_component,
            replacement_date=request.data.get("replacement_date"),
            new_code=request.data.get("new_code"),
            new_name=request.data.get("new_name"),
            new_cost=request.data.get("new_cost"),
            new_life_months=int(request.data.get("new_life_months") or 0),
            new_salvage=request.data.get("new_salvage") or "0",
            purchase_source=request.data.get("purchase_source"),
            treasury_account_id=request.data.get("treasury_account"),
            supplier=supplier,
            invoice_number=request.data.get("invoice_number") or None,
            warranty=bool(request.data.get("is_warranty")),
            valuation_amount=request.data.get("valuation_amount") or None,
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
        component = None
        component_id = request.data.get("component")
        if component_id:
            try:
                component = AssetComponent.objects.get(pk=component_id, asset=asset)
            except (AssetComponent.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "المكوّن غير موجود لهذا الأصل."}, status=status.HTTP_400_BAD_REQUEST)
        record = change_asset_estimate(
            asset,
            component=component,
            effective_date=request.data.get("effective_date"),
            reason=request.data.get("reason"),
            new_salvage_value=request.data.get("new_salvage_value"),
            new_remaining_life_months=request.data.get("new_remaining_life_months"),
            new_declining_rate=request.data.get("new_declining_rate"),
            new_remaining_units=request.data.get("new_remaining_units"),
            user=request.user,
        )
        return Response(AssetEstimateChangeSerializer(record).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def schedule(self, request, pk=None):
        """جدول إهلاك الأصل (وحداته + إسقاط شهري)."""
        asset = self.get_object()
        return Response(depreciation_schedule(asset))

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
        component = None
        component_id = request.data.get("component")
        if component_id:
            component = AssetComponent.objects.get(pk=component_id, asset=asset)
        adjustment = record_impairment(
            asset,
            amount=request.data.get("amount"),
            event_date=request.data.get("event_date"),
            user=request.user,
            component=component,
            notes=request.data.get("notes") or "",
        )
        return Response(AssetAdjustmentSerializer(adjustment).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def revalue(self, request, pk=None):
        """إعادة تقييم إلى قيمة دفترية جديدة."""
        asset = self.get_object()
        component = None
        component_id = request.data.get("component")
        if component_id:
            component = AssetComponent.objects.get(pk=component_id, asset=asset)
        adjustment = record_revaluation(
            asset,
            new_book_value=request.data.get("new_book_value"),
            event_date=request.data.get("event_date"),
            user=request.user,
            component=component,
            notes=request.data.get("notes") or "",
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
            self.get_object(), user=request.user, branch=write_branch_from_request(self.request)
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
    permission_map = {"list": READ, "retrieve": READ}
    company_field = "asset__company"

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
        company = self.get_company()
        try:
            asset = Asset.objects.get(pk=request.data.get("asset"), company=company)
        except (Asset.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الأصل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        component = None
        component_id = request.data.get("component")
        if component_id:
            try:
                component = AssetComponent.objects.get(pk=component_id, asset=asset)
            except (AssetComponent.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "المكوّن غير موجود لهذا الأصل."}, status=status.HTTP_400_BAD_REQUEST)
        reversal = create_impairment_reversal(
            asset,
            recoverable_value=request.data.get("recoverable_value"),
            event_date=request.data.get("event_date"),
            user=request.user,
            component=component,
            notes=request.data.get("notes") or "",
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
        reversal = reverse_impairment_reversal(
            self.get_object(),
            user=request.user,
            reversal_date=request.data.get("reversal_date") or None,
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
    queryset = AssetCount.objects.prefetch_related("lines__asset")
    serializer_class = AssetCountSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("assets", "create"),
        "update": ("assets", "edit"),
        "partial_update": ("assets", "edit"),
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

    @_service_error
    def create(self, request, *args, **kwargs):
        count = create_asset_count(
            self.get_company(),
            count_date=request.data.get("count_date"),
            user=request.user,
            notes=request.data.get("notes") or "",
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
        line.found = bool(request.data.get("found"))
        line.notes = request.data.get("notes") or line.notes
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
        try:
            year = int(request.data.get("year"))
            month = int(request.data.get("month"))
        except (TypeError, ValueError):
            return Response({"detail": "أدخل السنة والشهر."}, status=status.HTTP_400_BAD_REQUEST)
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
        payload = register_report(company, branch=branch)
        exported = export_response(request, payload, "asset-register", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class AssetMovementViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AssetMovement.objects.select_related("asset", "from_branch", "to_branch", "from_employee", "to_employee")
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
        from core.models import Branch
        from hr.models import Employee

        company = self.get_company()
        try:
            asset = Asset.objects.get(pk=request.data.get("asset"), company=company)
        except (Asset.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الأصل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        to_branch = None
        branch_id = request.data.get("to_branch")
        if branch_id:
            try:
                to_branch = Branch.objects.get(pk=branch_id, company=company)
            except (Branch.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "فرع الوجهة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        to_employee = None
        employee_id = request.data.get("to_employee")
        if employee_id:
            try:
                to_employee = Employee.objects.get(pk=employee_id, company=company)
            except (Employee.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "موظف الوجهة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        movement = create_asset_movement(
            company,
            asset,
            to_branch=to_branch,
            to_employee=to_employee,
            to_custodian=request.data.get("to_custodian") or None,
            to_location=request.data.get("to_location") or None,
            movement_date=request.data.get("movement_date"),
            reason=request.data.get("reason") or "",
            notes=request.data.get("notes") or "",
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetMovementSerializer(movement).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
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

    @_service_error
    def create(self, request, *args, **kwargs):
        from core.models import Branch

        company = self.get_company()
        branch = None
        branch_id = request.data.get("branch")
        if branch_id:
            try:
                branch = Branch.objects.get(pk=branch_id, company=company)
            except (Branch.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "الفرع غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        scope = write_branch_from_request(request)
        if scope is not None:
            if branch is not None and branch.pk != scope.pk:
                return Response({"detail": "جرد فرع آخر خارج نطاقك."}, status=status.HTTP_400_BAD_REQUEST)
            branch = scope
        inventory = create_physical_inventory(
            company,
            count_date=request.data.get("count_date"),
            branch=branch,
            user=request.user,
            notes=request.data.get("notes") or "",
        )
        return Response(AssetPhysicalInventorySerializer(inventory).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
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
        from core.models import Branch

        inventory = self.get_object()
        line = inventory.lines.get(pk=line_id)
        counted_branch = None
        branch_id = request.data.get("counted_branch")
        if branch_id:
            try:
                counted_branch = Branch.objects.get(pk=branch_id, company=inventory.company)
            except (Branch.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "فرع العدّ غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        line = update_physical_line(
            line,
            counted_branch=counted_branch,
            counted_location=request.data.get("counted_location") if "counted_location" in request.data else None,
            counted_custodian=request.data.get("counted_custodian") if "counted_custodian" in request.data else None,
            found=request.data.get("found") if "found" in request.data else None,
            notes=request.data.get("notes") if "notes" in request.data else None,
        )
        return Response(AssetPhysicalInventoryLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="lines/(?P<line_id>[^/.]+)/resolve")
    def resolve_line(self, request, pk=None, line_id=None):
        inventory = self.get_object()
        line = inventory.lines.get(pk=line_id)
        line = resolve_physical_line(
            line,
            resolution=request.data.get("resolution") or "",
            note=request.data.get("note") or "",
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
        company = self.get_company()
        try:
            asset = Asset.objects.get(pk=request.data.get("asset"), company=company)
        except (Asset.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الأصل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        claim = create_insurance_claim(
            asset,
            incident_date=request.data.get("incident_date"),
            claimed_amount=request.data.get("claimed_amount"),
            incident_type=request.data.get("incident_type") or "DAMAGE",
            description=request.data.get("description") or "",
            damage_loss_amount=request.data.get("damage_loss_amount") or 0,
            post_damage_loss=bool(request.data.get("post_damage_loss")),
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        claim = approve_insurance_claim(
            self.get_object(),
            approved_amount=request.data.get("approved_amount"),
            approval_date=request.data.get("approval_date"),
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        _assert_treasury_branch(self, request.data.get("treasury_account"))
        collect_insurance_claim(
            self.get_object(),
            amount=request.data.get("amount"),
            collection_date=request.data.get("collection_date"),
            treasury_account_id=request.data.get("treasury_account"),
            user=request.user,
            branch=write_branch_from_request(request),
        )
        claim = self.get_queryset().get(pk=pk)
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="reverse-approval")
    def reverse_approval(self, request, pk=None):
        claim = reverse_insurance_approval(
            self.get_object(), user=request.user, branch=write_branch_from_request(request)
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="reverse-collection")
    def reverse_collection(self, request, pk=None):
        claim = self.get_object()
        collection = claim.collections.filter(pk=request.data.get("collection")).first()
        if collection is None:
            return Response({"detail": "التحصيل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        reverse_insurance_collection(collection, user=request.user, branch=write_branch_from_request(request))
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
        claim = settle_insurance_claim(
            self.get_object(),
            settlement_amount=request.data.get("settlement_amount"),
            settlement_date=request.data.get("settlement_date"),
            user=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(AssetInsuranceClaimSerializer(claim).data)
