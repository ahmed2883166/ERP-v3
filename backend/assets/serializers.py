"""مسلسلات الأصول الثابتة."""

from decimal import Decimal

from django.db.models import Sum
from rest_framework import serializers

from core.models import Branch
from core.serializers import BlankableDateField, CompanyScopedRelatedFieldsMixin
from hr.models import Employee
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import (
    AssetAdjustmentReversal,
    Asset,
    AssetAdjustment,
    AssetCategory,
    AssetComponent,
    AssetCount,
    AssetCountLine,
    AssetDepreciation,
    AssetEstimateChange,
    AssetDisposal,
    AssetImpairmentReversal,
    AssetInsuranceClaim,
    AssetInsuranceCollection,
    AssetMovement,
    AssetPhysicalInventory,
    AssetPhysicalInventoryLine,
    AssetProduction,
    AssetReplacement,
)
from .services import (
    ASSET_ACCOUNT_FIELDS,
    category_subtree_has_assets,
    inherited_asset_accounts,
    missing_asset_category_accounts,
    monthly_amount,
    resolve_asset_accounts,
    seed_asset_categories,
    sync_category_accounts_to_assets,
)


# نوع الحساب المطلوب لكل ربط محاسبي في الأصول. بلا هذا الفحص كان
# يُقبل حساب إيراد كحساب إهلاك (أو حساب مصروف كحساب أصل) فتُرحَّل
# الإهلاكات على الإيرادات ويختل قائمة الأرباح بلا أي رسالة.
_ASSET_ACCOUNT_KINDS = {
    "asset_account": ("asset", "حساب الأصل"),
    "accumulated_depreciation_account": ("asset", "مجمع الإهلاك"),
    "depreciation_expense_account": ("expense", "مصروف الإهلاك"),
    "disposal_gain_account": ("revenue", "أرباح الاستبعاد"),
    "disposal_loss_account": ("expense", "خسائر الاستبعاد"),
}


def validate_asset_account_kinds(attrs, instance, company):
    """يرفض حسابًا من نوع غير مناسب في أي من حسابات الأصل الخمسة.

    الشركة تُفحص هنا صراحةً (لا بتضييق الاستعلام) حتى تخرج الرسالة بسببها:
    «الحساب تابع لشركة أخرى»، لا «معرف العنصر غير صالح» — وهو ما كان يقرأه
    المستخدم حين يختار حسابًا من دليل شركة ثانية، فيظن أن الحقل لا يعرفه
    الـAPI. تسمية الحقل والحساب تجعل السبب ظاهرًا بلا سؤال.
    """
    for field, (kind, label) in _ASSET_ACCOUNT_KINDS.items():
        account = attrs.get(field, getattr(instance, field, None))
        if account is None:
            continue
        if company is not None and account.company_id != company.id:
            raise serializers.ValidationError(
                {
                    field: (
                        f"{label}: الحساب «{account.code} {account.name_ar}» تابع لشركة أخرى — "
                        "اختر حسابًا من دليل حسابات هذه الشركة."
                    )
                }
            )
        if account.kind != kind:
            expected = {"asset": "أصل", "expense": "مصروف", "revenue": "إيراد"}[kind]
            raise serializers.ValidationError(
                {field: f"{label} يجب أن يكون حساب {expected} — الحساب «{account.code} {account.name_ar}» من نوع آخر."}
            )
    return attrs


class AssetCategorySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # حسابات الفئة الخمسة تُفحص شركتها في validate برسالة تسمّي السبب،
    # فلا تُضيَّق بالاستعلام (وإلا صارت «معرف العنصر غير صالح»).
    company_exempt_fields = tuple(_ASSET_ACCOUNT_KINDS)

    # الحسابات غير المضبوطة على الفئة: تُعرض في الشاشة كتنبيه صريح،
    # فلا يبقى الأصل على الحساب الافتراضي بلا أن يعرف أحد.
    missing_accounts = serializers.SerializerMethodField()
    # مسار الشجرة كاملًا ووجود فئات فرعية: الشاشة بتبني منها المنتقي،
    # والفئة اللي ليها فروع مش بتتختار كأصل.
    path_label = serializers.CharField(read_only=True)
    has_children = serializers.BooleanField(read_only=True)
    # الحسابات الموروثة من فئة أعلى: الشاشة بتعرض «موروث من: <الأب>»
    # بدل ما تخلّي المستخدم يفتكر إن الفرع مربوط وهو مش مربوط.
    inherited_accounts = serializers.SerializerMethodField()

    def get_inherited_accounts(self, obj):
        from .services import inherited_asset_accounts

        return {
            field: {
                "account": account.pk,
                "code": account.code,
                "name_ar": account.name_ar,
                "from_id": source.pk,
                "from_name": source.name_ar,
            }
            for field, (account, source) in inherited_asset_accounts(obj).items()
        }

    # نتيجة مزامنة حسابات الفئة على أصولها بعد التعديل (تُملأ عند التحديث).
    accounts_sync = serializers.SerializerMethodField()

    class Meta:
        model = AssetCategory
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "parent",
            "path_label",
            "has_children",
            "inherited_accounts",
            "asset_account",
            "accumulated_depreciation_account",
            "depreciation_expense_account",
            "disposal_gain_account",
            "disposal_loss_account",
            "missing_accounts",
            "accounts_sync",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at", "path_label", "has_children"]

    def get_missing_accounts(self, obj) -> list[str]:
        return missing_asset_category_accounts(obj)

    def get_accounts_sync(self, obj):
        return getattr(obj, "_accounts_sync", None)

    def validate(self, attrs):
        # شركة الطلب أو شركة الفئة عند التعديل — نفس مرجع التضييق، وإلا
        # مرّ حساب شركة ثانية بلا فحص حين لا يحمل السياق شركة.
        company = self.context.get("company") or self._company()
        instance = getattr(self, "instance", None)
        parent = attrs.get("parent", getattr(instance, "parent", None))
        if parent is not None:
            probe = instance if instance is not None else AssetCategory(company=company or parent.company)
            probe.company = company or parent.company
            # الدورة تُرفض هنا كمان: clean() لا تُنادى من مسار الحفظ في
            # السيريالايزر، ودورة واحدة تحوّل الشجرة لحلقة لا نهائية.
            probe.assert_no_cycle(parent, error=lambda message: serializers.ValidationError({"parent": message}))
        self._refuse_orphaning_clear(attrs, instance, parent)
        return validate_asset_account_kinds(attrs, instance, company)

    def _refuse_orphaning_clear(self, attrs, instance, parent):
        """مسح حساب من فئة وعليها أصول مسموح فقط لو فيه حساب أعلى يورّثها.

        المسح بلا وارث يترك الأصول القديمة على الحساب القديم والأصول الجديدة
        مرفوضة (فئة غير مربوطة) — أي نفس النوع بمعالجة محاسبية مختلفة. هنا
        يُرفض المسح برسالة تسمّي الحساب والفئة بدل ما يمرّ صامتًا.
        """
        if instance is None:
            return
        cleared = [
            field
            for field in ASSET_ACCOUNT_FIELDS
            if field in attrs and attrs[field] is None and getattr(instance, f"{field}_id", None) is not None
        ]
        if not cleared or not category_subtree_has_assets(instance):
            return
        probe = AssetCategory(company=instance.company, parent=parent)
        for field in ASSET_ACCOUNT_FIELDS:
            setattr(probe, field, attrs.get(field, getattr(instance, field)))
        inherited = inherited_asset_accounts(probe)
        for field in cleared:
            if field in inherited:
                continue
            label = _ASSET_ACCOUNT_KINDS[field][1]
            raise serializers.ValidationError(
                {
                    field: f"مش ممكن تمسح «{label}» من الفئة «{instance.name_ar}»: "
                    "مفيش حساب أعلى يورّثها، وفيه أصول مسجّلة عليها هتفضل على الحساب القديم — "
                    "اربط حسابًا بديلًا أو اربط الفئة الأعلى الأول."
                }
            )

    def update(self, instance, validated_data):
        """تعديل حسابات الفئة يُزامن الأصول التي ورثتها (لا المحددة يدويًا)."""
        before = {field: getattr(instance, f"{field}_id", None) for field in ASSET_ACCOUNT_FIELDS}
        category = super().update(instance, validated_data)
        changed = any(before[field] != getattr(category, f"{field}_id", None) for field in ASSET_ACCOUNT_FIELDS)
        if changed:
            # المزامنة تنزل على الشجرة كلها: فرع بلا حساب خاص بيرث من الأب،
            # فتغيير حساب الأب لازم يوصل لأصول الفروع الوارثة كمان.
            category._accounts_sync = sync_category_accounts_to_assets(category)
        return category


class AssetComponentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    accumulated_depreciation = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    net_book_value = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = AssetComponent
        fields = [
            "id",
            "asset",
            "code",
            "name_ar",
            "original_cost",
            "salvage_value",
            "useful_life_months",
            "total_units",
            "depreciation_start_date",
            "status",
            "disposed_at",
            "accumulated_depreciation",
            "net_book_value",
            "created_at",
        ]
        read_only_fields = ["status", "disposed_at", "created_at"]

    def validate(self, attrs):
        # المكوّن جزء من تكلفة أصله: نقل صف المكوّن إلى أصل آخر يترك تكلفة
        # الأصل الأول منتفخة والثاني ناقصة بلا قيد ولا أثر. النقل الحقيقي =
        # استبعاد من الأول وإضافة للثاني عبر مساري الاستبعاد والإضافة.
        if self.instance is not None and "asset" in attrs and attrs["asset"].pk != self.instance.asset_id:
            raise serializers.ValidationError(
                {"asset": "لا يمكن نقل مكوّن إلى أصل آخر — استبعده من أصله وأضفه إلى الأصل الآخر."}
            )
        asset = attrs.get("asset", getattr(self.instance, "asset", None))
        cost = attrs.get("original_cost", getattr(self.instance, "original_cost", None))
        salvage = attrs.get("salvage_value", getattr(self.instance, "salvage_value", Decimal("0")))
        if cost is not None and salvage is not None and salvage > cost:
            raise serializers.ValidationError({"salvage_value": "القيمة التخريدية للمكوّن لا تتجاوز تكلفته."})
        start = attrs.get("depreciation_start_date", getattr(self.instance, "depreciation_start_date", None))
        if start and asset is not None and start < asset.acquisition_date:
            raise serializers.ValidationError(
                {"depreciation_start_date": "بداية إهلاك المكوّن لا تسبق تاريخ اقتناء الأصل."}
            )
        if asset is not None and self.instance is None:
            # مكوّن جديد على أصل له إهلاك مرحّل: يُضاف عبر الاستبدال فقط.
            if asset.depreciations.exists():
                raise serializers.ValidationError("لا يمكن إضافة مكوّن يدويًا بعد بدء الإهلاك — استخدم استبدال المكوّن.")
            if cost is not None:
                existing = asset.components.filter(status=AssetComponent.Status.ACTIVE).exclude(
                    pk=getattr(self.instance, "pk", None)
                )
                from django.db.models import Sum

                allocated = existing.aggregate(total=Sum("original_cost"))["total"] or Decimal("0")
                if allocated + cost > asset.original_cost:
                    raise serializers.ValidationError(
                        {"original_cost": "مجموع تكلفة المكونات لا يجوز أن يتجاوز تكلفة الأصل."}
                    )
        if self.instance is not None and self.instance.depreciations.exists():
            raise serializers.ValidationError("لا يمكن تعديل مكوّن بعد ترحيل إهلاك عليه.")
        if self.instance is not None and self.instance.asset.is_acquired:
            # تقديرات الإهلاك بعد الاقتناء عبر حدث تغيير تقدير مؤرخ
            # فقط — لا تعديل مباشر صامت.
            for field in (
                "original_cost",
                "salvage_value",
                "useful_life_months",
                "total_units",
                "depreciation_start_date",
            ):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError(
                        {
                            field: "لا يمكن تعديل تقديرات الإهلاك مباشرة بعد الاقتناء — استخدم تغيير تقدير مؤرخًا بسبب وتاريخ سريان."
                        }
                    )
        return attrs


class AssetSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # نفس قاعدة الفئة: حسابات الأصل تُفحص صراحةً برسالة تسمّي السبب.
    company_exempt_fields = tuple(_ASSET_ACCOUNT_KINDS)

    category_name = serializers.CharField(source="category.name_ar", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    accumulated_depreciation = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    net_book_value = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    monthly_amount = serializers.SerializerMethodField()
    components = AssetComponentSerializer(many=True, read_only=True)
    # مكونات تُنشأ مع الأصل (كتابة فقط عند الإنشاء — قواميس عادية لأن
    # مسلسل المكوّن يتطلب حقل asset الذي لا يُرسل داخل الأصل).
    components_data = serializers.ListField(child=serializers.DictField(), write_only=True, required=False)
    # تنبيه ظاهر على الأصل نفسه: تكلفة بلا أساس إهلاك ولا مكونات — الإهلاك
    # لن يُحسب. يُقرأ من النموذج حتى يظهر في الشاشة والسجل معًا.
    base_cost_warning = serializers.ReadOnlyField()

    class Meta:
        model = Asset
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "category",
            "category_name",
            "code",
            "name_ar",
            "distinguisher",
            "description",
            "location",
            "custodian",
            "serial_number",
            "acquisition_date",
            "depreciation_start_date",
            "base_cost",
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
            "accounts_source",
            "acquisition_source",
            "acquisition_journal",
            "status",
            "disposed_at",
            "disposal_proceeds",
            "is_acquired",
            "base_cost_warning",
            "accumulated_depreciation",
            "net_book_value",
            "monthly_amount",
            "components",
            "components_data",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "code",
            # الاسم مولّد عند الإنشاء (مسار الفئة + الكود + التمييز)، وقابل
            # للتعديل بعد كده: المستخدم يسمّي أصله كما يريد، والاسم المولّد
            # يعود وحده لو غيّر الفئة أو التمييز (انظر update).
            "base_cost",
            "acquisition_source",
            "acquisition_journal",
            "status",
            "disposed_at",
            "disposal_proceeds",
            "is_acquired",
            "created_at",
            "updated_at",
        ]
        # تُملأ عند الإنشاء من تاريخ الاقتناء وحسابات الفئة/النظام — ليست
        # مطلوبة في الطلب (التحقق يسبق create()).
        extra_kwargs = {
            "depreciation_start_date": {"required": False},
            # الاسم يُولَّد عند الإنشاء (لا يُطلب من الشاشة)، ويُقبل عند
            # التعديل فيسمّي المستخدم أصله كما يريد.
            "name_ar": {"required": False, "allow_blank": True},
            # الشاشة ترسل total_units: null لكل طريقة إهلاك غير وحدات الإنتاج،
            # والموديل null=False بقيمة افتراضية صفر — فيُقبل null ويُحوَّل
            # إلى صفر في to_internal_value بدل رفض الحفظ كله.
            "total_units": {"required": False, "allow_null": True},
            "asset_account": {"required": False},
            "accumulated_depreciation_account": {"required": False},
            "depreciation_expense_account": {"required": False},
            "disposal_gain_account": {"required": False},
            "disposal_loss_account": {"required": False},
        }

    def get_monthly_amount(self, obj):
        total = Decimal("0")
        for _c, cost, salvage, life, _s in obj.units():
            total += monthly_amount(cost, salvage, life)
        return total

    def to_internal_value(self, data):
        # `name_ar` عند الإنشاء: القيمة المرسلة تُتجاهل بصمت (لا تُرفض).
        # الاسم مولّد من الفئة والمميّز والكود، والرفض بـ400 كان بيكسر أي
        # عميل لسه بيبعت الـpayload القديم. التعديل يقبل الاسم كما هو.
        if getattr(self, "instance", None) is None and hasattr(data, "items"):
            data = {key: value for key, value in data.items() if key != "name_ar"}
        attrs = super().to_internal_value(data)
        if "total_units" in attrs and attrs["total_units"] is None:
            # null صريح = «لا وحدات متوقعة» لغير طريقة وحدات الإنتاج: صفر،
            # وهو نفسه default الموديل لو غاب الحقل أصلًا.
            attrs["total_units"] = Decimal("0")
        return attrs

    def validate(self, attrs):
        instance = getattr(self, "instance", None)
        validate_asset_account_kinds(attrs, instance, self.context.get("company") or self._company())
        category = attrs.get("category", getattr(instance, "category", None))
        if category is not None and category.has_children:
            raise serializers.ValidationError(
                {"category": f"«{category.name_ar}» فئة أعلى فيها فئات فرعية — اختر الفئة الفرعية (الورقة) للأصل."}
            )
        distinguisher = (attrs.get("distinguisher", getattr(instance, "distinguisher", "")) or "").strip()
        if distinguisher and category is not None:
            company = self.context.get("company") or getattr(instance, "company", None)
            clash = Asset.objects.filter(company=company, category=category, distinguisher=distinguisher)
            if instance is not None:
                clash = clash.exclude(pk=instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    {
                        "distinguisher": f"«{distinguisher}» مستخدم بالفعل في فئة «{category.name_ar}» — "
                        "التمييز فريد داخل الفئة."
                    }
                )
        if instance is not None and instance.is_acquired:
            for field in (
                "original_cost",
                "salvage_value",
                "useful_life_months",
                "depreciation_method",
                "declining_rate",
                "total_units",
                "acquisition_date",
                "depreciation_start_date",
            ):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {
                            field: "لا يمكن تعديل تقديرات الإهلاك مباشرة بعد الاقتناء — "
                            "استخدم تغيير تقدير مؤرخًا بسبب وتاريخ سريان."
                        }
                    )
            # حسابات الأصل جزء من القيد المرحّل: تغيير مجمع الإهلاك بعد
            # الاقتناء يجعل الاستبعاد يُدين الحساب الجديد ويترك القديم
            # معلقًا، وتغيير حساب الأصل يفصل 1400 عن السجل.
            for field in (
                "category",
                "asset_account",
                "accumulated_depreciation_account",
                "depreciation_expense_account",
                "disposal_gain_account",
                "disposal_loss_account",
            ):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {field: "لا تُغيَّر حسابات/فئة الأصل بعد الاقتناء — الأثر المحاسبي مرحّل بالفعل؛ صحّح بقيد تسوية."}
                    )
        # تكلفة أصل غير مقتنى: «الأساسي + المكونات = التكلفة» يبقى صحيحًا.
        # تعديل التكلفة وحدها كان يترك الجزء الأساسي على قيمته فينفصل
        # السجل عن مجموعه (3,000 + 4,000 = 7,000 لسجل تكلفته 3,000).
        if instance is not None and "original_cost" in attrs:
            from decimal import Decimal as _Decimal

            new_cost = _Decimal(str(attrs["original_cost"]))
            allocated = instance.components.filter(status=AssetComponent.Status.ACTIVE).aggregate(
                total=Sum("original_cost")
            )["total"] or _Decimal("0")
            if new_cost < allocated:
                raise serializers.ValidationError(
                    {"original_cost": "تكلفة الأصل لا تقل عن مجموع تكلفة مكوناته النشطة."}
                )
        comps = attrs.get("components_data") or []
        cost = attrs.get("original_cost", getattr(instance, "original_cost", None))
        if cost is not None and Decimal(str(cost)) <= 0:
            raise serializers.ValidationError({"original_cost": "تكلفة الأصل يجب أن تكون أكبر من صفر."})
        if comps:
            if instance is not None:
                raise serializers.ValidationError({"components_data": "المكونات تُضاف عند إنشاء الأصل فقط."})
            total = Decimal("0")
            for comp in comps:
                for required in ("code", "name_ar", "original_cost", "useful_life_months"):
                    if required not in comp:
                        raise serializers.ValidationError({"components_data": f"كل مكوّن يحتاج {required}."})
                comp_cost = Decimal(str(comp["original_cost"]))
                if comp_cost <= 0:
                    raise serializers.ValidationError({"components_data": "تكلفة المكوّن أكبر من صفر."})
                comp_salvage = Decimal(str(comp.get("salvage_value", "0")))
                if comp_salvage > comp_cost:
                    raise serializers.ValidationError({"components_data": "القيمة التخريدية للمكوّن لا تتجاوز تكلفته."})
                comp_start = comp.get("depreciation_start_date")
                if comp_start:
                    from django.utils import dateparse

                    parsed = comp_start if hasattr(comp_start, "year") else dateparse.parse_date(str(comp_start))
                    if parsed is None:
                        raise serializers.ValidationError({"components_data": "تاريخ بداية إهلاك المكوّن غير صالح."})
                    acquired = attrs.get("acquisition_date", getattr(instance, "acquisition_date", None))
                    if acquired and parsed < acquired:
                        raise serializers.ValidationError(
                            {"components_data": "بداية إهلاك المكوّن لا تسبق تاريخ اقتناء الأصل."}
                        )
                    comp["depreciation_start_date"] = parsed
                total += comp_cost
            if cost is not None and total > cost:
                raise serializers.ValidationError(
                    {"components_data": "مجموع تكلفة المكونات لا يجوز أن يتجاوز تكلفة الأصل."}
                )
        salvage = attrs.get("salvage_value", getattr(instance, "salvage_value", None))
        if cost is not None and salvage is not None and salvage > cost:
            raise serializers.ValidationError({"salvage_value": "القيمة التخريدية لا يمكن أن تتجاوز التكلفة."})
        start = attrs.get("depreciation_start_date", getattr(instance, "depreciation_start_date", None))
        acquired = attrs.get("acquisition_date", getattr(instance, "acquisition_date", None))
        if start and acquired and start < acquired:
            raise serializers.ValidationError({"depreciation_start_date": "بداية الإهلاك لا تسبق تاريخ الاقتناء."})
        # تاريخ الاقتناء لا يقع بعد نهاية آخر سنة مالية معرَّفة للشركة: لا
        # فترة محاسبية له، وقيد الاقتناء لا يُرحَّل، ويظهر في السجل أصل
        # بتاريخ لم يأتِ (كان 2030 يُقبل بلا حد).
        if acquired is not None:
            company = attrs.get("company") or getattr(instance, "company", None) or self.context.get("company")
            last_end = (
                company.fiscal_years.order_by("-end_date").values_list("end_date", flat=True).first()
                if company is not None
                else None
            )
            if last_end is not None and acquired > last_end:
                raise serializers.ValidationError(
                    {
                        "acquisition_date": (
                            f"تاريخ الاقتناء بعد نهاية آخر سنة مالية ({last_end}) — "
                            "أنشئ السنة المالية أولًا أو صحّح التاريخ."
                        )
                    }
                )
        # طريقة وحدات الإنتاج بلا إجمالي وحدات: الأصل كان يُحفظ بإجمالي صفر
        # ثم يفشل أول إهلاك برسالة خدمة متأخرة (services: «تحتاج إجمالي
        # وحدات متوقعة أكبر من صفر»). التحقق هنا يسمّي الحقل وقت الحفظ.
        # يُفحص عند الإنشاء أو عند تغيير الحقل/الطريقة: أصل قديم بإجمالي
        # صفر يبقى قابلًا لتعديل اسمه، أو لإعادة إرسال طريقته نفسها بلا تغيير.
        method_changed = (
            instance is not None
            and "depreciation_method" in attrs
            and attrs["depreciation_method"] != instance.depreciation_method
        )
        if instance is None or "total_units" in attrs or method_changed:
            method = attrs.get("depreciation_method", getattr(instance, "depreciation_method", None))
            units = attrs.get("total_units", getattr(instance, "total_units", None))
            if method == Asset.Method.UNITS_OF_PRODUCTION and (units is None or Decimal(str(units)) <= 0):
                raise serializers.ValidationError(
                    {"total_units": "طريقة الإهلاك «وحدات الإنتاج» تحتاج إجمالي وحدات متوقعة أكبر من صفر."}
                )
        return attrs

    def update(self, instance, validated_data):
        """تعديل التكلفة قبل الاقتناء يعيد توزيعها: الأساسي = التكلفة − المكونات.

        بعد الاقتناء التكلفة مقفولة أصلًا (validate)، فالتوزيع هنا لا يمس
        إلا أصلًا لم يُقتنَ ولم يُهلَك.
        """
        if any(field in validated_data for field in ASSET_ACCOUNT_FIELDS):
            # اختيار صريح لحساب على الأصل: لا تُبدّله مزامنة الفئة بعدها.
            validated_data.setdefault("accounts_source", Asset.AccountsSource.MANUAL)
        if "category" in validated_data or "distinguisher" in validated_data:
            # الاسم مولّد: يتحسب **قبل** الحفظ حتى يسجّل التدقيق الاسم الجديد.
            probe = Asset(
                code=instance.code,
                category=validated_data.get("category", instance.category),
                distinguisher=validated_data.get("distinguisher", instance.distinguisher),
            )
            validated_data["name_ar"] = probe.composed_name()
        new_cost = validated_data.get("original_cost")
        if new_cost is not None and Decimal(str(new_cost)) != instance.original_cost:
            from decimal import Decimal as _Decimal

            allocated = instance.components.filter(status=AssetComponent.Status.ACTIVE).aggregate(
                total=Sum("original_cost")
            )["total"] or _Decimal("0")
            validated_data["base_cost"] = _Decimal(str(new_cost)) - allocated
        return super().update(instance, validated_data)

    def create(self, validated_data):
        from .services import next_asset_code, sync_asset_cost

        components_data = validated_data.pop("components_data", [])
        company = validated_data["company"]
        category = validated_data.get("category")
        if category is not None:
            seed_asset_categories(company)
        explicit_accounts = {f: validated_data.get(f) for f in ASSET_ACCOUNT_FIELDS if validated_data.get(f)}
        try:
            accounts = resolve_asset_accounts(company, category=category, explicit=explicit_accounts)
        except ValueError as exc:
            # فئة ناقصة أو حساب افتراضي غائب: 400 برسالة تسمّي الحقل،
            # لا 500 ولا إنشاء تلقائي للحساب في دليل الشركة.
            raise serializers.ValidationError(str(exc)) from exc
        if explicit_accounts:
            # حسابات اختارها المستخدم بنفسه: تُعلَّم يدوية فلا تمسّها مزامنة الفئة.
            validated_data.setdefault("accounts_source", Asset.AccountsSource.MANUAL)
        for field, account in accounts.items():
            validated_data.setdefault(field, account)
        validated_data["code"] = next_asset_code(company)
        if "depreciation_start_date" not in validated_data:
            validated_data["depreciation_start_date"] = validated_data["acquisition_date"]
        total_cost = validated_data["original_cost"]
        comp_total = sum((Decimal(str(c.get("original_cost", "0"))) for c in components_data), Decimal("0"))
        validated_data["base_cost"] = total_cost - comp_total
        # الاسم مولّد من مسار الفئة + الكود (+ التمييز) — يُحسب بعد الكود.
        validated_data["name_ar"] = ""
        asset = Asset.objects.create(**validated_data)
        asset.name_ar = asset.composed_name()
        asset.save(update_fields=["name_ar"])
        for comp in components_data:
            AssetComponent.objects.create(
                asset=asset,
                code=comp["code"],
                name_ar=comp["name_ar"],
                original_cost=Decimal(str(comp["original_cost"])),
                salvage_value=Decimal(str(comp.get("salvage_value", "0"))),
                useful_life_months=int(comp["useful_life_months"]),
                depreciation_start_date=comp.get("depreciation_start_date") or asset.depreciation_start_date,
            )
        sync_asset_cost(asset)
        return asset


class AssetEstimateChangeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    component_code = serializers.CharField(source="component.code", read_only=True, default=None)
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)

    class Meta:
        model = AssetEstimateChange
        fields = [
            "id",
            "asset",
            "asset_code",
            "asset_name",
            "component",
            "component_code",
            "effective_date",
            "reason",
            "old_salvage_value",
            "new_salvage_value",
            "old_remaining_life_months",
            "new_remaining_life_months",
            "old_declining_rate",
            "new_declining_rate",
            "old_remaining_units",
            "new_remaining_units",
            "book_value_at_effective",
            "accumulated_at_effective",
            "previous_monthly_amount",
            "new_monthly_amount",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        # اللقطة كلها من الخدمة — لا تُكتب من API مباشرة.
        read_only_fields = fields


class AssetDepreciationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    component_code = serializers.CharField(source="component.code", read_only=True, default=None)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = AssetDepreciation
        fields = [
            "id",
            "asset",
            "asset_code",
            "asset_name",
            "component",
            "component_code",
            "period_date",
            "amount",
            "is_partial",
            "journal_entry",
            "journal_number",
            "created_at",
        ]
        read_only_fields = fields


class AssetDisposalSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    component_code = serializers.CharField(source="component.code", read_only=True, default=None)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = AssetDisposal
        fields = [
            "id",
            "asset",
            "asset_code",
            "asset_name",
            "component",
            "component_code",
            "disposal_date",
            "proceeds",
            "treasury_account",
            "accumulated_depreciation",
            "net_book_value",
            "gain",
            "loss",
            "journal_entry",
            "journal_number",
            "reversal_journal",
            "reversed_at",
            "created_at",
        ]
        read_only_fields = fields


class AssetReplacementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    old_component_code = serializers.CharField(source="old_component.code", read_only=True)
    new_component_code = serializers.CharField(source="new_component.code", read_only=True)
    purchase_journal_number = serializers.CharField(source="purchase_journal.number", read_only=True, default=None)
    retirement_journal_number = serializers.CharField(source="retirement_journal.number", read_only=True, default=None)

    class Meta:
        model = AssetReplacement
        fields = [
            "id",
            "asset",
            "asset_code",
            "old_component",
            "old_component_code",
            "new_component",
            "new_component_code",
            "replacement_date",
            "new_cost",
            "valuation_amount",
            "is_warranty",
            "purchase_source",
            "treasury_account",
            "supplier_invoice",
            "purchase_journal",
            "purchase_journal_number",
            "retirement_journal",
            "retirement_journal_number",
            "status",
            "purchase_reversal_journal",
            "retirement_reversal_journal",
            "reversed_at",
            "created_at",
        ]
        read_only_fields = fields


class AssetProductionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = AssetProduction
        fields = ["id", "asset", "component", "production_date", "units", "notes", "created_at"]
        read_only_fields = ["created_at"]


class AssetProductionCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسجيل إنتاج فعلي لأصل بوحدات الإنتاج — الحمولة تُفحص قبل الخدمة.

    الـView كان يقرأ `request.data` مباشرة ويمرّر القيم كما هي إلى الخدمة:
    كمية نصية أو سالبة تصل إلى الخدمة، ومكوّن من أصل آخر يُبحث عنه فيُرفض
    برسالة خدمة لا برسالة حقل. الآن الحقول مفحوصة، والمكوّن مربوط بالأصل
    الذي في المسار.
    """

    # صدى الشركة: كل الشاشات ترسل company مع الحفظ؛ تُقبل القيمة المطابقة
    # لشركة الطلب وتُسقَط، وأي شركة أخرى تُرفض.
    company = serializers.PrimaryKeyRelatedField(read_only=True)
    component = serializers.PrimaryKeyRelatedField(
        queryset=AssetComponent.objects.all(), required=False, allow_null=True
    )
    production_date = serializers.DateField()
    units = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))
    notes = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")

    def validate_component(self, value):
        if value is None:
            return value
        asset = self.context.get("asset")
        if asset is not None and value.asset_id != asset.pk:
            raise serializers.ValidationError("المكوّن لا ينتمي إلى هذا الأصل.")
        return value


class AssetAdjustmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = AssetAdjustment
        fields = [
            "id",
            "asset",
            "component",
            "kind",
            "kind_label",
            "event_date",
            "amount",
            "new_book_value",
            "notes",
            "journal_entry",
            "journal_number",
            "created_at",
        ]
        read_only_fields = ["journal_entry", "journal_number", "created_at"]


class AssetImpairmentReversalSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    component_code = serializers.CharField(source="component.code", read_only=True, default=None)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    carrying_amount_after = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    is_capped = serializers.BooleanField(read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_journal_number = serializers.CharField(source="reversal_journal.number", read_only=True, default=None)

    class Meta:
        model = AssetImpairmentReversal
        fields = [
            "id",
            "asset",
            "asset_code",
            "asset_name",
            "component",
            "component_code",
            "impairment",
            "status",
            "status_label",
            "journal_entry",
            "journal_number",
            "event_date",
            "recoverable_value",
            "hypothetical_book_value",
            "carrying_amount_before",
            "reversal_amount",
            "carrying_amount_after",
            "is_capped",
            "notes",
            "journal_entry",
            "journal_number",
            "reversal_journal",
            "reversal_journal_number",
            "created_at",
            "posted_at",
            "reversed_at",
        ]
        # اللقطة والحالة والقيود من الخدمة فقط — لا تُكتب من API.
        read_only_fields = [
            "impairment",
            "status",
            "status_label",
            "hypothetical_book_value",
            "carrying_amount_before",
            "reversal_amount",
            "carrying_amount_after",
            "is_capped",
            "journal_entry",
            "journal_number",
            "reversal_journal",
            "reversal_journal_number",
            "created_at",
            "posted_at",
            "reversed_at",
        ]


class AssetCountLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)

    class Meta:
        model = AssetCountLine
        fields = ["id", "count", "asset", "asset_code", "asset_name", "found", "notes"]
        read_only_fields = ["count", "asset", "asset_code", "asset_name"]


class AssetCountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    status = serializers.ChoiceField(choices=AssetCount.Status.choices, read_only=True)
    lines = serializers.SerializerMethodField()
    missing_count = serializers.SerializerMethodField()

    class Meta:
        model = AssetCount
        fields = ["id", "company", "count_date", "status", "notes", "lines", "missing_count", "created_at"]
        read_only_fields = ["company", "created_at"]

    def _lines(self, obj):
        """أسطر الجرد داخل نطاق فرع الطلب.

        الجرد مستند على مستوى الشركة (لا حقل فرع عليه)، لكن أسطره أصول
        فروع. كانت القائمة تُرجع أسطر كل الفروع لمستخدم محدود بفرع، بينما
        الإنشاء والملخص يُصفّيان بالفرع — فيقرأ من القائمة ما مُنع من
        الملخص. التصفية تُجرى على الأسطر المجلوبة مسبقًا (prefetch) فلا
        استعلام لكل جرد. بلا نطاق فرع (مدير/كل الفروع) تبقى كما هي.
        """
        branch = self.context.get("branch")
        lines = list(obj.lines.all())
        if branch is None:
            return lines
        return [line for line in lines if line.asset.branch_id == branch.pk]

    def get_lines(self, obj):
        return AssetCountLineSerializer(self._lines(obj), many=True).data

    def get_missing_count(self, obj):
        return sum(1 for line in self._lines(obj) if not line.found)


class AssetMovementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    from_branch_name = serializers.CharField(source="from_branch.name", read_only=True, default=None)
    to_branch_name = serializers.CharField(source="to_branch.name", read_only=True, default=None)
    from_employee_name = serializers.CharField(source="from_employee.full_name_ar", read_only=True, default=None)
    to_employee_name = serializers.CharField(source="to_employee.full_name_ar", read_only=True, default=None)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    # قيد نقل الأصل بين الفروع (asset_branch_transfer): القيد مربوط بمصدره لا
    # بمفتاح على الحركة، فالحقلان يجيان من annotation فى الـqueryset.
    journal_entry = serializers.SerializerMethodField()
    journal_number = serializers.SerializerMethodField()

    class Meta:
        model = AssetMovement
        fields = [
            "id",
            "company",
            "asset",
            "asset_code",
            "asset_name",
            "document_number",
            "movement_date",
            "from_branch",
            "from_branch_name",
            "to_branch",
            "to_branch_name",
            "from_employee",
            "from_employee_name",
            "to_employee",
            "to_employee_name",
            "from_custodian",
            "to_custodian",
            "from_location",
            "to_location",
            "reason",
            "notes",
            "status",
            "status_label",
            "journal_entry",
            "journal_number",
            "created_at",
            "completed_at",
            "reversed_at",
        ]
        read_only_fields = [
            "company",
            "document_number",
            "journal_entry",
            "journal_number",
            "from_branch",
            "from_employee",
            "from_custodian",
            "from_location",
            "status",
            "created_at",
            "completed_at",
            "reversed_at",
        ]

    def validate(self, attrs):
        """حركة مكتملة/ملغاة لا تُعدَّل حقولها: الأثر رُحّل بالفعل."""
        attrs = super().validate(attrs)
        instance = self.instance
        if instance is not None and instance.status != "OPEN":
            locked = (
                "asset",
                "movement_date",
                "to_branch",
                "to_employee",
                "to_custodian",
                "to_location",
                "reason",
            )
            if any(field in attrs and attrs[field] != getattr(instance, field) for field in locked):
                raise serializers.ValidationError("حركة مكتملة أو ملغاة لا تُعدَّل — أنشئ حركة تصحيحية بدلًا من تعديلها.")
        if instance is not None and instance.status == "OPEN":
            # حركة مفتوحة تُعدَّل بقواعد الإنشاء نفسها: كان التعديل المباشر
            # يتجاوزها كلها (أصل الحركة، واختلاف الوجهة عن المكان الحالي)
            # فيُفتح نقل بلا وجهة حقيقية أو يُنقل أصل لم تُلتقط لقطته.
            if "asset" in attrs and attrs["asset"].pk != instance.asset_id:
                raise serializers.ValidationError(
                    {"asset": "لا يمكن تغيير أصل حركة قائمة — ألغِ الحركة وأنشئ حركة للأصل الصحيح."}
                )
            to_branch = attrs.get("to_branch", instance.to_branch)
            to_employee = attrs.get("to_employee", instance.to_employee)
            to_custodian = attrs.get("to_custodian", instance.to_custodian)
            to_location = attrs.get("to_location", instance.to_location)
            changed = (
                (to_branch is not None and to_branch.pk != instance.from_branch_id)
                or to_employee is not None
                or (bool(to_custodian) and to_custodian != instance.from_custodian)
                or (bool(to_location) and to_location != instance.from_location)
            )
            if not changed:
                raise serializers.ValidationError("الوجهة مطابقة للمكان الحالي — لا شيء يُنقل.")
        return attrs

    def get_journal_entry(self, obj):
        return getattr(obj, "transfer_journal_id", None)

    def get_journal_number(self, obj):
        return getattr(obj, "transfer_journal_number", None)


class AssetPhysicalInventoryLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    expected_branch_name = serializers.CharField(source="expected_branch.name", read_only=True, default=None)
    counted_branch_name = serializers.CharField(source="counted_branch.name", read_only=True, default=None)
    result_label = serializers.CharField(source="get_result_display", read_only=True)
    resolution_label = serializers.CharField(source="get_resolution_display", read_only=True)
    movement_number = serializers.CharField(source="movement.document_number", read_only=True, default=None)

    class Meta:
        model = AssetPhysicalInventoryLine
        fields = [
            "id",
            "inventory",
            "asset",
            "asset_code",
            "asset_name",
            "expected_branch",
            "expected_branch_name",
            "expected_location",
            "expected_custodian",
            "counted_branch",
            "counted_branch_name",
            "counted_location",
            "counted_custodian",
            "found",
            "result",
            "result_label",
            "resolved",
            "resolution",
            "resolution_label",
            "resolution_note",
            "movement",
            "movement_number",
            "notes",
        ]
        read_only_fields = [
            "inventory",
            "asset",
            "expected_branch",
            "expected_location",
            "expected_custodian",
            "result",
            "resolved",
            "resolution",
            "resolution_note",
            "movement",
        ]


class AssetPhysicalInventorySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = AssetPhysicalInventoryLineSerializer(many=True, read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    found_count = serializers.SerializerMethodField()
    missing_count = serializers.SerializerMethodField()
    moved_count = serializers.SerializerMethodField()
    unresolved_count = serializers.SerializerMethodField()

    class Meta:
        model = AssetPhysicalInventory
        fields = [
            "id",
            "company",
            "document_number",
            "branch",
            "branch_name",
            "count_date",
            "status",
            "status_label",
            "notes",
            "lines",
            "found_count",
            "missing_count",
            "moved_count",
            "unresolved_count",
            "created_at",
        ]
        read_only_fields = ["company", "document_number", "created_at"]

    def validate(self, attrs):
        """حالة الجرد وفرعه لا تُكتب من الشاشة.

        الإتمام خدمة تُحلّل الفروقات وتنشئ الحركات، والفرع يحدّد ما يُعدّ؛
        تمريرهما بـPATCH كان يُتمّ جردًا بلا أي أثر أو ينقل جرد فرع إلى
        فرع آخر بلا خدمة. ملاحظات الجرد وحدها تُعدَّل بعد الإنشاء.
        """
        instance = self.instance
        if instance is not None:
            for field, label in (("status", "حالة الجرد"), ("branch", "فرع الجرد")):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {field: f"{label} لا يُغيَّر من شاشة التعديل — استخدم إتمام الجرد أو أنشئ جردًا للفرع المطلوب."}
                    )
            if "count_date" in attrs and attrs["count_date"] != instance.count_date:
                raise serializers.ValidationError(
                    {"count_date": "تاريخ الجرد لا يُغيَّر بعد إنشائه — المتوقع حُفظ لحظته؛ أنشئ جردًا بتاريخه."}
                )
        return attrs

    def _lines(self, obj):
        return obj.lines.all()

    def get_found_count(self, obj):
        return sum(1 for line in self._lines(obj) if line.result == AssetPhysicalInventoryLine.Result.FOUND)

    def get_missing_count(self, obj):
        return sum(1 for line in self._lines(obj) if line.result == AssetPhysicalInventoryLine.Result.MISSING)

    def get_moved_count(self, obj):
        return sum(1 for line in self._lines(obj) if line.result == AssetPhysicalInventoryLine.Result.MOVED)

    def get_unresolved_count(self, obj):
        return sum(
            1
            for line in self._lines(obj)
            if not line.resolved and line.result != AssetPhysicalInventoryLine.Result.FOUND
        )


class AssetInsuranceCollectionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = AssetInsuranceCollection
        fields = [
            "id",
            "claim",
            "collection_date",
            "amount",
            "treasury_account",
            "treasury_name",
            "journal_entry",
            "journal_number",
            "created_at",
        ]
        read_only_fields = fields


class AssetInsuranceClaimSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.code", read_only=True)
    asset_name = serializers.CharField(source="asset.name_ar", read_only=True)
    incident_type_label = serializers.CharField(source="get_incident_type_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    outstanding_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    entitlement_journal_number = serializers.SerializerMethodField()
    collections = AssetInsuranceCollectionSerializer(many=True, read_only=True)

    class Meta:
        model = AssetInsuranceClaim
        fields = [
            "id",
            "asset",
            "asset_code",
            "asset_name",
            "incident_date",
            "incident_type",
            "incident_type_label",
            "description",
            "net_book_value_at_incident",
            "damage_loss_amount",
            "damage_adjustment",
            "claimed_amount",
            "approved_amount",
            "approval_date",
            "entitlement_journal",
            "entitlement_journal_number",
            "approval_reversal_journal",
            "collected_amount",
            "outstanding_amount",
            "status",
            "status_label",
            "collections",
            "created_at",
        ]
        read_only_fields = [
            "net_book_value_at_incident",
            "damage_adjustment",
            "approved_amount",
            "approval_date",
            "entitlement_journal",
            "approval_reversal_journal",
            "collected_amount",
            "status",
            "created_at",
        ]

    def get_entitlement_journal_number(self, obj):
        return obj.entitlement_journal.number if obj.entitlement_journal_id else None


class AssetTreasuryActionSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """اقتناء نقدي: حساب خزينة نشط من شركة الطلب.

    كان الـView يمرّر رقم الحساب كما وصل؛ رقم نصي أو حساب شركة أخرى كان
    يصل إلى الخدمة ويُرفض برسالة خدمة لا برسالة حقل.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())


class AssetAcquireInvoiceSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """اقتناء بفاتورة مورّد: المورّد من شركة الطلب والمبلغ موجب.

    ``amount`` إجمالي الفاتورة شاملًا الضريبة، و``tax_rate`` نسبتها المئوية.
    بلا ``tax_rate`` تبقى الفاتورة بلا ضريبة (السلوك القديم)، وبها تُفصل
    الضريبة عن تكلفة الأصل: مدين الأصل بالصافي ومدين 2100 بالضريبة ودائن
    المورّد بالإجمالي — وإلا رُسملت الضريبة في تكلفة الأصل وضاعت مدخلاتها
    من الإقرار ومن 2100 (بند ٧ العالي، تقرير ٢٦ ديسمبر).
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all())
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
        allow_null=True,
    )
    invoice_date = BlankableDateField()
    invoice_number = serializers.CharField(max_length=64, required=False, allow_blank=True, allow_null=True)


class AssetDisposeSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """استبعاد أصل: تاريخ الاستبعاد مطلوب، والعائد لا يكون سالبًا،
    وحساب الخزينة اختياري ومن شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    disposal_date = serializers.DateField()
    proceeds = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )


class AssetDisposeComponentSerializer(AssetDisposeSerializer):
    """استبعاد مكوّن: نفس حقول الاستبعاد مع المكوّن داخل الأصل."""

    component = serializers.PrimaryKeyRelatedField(queryset=AssetComponent.objects.all())

    def validate_component(self, value):
        asset = self.context.get("asset")
        if asset is not None and value.asset_id != asset.pk:
            raise serializers.ValidationError("المكوّن لا ينتمي إلى هذا الأصل.")
        return value


class AssetReplaceComponentSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """استبدال مكوّن: المكوّن القديم داخل الأصل، والتكلفة والعمر موجبان."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    old_component = serializers.PrimaryKeyRelatedField(queryset=AssetComponent.objects.all())
    replacement_date = serializers.DateField()
    new_code = serializers.CharField(max_length=64)
    new_name = serializers.CharField(max_length=255)
    # استبدال الضمان قد يكون بلا تكلفة (قيمته من valuation_amount) — الصفر مسموح.
    new_cost = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0"))
    new_life_months = serializers.IntegerField(min_value=1)
    new_salvage = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    purchase_source = serializers.ChoiceField(choices=AssetReplacement.PurchaseSource.choices)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(), required=False, allow_null=True)
    invoice_number = serializers.CharField(max_length=64, required=False, allow_blank=True, allow_null=True)
    is_warranty = serializers.BooleanField(required=False, default=False)
    valuation_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )

    def validate_old_component(self, value):
        asset = self.context.get("asset")
        if asset is not None and value.asset_id != asset.pk:
            raise serializers.ValidationError("المكوّن القديم لا ينتمي إلى هذا الأصل.")
        return value


class AssetChangeEstimateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تغيير تقدير إهلاك مؤرخ: التاريخ والسبب إلزاميان، والقيم الجديدة أعداد
    موجبة إن أُرسلت."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    component = serializers.PrimaryKeyRelatedField(
        queryset=AssetComponent.objects.all(), required=False, allow_null=True
    )
    effective_date = serializers.DateField()
    reason = serializers.CharField(max_length=500)
    new_salvage_value = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0")
    )
    new_remaining_life_months = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    new_declining_rate = serializers.DecimalField(
        max_digits=9, decimal_places=4, required=False, allow_null=True, min_value=Decimal("0.0001")
    )
    new_remaining_units = serializers.DecimalField(
        max_digits=14, decimal_places=3, required=False, allow_null=True, min_value=Decimal("0.001")
    )

    def validate_component(self, value):
        if value is None:
            return value
        asset = self.context.get("asset")
        if asset is not None and value.asset_id != asset.pk:
            raise serializers.ValidationError("المكوّن لا ينتمي إلى هذا الأصل.")
        return value


class _AssetAdjustmentInputSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """أساس مشترك لانخفاض القيمة وإعادة التقييم: المكوّن داخل الأصل والتاريخ
    مطلوبان، والقيمة المالية في المسلسلين الفرعيين."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    component = serializers.PrimaryKeyRelatedField(
        queryset=AssetComponent.objects.all(), required=False, allow_null=True
    )
    event_date = serializers.DateField()
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")

    def validate_component(self, value):
        if value is None:
            return value
        asset = self.context.get("asset")
        if asset is not None and value.asset_id != asset.pk:
            raise serializers.ValidationError("المكوّن لا ينتمي إلى هذا الأصل.")
        return value


class AssetImpairSerializer(_AssetAdjustmentInputSerializer):
    """انخفاض قيمة: المبلغ موجب."""

    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))


class AssetRevalueSerializer(_AssetAdjustmentInputSerializer):
    """إعادة تقييم: القيمة الدفترية الجديدة موجبة بدل المبلغ."""

    new_book_value = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))


class AssetMovementCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """نقل أصل: الأصل والوجهة من شركة الطلب، وتاريخ النقل مطلوب.

    كان الـView يقرأ `request.data` مباشرة: معرّفات نصية تُمرَّر إلى
    استعلامات، وتاريخ نصي يصل إلى الخدمة، وحقول مجهولة تُسقَط بصمت.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    asset = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all())
    movement_date = serializers.DateField()
    to_branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    to_employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all(), required=False, allow_null=True)
    to_custodian = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    to_location = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")


class AssetCountCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إنشاء جرد أصول: تاريخ الجرد مطلوب وملاحظات اختيارية."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    count_date = serializers.DateField()
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")


class AssetCountMarkLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عدّ سطر جرد: موجود/غير موجود وملاحظة اختيارية.

    `found` بلا افتراض صريح كان bool(None) = False، فيُصفَّر السطر إن
    لم يُرسل الحقل؛ الآن الحقل Boolean حقيقي، والملاحظة لا تُمس إن لم
    تُرسل.
    """

    found = serializers.BooleanField(required=False, default=False)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class AssetImpairmentReversalCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس اضمحلال: الأصل من شركة الطلب، والقيمة القابلة للاسترداد موجبة،
    والمكوّن داخل الأصل."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    asset = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all())
    component = serializers.PrimaryKeyRelatedField(
        queryset=AssetComponent.objects.all(), required=False, allow_null=True
    )
    recoverable_value = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0"))
    event_date = serializers.DateField()
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")

    def validate(self, attrs):
        component = attrs.get("component")
        asset = attrs.get("asset")
        if component is not None and asset is not None and component.asset_id != asset.pk:
            raise serializers.ValidationError({"component": "المكوّن لا ينتمي إلى هذا الأصل."})
        return attrs


class AssetReversalDateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تاريخ عكس اختياري (وإلا تاريخ اليوم) — يقبل "" كما ترسله الشاشة."""

    reversal_date = BlankableDateField()


class AssetAdjustmentReversalSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس تعديل قيمة أصل: سبب إلزامي وتاريخ عكس اختياري."""

    reason = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    event_date = BlankableDateField()


class AssetAdjustmentReversalDocumentSerializer(serializers.ModelSerializer):
    """مستند عكس تعديل قيمة أصل — للعرض بعد الإنشاء (لا للحمولة)."""

    journal_entry_number = serializers.CharField(source="journal_entry.number", read_only=True)
    reversal_journal_number = serializers.SerializerMethodField()
    kind = serializers.CharField(source="adjustment.kind", read_only=True)

    class Meta:
        model = AssetAdjustmentReversal
        fields = (
            "id",
            "adjustment",
            "asset",
            "component",
            "status",
            "event_date",
            "amount",
            "reason",
            "kind",
            "journal_entry",
            "journal_entry_number",
            "reversal_journal",
            "reversal_journal_number",
            "created_at",
        )

    def get_reversal_journal_number(self, obj):
        return obj.reversal_journal.number if obj.reversal_journal_id else None


class AssetInsuranceClaimCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """مطالبة تأمين: الأصل من شركة الطلب، والمبلغ المطالب موجب، ونوع الحادث
    من قائمة النموذج، وخسارة التلف لا تكون سالبة."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    asset = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all())
    incident_date = serializers.DateField()
    claimed_amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    incident_type = serializers.ChoiceField(
        choices=AssetInsuranceClaim.IncidentType.choices, required=False, default="DAMAGE"
    )
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")
    damage_loss_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    post_damage_loss = serializers.BooleanField(required=False, default=False)


class AssetInsuranceApproveSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """اعتماد التعويض: المبلغ المعتمد موجب وتاريخ الاعتماد مطلوب."""

    approved_amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    approval_date = serializers.DateField()


class AssetInsuranceCollectSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تحصيل التعويض: مبلغ موجب وتاريخ تحصيل وحساب خزينة من شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    collection_date = serializers.DateField()
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())


class AssetInsuranceReverseCollectionSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس تحصيل: معرّف التحصيل داخل المطالبة."""

    collection = serializers.IntegerField(min_value=1)


class AssetInsuranceSettleSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسوية مطالبة: المبلغ المتفق عليه موجب وتاريخ التسوية مطلوب."""

    settlement_amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    settlement_date = serializers.DateField()


class AssetPhysicalInventoryCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """جرد فعلي: تاريخ الجرد مطلوب، والفرع اختياري ومن شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    count_date = serializers.DateField()
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")


class AssetPhysicalLineMarkSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عدّ سطر جرد فعلي: ما يُرسل يُحدَّث، وما لا يُرسل يبقى كما هو."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    counted_branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    counted_location = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    counted_custodian = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    found = serializers.BooleanField(required=False)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class AssetPhysicalLineResolveSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """معالجة فرق جرد: القرار مطلوب والملاحظة اختيارية."""

    resolution = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class AssetDepreciationRunSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تشغيل الإهلاك الشهري: سنة وشهر صحيحان."""

    year = serializers.IntegerField(
        min_value=2000,
        max_value=2200,
        error_messages={
            "min_value": "السنة غير صحيحة.",
            "max_value": "السنة غير صحيحة.",
            "invalid": "السنة غير صحيحة.",
        },
    )
    month = serializers.IntegerField(
        min_value=1,
        max_value=12,
        error_messages={
            "min_value": "الشهر غير صحيح.",
            "max_value": "الشهر غير صحيح.",
            "invalid": "الشهر غير صحيح.",
        },
    )
