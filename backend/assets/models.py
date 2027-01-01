"""نماذج الأصول الثابتة — سجل الأصول، المكونات، الإهلاك، الاستبعاد، الاستبدال.

التصميم مستوحى من تطبيق erpsystem القديم (assets) مع تصحيحات مقصودة:
- فاتورة المورّد للأصل علاقة عادية (FK) من الفاتورة إلى الأصل، لا OneToOne،
  فيجوز لأصل واحد عدة فواتير (انظر purchasing.PurchaseInvoice.asset).
- تكلفة الأصل الإجمالية (`original_cost`) تُحافَظ عليها من الخدمات في كل
  تغيير للمكونات (base_cost + مجموع المكونات النشطة)، لا بفحص لحظة الإنشاء
  فقط — فحص الإنشاء وحده كان يفسد بعد أول استبدال يغيّر التكلفة.
- المكونات تشارك حسابات الأصل الأم الخمسة (كما اشترط التطبيق القديم)،
  فلا حسابات منفصلة للمكونات ولا انقسام بين السجل ودفتر الأستاذ.
- الإهلاك قسط ثابت شهري فقط في هذه المرحلة؛ المكون له تكلفة وعمر مستقلان
  ويُهلك كوحدة مستقلة ضمن قيد الشهر المجمّع للأصل.
"""

import calendar
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum
from core.clock import today as clock_today

MONEY = {"max_digits": 15, "decimal_places": 2}


def _raise_cycle(message: str):
    """خطأ الدورة الافتراضي في مسار الحفظ المباشر: رسالة عربية واضحة."""
    raise ValueError(message)


class AssetCategory(models.Model):
    """فئة أصل (أراضٍ، مبانٍ، سيارات...) مع حسابات افتراضية اختيارية."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="asset_categories",
    )
    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("اسم الفئة", max_length=180)
    # حسابات افتراضية للفئة — إن لم تُضبط استُخدمت حسابات النظام (1400/1410/...).
    asset_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الأصل",
        related_name="asset_categories_cost",
    )
    accumulated_depreciation_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مجمع الإهلاك",
        related_name="asset_categories_accum",
    )
    depreciation_expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف الإهلاك",
        related_name="asset_categories_expense",
    )
    disposal_gain_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب أرباح الاستبعاد",
        related_name="asset_categories_gain",
    )
    disposal_loss_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب خسائر الاستبعاد",
        related_name="asset_categories_loss",
    )
    # شجرة التصنيفات: فئة أعلى اختيارية. الأصل يُسجَّل على فئة **فرعية**
    # (ورقة) لأن الفئة الأعلى تجميع فقط.
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفئة الأعلى",
        related_name="children",
    )
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "فئة أصل"
        verbose_name_plural = "فئات الأصول"
        unique_together = [("company", "code")]
        ordering = ["company", "code"]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"

    # أقصى عمق مقبول لشجرة التصنيفات: أبعد من كده دورة لا شجرة.
    MAX_DEPTH = 20

    def assert_no_cycle(self, parent=None, *, error=_raise_cycle):
        """يرفض الدورة في الشجرة: الفئة تحت نفسها أو تحت فرع منها.

        الفحص هنا لأن ``clean()`` وحدها لا تُنادى من كل مسار حفظ
        (السيريالايزر وadmin بيحفظوا بلا full_clean)، فدورة واحدة تكفي
        لتحويل الشجرة إلى حلقة لا نهائية. تُنادى من ``save()`` ومن
        ``validate()`` في السيريالايزر معًا.
        """
        target = parent if parent is not None else (self.parent if self.parent_id else None)
        if target is None:
            return
        if target.company_id != self.company_id:
            raise error("الفئة الأعلى يجب أن تتبع نفس الشركة.")
        if self.pk and target.pk == self.pk:
            raise error("مش ممكن تحط الفئة تحت نفسها أو تحت فرع منها.")
        if not self.pk:
            return
        node, guard = target, 0
        while node is not None and guard <= self.MAX_DEPTH:
            if node.pk == self.pk:
                raise error("مش ممكن تحط الفئة تحت نفسها أو تحت فرع منها.")
            node = node.parent
            guard += 1

    def ancestors(self):
        """سلسلة الفئة من الجذر حتى نفسها."""
        chain, node, guard = [], self, 0
        while node is not None and guard <= self.MAX_DEPTH:
            chain.append(node)
            node = node.parent
            guard += 1
        if guard > self.MAX_DEPTH:
            raise ValueError(
                "شجرة تصنيفات الأصول فيها دورة (فئة أبوها في نسلها) — صحّح علاقة «الفئة الأعلى» قبل استخدام التصنيف."
            )
        return list(reversed(chain))

    def save(self, *args, **kwargs):
        # كل مسار حفظ (سيريالايزر، admin، سكربت) يمرّ من هنا — فحص الدورة
        # لا يعتمد على full_clean التي لا تُنادى تلقائيًا.
        if self.parent_id:
            self.assert_no_cycle()
        return super().save(*args, **kwargs)

    @property
    def path_label(self) -> str:
        """مسار الفئة كاملًا: «سيارات / سيارات ركوب / تويوتا»."""
        return " / ".join(node.name_ar for node in self.ancestors())

    @property
    def has_children(self) -> bool:
        return self.children.exists()

    def clean(self):
        super().clean()
        if self.parent_id:
            self.assert_no_cycle(error=lambda message: ValidationError({"parent": message}))
        for field in (
            "asset_account",
            "accumulated_depreciation_account",
            "depreciation_expense_account",
            "disposal_gain_account",
            "disposal_loss_account",
        ):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})


class Asset(models.Model):
    """أصل ثابت في السجل — تكلفته ومجمع إهلاكه وقيمته الدفترية."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        DISPOSED = "DISPOSED", "مستبعد"
        # اقتناء أُلغي قبل أي إهلاك: الأصل يبقى في السجل للتدقيق (لا يُحذف)،
        # وكل عمليات الأصل ترفض غير النشط، فالإلغاء يقفله عن الإهلاك والاستبعاد.
        CANCELLED = "CANCELLED", "ملغى"

    class Method(models.TextChoices):
        STRAIGHT_LINE = "STRAIGHT_LINE", "القسط الثابت"
        DECLINING_BALANCE = "DECLINING_BALANCE", "القسط المتناقص"
        UNITS_OF_PRODUCTION = "UNITS_OF_PRODUCTION", "وحدات الإنتاج"

    class AcquisitionSource(models.TextChoices):
        NONE = "NONE", "لم يُقتنَ بعد"
        CASH = "CASH", "نقدي (خزينة/بنك)"
        SUPPLIER_INVOICE = "SUPPLIER_INVOICE", "فاتورة مورّد (آجلة)"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="assets",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="assets",
    )
    category = models.ForeignKey(
        AssetCategory,
        on_delete=models.PROTECT,
        verbose_name="الفئة",
        related_name="assets",
    )
    code = models.CharField("كود الأصل", max_length=32)
    # الاسم مولّد لا مكتوب: مسار الفئة + الكود + التمييز (لوحة/سيريال).
    name_ar = models.CharField("اسم الأصل", max_length=255)
    distinguisher = models.CharField("التمييز (لوحة/سيريال)", max_length=120, blank=True)
    description = models.TextField("الوصف", blank=True)
    location = models.CharField("الموقع", max_length=255, blank=True)
    custodian = models.CharField("العهدة / المسؤول", max_length=255, blank=True)
    serial_number = models.CharField("الرقم التسلسلي", max_length=128, blank=True)
    acquisition_date = models.DateField("تاريخ الاقتناء")
    depreciation_start_date = models.DateField("بداية الإهلاك")
    # التكلفة الإجمالية المرسملة = base_cost + مجموع تكاليف المكونات النشطة.
    # تُحدَّث من الخدمات عند كل تغيير للمكونات (انظر sync_asset_cost).
    base_cost = models.DecimalField("التكلفة غير الموزعة على مكونات", **MONEY, default=Decimal("0"))
    original_cost = models.DecimalField("التكلفة الأصلية", **MONEY)
    salvage_value = models.DecimalField("القيمة التخريدية", **MONEY, default=Decimal("0"))
    useful_life_months = models.PositiveIntegerField("العمر الإنتاجي (شهر)")
    depreciation_method = models.CharField(
        "طريقة الإهلاك", max_length=24, choices=Method.choices, default=Method.STRAIGHT_LINE
    )
    # القسط المتناقص: معدل الإهلاك % من القيمة الدفترية سنويًا كنسبة من
    # معدل القسط الثابت (200 = ضعف القسط الثابت، أي المتناقص المضاعف).
    declining_rate = models.DecimalField(
        "معدل الإهلاك المتناقص %", max_digits=5, decimal_places=2, default=Decimal("200")
    )
    # وحدات الإنتاج: إجمالي الوحدات المتوقعة طوال عمر الأصل (للإهلاك
    # حسب الإنتاج الفعلي المسجَّل في AssetProduction).
    total_units = models.DecimalField("إجمالي الوحدات المتوقعة", max_digits=14, decimal_places=3, default=Decimal("0"))
    # التأمين على الأصل — حقلا التاريخ يُستخدمان في تنبيهات قرب الانتهاء.
    insurance_company = models.CharField("شركة التأمين", max_length=255, blank=True)
    insurance_policy_no = models.CharField("رقم بوليصة التأمين", max_length=128, blank=True)
    insurance_expiry = models.DateField("انتهاء التأمين", null=True, blank=True)
    asset_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الأصل",
        related_name="assets_cost",
    )
    accumulated_depreciation_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب مجمع الإهلاك",
        related_name="assets_accum",
    )
    depreciation_expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب مصروف الإهلاك",
        related_name="assets_expense",
    )
    disposal_gain_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب أرباح الاستبعاد",
        related_name="assets_gain",
    )
    disposal_loss_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب خسائر الاستبعاد",
        related_name="assets_loss",
    )
    acquisition_source = models.CharField(
        "مصدر الاقتناء", max_length=24, choices=AcquisitionSource.choices, default=AcquisitionSource.NONE
    )
    acquisition_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الاقتناء",
        related_name="acquired_assets",
    )
    acquisition_treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة خزينة الاقتناء",
        related_name="asset_acquisitions",
    )

    class AccountsSource(models.TextChoices):
        CATEGORY = "CATEGORY", "من الفئة"
        MANUAL = "MANUAL", "محددة يدويًا"

    # مصدر الحسابات الخمسة: من الفئة (تُزامن تلقائيًا عند تغييرها) أو
    # محددة يدويًا على الأصل (لا تُمسّ بالمزامنة إلا بقرار صريح).
    accounts_source = models.CharField(
        "مصدر الحسابات",
        max_length=12,
        choices=AccountsSource.choices,
        default=AccountsSource.CATEGORY,
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    disposed_at = models.DateField("تاريخ الاستبعاد", null=True, blank=True)
    disposal_proceeds = models.DecimalField("متحصلات الاستبعاد", **MONEY, null=True, blank=True)
    disposal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الاستبعاد",
        related_name="disposed_assets",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("تاريخ التحديث", auto_now=True)

    class Meta:
        verbose_name = "أصل ثابت"
        verbose_name_plural = "الأصول الثابتة"
        unique_together = [("company", "code")]
        ordering = ["company", "code"]
        constraints = [
            # >= 0 لا > 0: أصل استُبعدت كل مكوناته ولم يبق له جزء أساسي
            # تكلفته صفر شرعًا ويُغلق تلقائيًا (انظر maybe_retire_empty_asset).
            models.CheckConstraint(condition=Q(original_cost__gte=0), name="ck_asset_cost_nonnegative"),
            models.CheckConstraint(condition=Q(salvage_value__gte=0), name="ck_asset_salvage_nonnegative"),
            models.CheckConstraint(condition=Q(useful_life_months__gt=0), name="ck_asset_life_positive"),
            models.CheckConstraint(condition=Q(base_cost__gte=0), name="ck_asset_base_cost_nonnegative"),
            # التمييز فريد داخل الفئة: عربيتان بنفس اللوحة في نفس التصنيف
            # غلط إدخال لا أصلان.
            models.UniqueConstraint(
                fields=["company", "category", "distinguisher"],
                condition=~Q(distinguisher=""),
                name="uq_asset_category_distinguisher",
            ),
        ]

    def composed_name(self) -> str:
        """اسم الأصل المولّد: مسار الفئة — الكود — التمييز (إن وُجد)."""
        parts = [self.category.path_label if self.category_id else "", self.code or ""]
        if (self.distinguisher or "").strip():
            parts.append(self.distinguisher.strip())
        return " — ".join(part for part in parts if part)

    def __str__(self):
        return f"{self.code} — {self.name_ar}"

    def __init__(self, *args, **kwargs):
        # هل مرّر المنشئ «الجزء الأساسي» صراحةً؟ يحدّد `save()` هل يشتقه.
        # التمرير قد يكون باسم الحقل **أو موضعيًا**: منشئ Django يقبل قيم
        # الحقول موضعيًا بترتيب `concrete_fields`، والفحص على `kwargs` وحده
        # كان يعدّ القيمة الموضعية غير ممرَّرة فيشتق الأساس من التكلفة
        # الأصلية — أصل موزّع على مكونات (`base_cost=0` موضعيًا) كان ياخد
        # أساسًا يساوي التكلفة كلها، فيتضاعف إهلاكه مع إهلاك مكوناته.
        given = "base_cost" in kwargs
        if not given and args:
            index = next(
                (position for position, field in enumerate(self._meta.concrete_fields) if field.name == "base_cost"),
                None,
            )
            given = index is not None and index < len(args)
        self._base_cost_given = given
        super().__init__(*args, **kwargs)

    def save(self, *args, **kwargs):
        """يشتق `base_cost` عند الإنشاء إن لم يمرّره المنشئ.

        `AssetSerializer` كان المسار الوحيد الذي يحسب
        `base_cost = original_cost − المكونات`، فأصل يُنشأ من غيره (ORM،
        استيراد، admin، سكربت) يبقى `base_cost = صفر`، و`units()` لا
        تولّد له وحدة أساسية، فيُتخطّى إهلاكه بصمت («لا قسط مستحق»)
        بلا خطأ ولا أثر. الاشتقاق هنا مرة واحدة لكل مسارات الإنشاء.

        القاعدة: أصل بلا مكونات ولا جزء أساسي مذكور، تكلفته كلها جزؤه
        الأساسي. من يوزّع التكلفة على مكونات يمرّر `base_cost` صراحةً
        (المسلسل يمرّره دائمًا — للتفصيل على مكونات `0`، وللأصل العادي
        بالباقي)، فيبقى سلوكه كما هو ولا يُمسّ.

        لا اشتقاق على التعديل: قراءة النموذج من القاعدة تمرّر الحقل،
        والحفظ بعد الإنشاء لا يغيّر توزيعًا اختاره المستخدم.
        """
        if self._state.adding and not self._base_cost_given and not self.base_cost and self.original_cost:
            self.base_cost = self.original_cost
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع لا يتبع الشركة."})
        if self.category_id and self.category.company_id != self.company_id:
            raise ValidationError({"category": "الفئة لا تتبع الشركة."})
        if self.salvage_value > self.original_cost:
            raise ValidationError({"salvage_value": "القيمة التخريدية لا يمكن أن تتجاوز التكلفة."})
        # طريقة وحدات الإنتاج بلا إجمالي وحدات: القسمة على صفر في محرك
        # الإهلاك (سعر الوحدة = القاعدة ÷ إجمالي الوحدات). المسلسل يرفضها
        # عند الحفظ، وهذا حارس ثانٍ لكل مسار برمجي آخر (استيراد، سكربت).
        if self.depreciation_method == self.Method.UNITS_OF_PRODUCTION and (
            self.total_units is None or Decimal(str(self.total_units)) <= 0
        ):
            raise ValidationError(
                {"total_units": "طريقة الإهلاك «وحدات الإنتاج» تحتاج إجمالي وحدات متوقعة أكبر من صفر."}
            )
        if self.depreciation_start_date < self.acquisition_date:
            raise ValidationError({"depreciation_start_date": "بداية الإهلاك لا تسبق تاريخ الاقتناء."})
        for field in (
            "asset_account",
            "accumulated_depreciation_account",
            "depreciation_expense_account",
            "disposal_gain_account",
            "disposal_loss_account",
        ):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})

    # -- وحدات الإهلاك: الجزء غير الموزع + كل مكوّن نشط -------------------
    def units(self):
        """قائمة وحدات الإهلاك: (component أو None، التكلفة، التخريدية، العمر، البداية).

        القيمة التخريدية على مستوى الأصل لا تضيع عند تقسيمه لمكونات:
        إن كان مجموع تخريدية المكونات أقل من تخريدية الأصل، يُوزَّع
        الفرق على الوحدات بنسبة التكلفة، فيكون إجمالي القابل للإهلاك
        = التكلفة − تخريدية الأصل دائمًا. تخريدية المكونات الأكبر
        تُحترم كما هي.
        """
        result = []
        if self.base_cost > 0:
            result.append([None, self.base_cost, Decimal("0"), self.useful_life_months, self.depreciation_start_date])
        if "components" in getattr(self, "_prefetched_objects_cache", {}):
            components = (c for c in self.components.all() if c.status == AssetComponent.Status.ACTIVE)
        else:
            components = self.components.filter(status=AssetComponent.Status.ACTIVE).order_by("code")
        for comp in components:
            result.append(
                [
                    comp,
                    comp.original_cost,
                    comp.salvage_value,
                    comp.useful_life_months,
                    comp.depreciation_start_date or self.depreciation_start_date,
                ]
            )
        if not result:
            return []
        own = sum((u[2] for u in result), Decimal("0"))
        shortfall = self.salvage_value - own
        if shortfall > 0:
            # التوزيع على السعة المتاحة لكل وحدة (التكلفة − التخريدية) لا على
            # التكلفة وحدها: السقف كان يُطبَّق على نصيب محسوب بالتكلفة، فقد
            # تبلغ وحدةٌ سقفها فيبقى جزء من التخريدية غير موزَّع، فيُهلَّك من
            # الأصل أكثر من (التكلفة − التخريدية) ويُغلق الاستبعاد بفرق معلَّق.
            capacity = [max(Decimal("0"), u[1] - u[2]) for u in result]
            total_capacity = sum(capacity, Decimal("0"))
            allocated = Decimal("0")
            for i, unit in enumerate(result):
                if total_capacity <= 0:
                    break
                if i == len(result) - 1:
                    share = shortfall - allocated
                else:
                    share = (shortfall * capacity[i] / total_capacity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                share = max(Decimal("0"), min(share, capacity[i]))
                unit[2] += share
                allocated += share
        return [tuple(u) for u in result]

    def accumulated_for_unit(self, component, as_of=None):
        """مجمع إهلاك وحدة (مكوّن أو الجزء الأساسي) من سطور الإهلاك المرحّلة
        + انخفاضات القيمة المرحّلة (الاضمحلال يخفض القيمة الدفترية عبر
        المجمع، مثل الإهلاك) − عكسات الاضمحلال المرحّلة (العكس مدين
        المجمع فيعيد القيمة الدفترية). المسودة والمعكوس لا يؤثران.

        الرصيد الحالي يُحسب حتى اليوم فقط: تشغيل إهلاك شهر مستقبلي (أو
        اضمحلال/عكسه بتاريخ لاحق) يُرحَّل بقيده وتاريخه، لكنه لا يخفض
        القيمة الدفترية اليوم — وإلا ظهر الأصل مضمحلًا بشهر لم يأتِ بعد.
        """
        list_values = getattr(self, "_list_value_maps", None)
        if list_values is not None:
            _, month_end, maps = list_values
            if as_of is None or as_of == month_end:
                suffix = "" if as_of is None else "_asof"
                key = (self.pk, None if component is None else component.pk)
                return (
                    maps["dep" + suffix].get(key, 0)
                    + maps["imp" + suffix].get(key, 0)
                    - maps["rev" + suffix].get(key, 0)
                )
        rows = self.depreciations.filter(component=component, journal_entry__status="POSTED")
        impair_qs = self.adjustments.filter(component=component, kind=AssetAdjustment.Kind.IMPAIRMENT)
        reversal_qs = self.impairment_reversals.filter(
            component=component, status=AssetImpairmentReversal.Status.POSTED
        )
        if as_of is not None:
            rows = rows.filter(period_date__lte=as_of)
            impair_qs = impair_qs.filter(event_date__lte=as_of)
            reversal_qs = reversal_qs.filter(event_date__lte=as_of)
        total = rows.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        impair = impair_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        reversed_impairment = reversal_qs.aggregate(total=Sum("reversal_amount"))["total"] or Decimal("0")
        return total + impair - reversed_impairment

    def disposed_as_of(self, day=None):
        """هل الاستبعاد واقع فعلًا في هذا اليوم (لا مجرد مسجَّل بتاريخ لاحق)؟"""
        if self.status != self.Status.DISPOSED:
            return False
        day = day or clock_today()
        list_values = getattr(self, "_list_value_maps", None)
        if list_values is not None and day == list_values[0]:
            return self.pk in list_values[2]["disposed"]
        return self.disposals.filter(disposal_date__lte=day, reversal_journal__isnull=True).exists()

    @property
    def accumulated_depreciation(self):
        """مجمع الإهلاك الحالي — الوحدات النشطة فقط + الجزء الأساسي.

        سطور إهلاك مكوّن مستبعد لا تُحتسب هنا لأن قيد استبعاده أقفل مجمعه
        في دفتر الأستاذ؛ الاحتفاظ بها في السجل للتاريخ فقط.
        الأصل المستبعد كله استثناء تاريخي: وحداته كلها مستبعدة فتكون
        units() فارغة، وبلا هذا الفرع يظهر مجمعه صفرًا وقيمته
        الدفترية مساوية لتكلفته الأصلية رغم إقفال حساباته في الدفتر؛
        فيُجمع مجمع كل الوحدات (الأساسي + كل المكونات) للتاريخ.
        """
        total = Decimal("0")
        if self.status == self.Status.DISPOSED:
            total += self.accumulated_for_unit(None)
            for component in self.components.all():
                total += self.accumulated_for_unit(component)
            return total
        for component, _cost, _salv, _life, _start in self.units():
            total += self.accumulated_for_unit(component)
        return total

    def accumulated_as_of(self, day):
        """مجمع الإهلاك حتى يوم معين — أساس القيمة الدفترية اليوم.

        القسط المؤرخ بعد اليوم (تشغيل إهلاك شهر مستقبلي) رُحّل بقيده لكنه
        لم يصبح إهلاكًا بعد، فلا يخفض القيمة الدفترية اليوم.
        """
        total = Decimal("0")
        if self.status == self.Status.DISPOSED:
            total += self.accumulated_for_unit(None, as_of=day)
            for component in self.components.all():
                total += self.accumulated_for_unit(component, as_of=day)
            return total
        for component, _cost, _salv, _life, _start in self.units():
            total += self.accumulated_for_unit(component, as_of=day)
        return total

    @property
    def net_book_value(self):
        # المستبعد أُقفل في الدفتر (1400/1410) — قيمته الدفترية صفر
        # مهما بقيت تكلفته التاريخية في السجل. الاستبعاد بتاريخ لاحق
        # لا يُسقط قيمة الأصل اليوم: الأصل ما زال مستخدمًا ومُهلكًا
        # شهريًا حتى تاريخ استبعاده.
        if self.disposed_as_of():
            return Decimal("0")
        # الإهلاك يُرحّل بقسط شهري بتاريخ نهاية الشهر: قسط الشهر الجاري
        # (المُرحّل اليوم) إهلاك واقع في هذا الشهر لا في المستقبل، فحدّ
        # «اليوم» هنا هو نهاية الشهر الجاري — وما بعده شهور لم تأتِ بعد.
        day = clock_today()
        month_end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
        return self.original_cost - self.accumulated_as_of(month_end)

    @property
    def depreciable_amount(self):
        return max(Decimal("0"), self.original_cost - self.salvage_value)

    @property
    def is_acquired(self):
        return self.acquisition_journal_id is not None

    def expected_cost_total(self):
        """التكلفة المتوقعة من المكونات النشطة + الجزء الأساسي."""
        active_sum = self.components.filter(
            status=AssetComponent.Status.ACTIVE,
        ).aggregate(total=Sum("original_cost"))["total"] or Decimal("0")
        return self.base_cost + active_sum

    @property
    def has_depreciable_base(self):
        """هل لهذا الأصل أساس إهلاك يُحسب عليه؟

        «لا» تعني أصلًا له تكلفة مرسملة (original_cost > 0) وجزؤه الأساسي
        صفر وله مكونات نشطة تحمل التكلفة — حالة سليمة. أما الأصل بتكلفة
        وبلا مكونات وبلا أساس تكلفة فإهلاكه لا يُحسب أبدًا بصمت، وهو ما
        يرفعه `base_cost_warning` للتقرير والسجل.
        """
        if self.original_cost is None or self.original_cost <= 0:
            return False
        if self.base_cost and self.base_cost > 0:
            return True
        # من الـprefetch لو موجود: `.filter().exists()` بيضرب استعلام لكل صف
        # في قوائم الأصول (اختبار عدّ الاستعلامات كشفه: ٤٦ بدل ١٨).
        return any(component.status == AssetComponent.Status.ACTIVE for component in self.components.all())

    @property
    def base_cost_warning(self):
        """رسالة تنبيه ظاهرة لمن له تكلفة ولا أساس إهلاك ولا مكونات — أو None."""
        if self.has_depreciable_base:
            return None
        if self.original_cost is None or self.original_cost <= 0:
            return None
        return "أصل بلا أساس تكلفة — الإهلاك لن يُحسب"

    def check_cost_consistent(self):
        """تحقق أن التكلفة الإجمالية تطابق المكونات — يرفع إن اختلّت.

        هذا هو إصلاح خلل التطبيق القديم: كان فحص المطابقة عند الإنشاء
        فقط فينفسخ بعد استبدال يغيّر التكلفة. هنا تُصان المطابقة من
        الخدمات عند كل تغيير، وهذا الفحص يثبتها (يُستخدم في الاختبارات).
        """
        if self.original_cost != self.expected_cost_total():
            raise ValidationError(
                f"تكلفة الأصل {self.code} ({self.original_cost}) لا تطابق "
                f"مجموع مكوناته النشطة + الجزء الأساسي ({self.expected_cost_total()})."
            )


class AssetComponent(models.Model):
    """مكوّن جوهري من الأصل له تكلفة وعمر مستقلان — يشارك حسابات الأصل الأم."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        DISPOSED = "DISPOSED", "مستبعد"
        REPLACED = "REPLACED", "مستبدَل"

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="components",
    )
    code = models.CharField("كود المكوّن", max_length=40)
    name_ar = models.CharField("اسم المكوّن", max_length=255)
    original_cost = models.DecimalField("تكلفة المكوّن", **MONEY)
    salvage_value = models.DecimalField("القيمة التخريدية", **MONEY, default=Decimal("0"))
    useful_life_months = models.PositiveIntegerField("العمر الإنتاجي (شهر)")
    depreciation_start_date = models.DateField("بداية الإهلاك", null=True, blank=True)
    # وحدات الإنتاج: إجمالي الوحدات المتوقعة لهذا المكوّن (لطريقة وحدات
    # الإنتاج) — صفر يعني استخدام إجمالي وحدات الأصل الأم.
    total_units = models.DecimalField("إجمالي الوحدات المتوقعة", max_digits=14, decimal_places=3, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    disposed_at = models.DateField("تاريخ الاستبعاد", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مكوّن أصل"
        verbose_name_plural = "مكونات الأصول"
        unique_together = [("asset", "code")]
        ordering = ["asset", "code"]
        constraints = [
            models.CheckConstraint(condition=Q(original_cost__gt=0), name="ck_asset_component_cost_positive"),
            models.CheckConstraint(condition=Q(salvage_value__gte=0), name="ck_asset_component_salvage_nonnegative"),
            models.CheckConstraint(condition=Q(useful_life_months__gt=0), name="ck_asset_component_life_positive"),
        ]

    def __str__(self):
        return f"{self.asset.code}/{self.code} — {self.name_ar}"

    def clean(self):
        super().clean()
        if self.salvage_value > self.original_cost:
            raise ValidationError({"salvage_value": "القيمة التخريدية للمكوّن لا تتجاوز تكلفته."})
        if self.depreciation_start_date and self.asset_id:
            if self.depreciation_start_date < self.asset.acquisition_date:
                raise ValidationError({"depreciation_start_date": "بداية إهلاك المكوّن لا تسبق تاريخ اقتناء الأصل."})

    @property
    def accumulated_depreciation(self):
        return self.asset.accumulated_for_unit(self)

    @property
    def net_book_value(self):
        return self.original_cost - self.accumulated_depreciation


class AssetDepreciation(models.Model):
    """قسط إهلاك وحدة (أصل أو مكوّن) عن فترة — سطر في قيد الشهر المجمّع."""

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="depreciations",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)",
        related_name="depreciations",
    )
    period_date = models.DateField("تاريخ الفترة")
    amount = models.DecimalField("مبلغ القسط", **MONEY)
    is_partial = models.BooleanField("قسط جزئي (حتى تاريخ حدث)", default=False)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="القيد",
        related_name="asset_depreciations",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قسط إهلاك"
        verbose_name_plural = "أقساط الإهلاك"
        ordering = ["period_date", "asset", "component"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_asset_depr_positive"),
            # قسط شهري كامل واحد لكل وحدة في الشهر؛ الجزئي يُسمح بتكراره
            # (استبعادان في الشهر نفسه لكلٍّ قسطه الجزئي الخاص).
            models.UniqueConstraint(
                fields=["asset", "component", "period_date", "is_partial"],
                name="uq_asset_depr_unit_period",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        unit = self.component.code if self.component else "—"
        return f"{self.asset.code}/{unit} {self.period_date}: {self.amount}"


class AssetDisposal(models.Model):
    """سجل استبعاد أصل كامل أو مكوّن — التاريخ المحاسبي للاستبعادات."""

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="disposals",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الأصل كله)",
        related_name="disposals",
    )
    disposal_date = models.DateField("تاريخ الاستبعاد")
    proceeds = models.DecimalField("متحصلات البيع", **MONEY, default=Decimal("0"))
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="asset_disposals",
    )
    accumulated_depreciation = models.DecimalField("مجمع الإهلاك عند الاستبعاد", **MONEY)
    net_book_value = models.DecimalField("القيمة الدفترية عند الاستبعاد", **MONEY)
    gain = models.DecimalField("ربح الاستبعاد", **MONEY, default=Decimal("0"))
    loss = models.DecimalField("خسارة الاستبعاد", **MONEY, default=Decimal("0"))
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="قيد الاستبعاد",
        related_name="asset_disposals",
    )
    # عكس الاستبعاد: يبقى المستند الأصلي ويُربط بقيد العكس وتاريخه
    # ومنفّذه لأغراض التدقيق — لا حذف ولا إعادة كتابة للتاريخ.
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الاستبعاد",
        related_name="asset_disposal_reversals",
    )
    reversed_at = models.DateTimeField("تاريخ عكس الاستبعاد", null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عكسه",
        related_name="asset_disposal_reversals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استبعاد أصل"
        verbose_name_plural = "استبعادات الأصول"
        ordering = ["-disposal_date", "-id"]

    @property
    def is_reversed(self):
        return self.reversal_journal_id is not None

    def __str__(self):
        unit = self.component.code if self.component else "الأصل كله"
        return f"استبعاد {self.asset.code} ({unit}) {self.disposal_date}"


class AssetReplacement(models.Model):
    """سجل استبدال مكوّن — رجل الشراء (قيد الشراء) + رجل التقاعد (قيد الاستبعاد).

    الشراء يُرحَّل دائمًا (خلاف التطبيق القديم الذي سجّل تكلفة الاستبدال
    دون قيد فانفصل السجل عن دفتر الأستاذ).
    """

    class PurchaseSource(models.TextChoices):
        CASH = "CASH", "نقدي (خزينة/بنك)"
        SUPPLIER_INVOICE = "SUPPLIER_INVOICE", "فاتورة مورّد (آجلة)"
        WARRANTY = "WARRANTY", "ضمان (بلا مقابل نقدي)"

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    # عكس الاستبدال: المستند الأصلي وقيوده يبقون للتدقيق، وقيود العكس
    # مربوطة هنا (رجل الشراء ورجل التقاعد كلٌّ بقيد عكسه).
    purchase_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الشراء",
        related_name="asset_replacement_purchase_reversals",
    )
    retirement_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس التقاعد",
        related_name="asset_replacement_retirement_reversals",
    )
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عكسه",
        related_name="asset_replacement_reversals",
    )
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="replacements",
    )
    old_component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        verbose_name="المكوّن القديم",
        related_name="replacements_as_old",
    )
    new_component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        verbose_name="المكوّن الجديد",
        related_name="replacements_as_new",
    )
    replacement_date = models.DateField("تاريخ الاستبدال")
    new_cost = models.DecimalField("تكلفة المكوّن الجديد", **MONEY)
    # تقييم صريح لاستبدال الضمان — لا صفر صامت: صفر بلا تقييم مرفوض.
    valuation_amount = models.DecimalField("قيمة التقييم (للضمان)", **MONEY, null=True, blank=True)
    is_warranty = models.BooleanField("استبدال ضمان", default=False)
    purchase_source = models.CharField("مصدر الشراء", max_length=24, choices=PurchaseSource.choices)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="asset_replacements",
    )
    supplier_invoice = models.ForeignKey(
        "purchasing.PurchaseInvoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فاتورة المورّد",
        related_name="asset_replacements",
    )
    purchase_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الشراء",
        related_name="asset_replacement_purchases",
    )
    retirement_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد تقاعد القديم",
        related_name="asset_replacement_retirements",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استبدال مكوّن"
        verbose_name_plural = "استبدالات المكونات"
        ordering = ["-replacement_date", "-id"]

    def __str__(self):
        return (
            f"استبدال {self.asset.code}: {self.old_component.code} ← "
            f"{self.new_component.code} ({self.replacement_date})"
        )


class AssetProduction(models.Model):
    """إنتاج فعلي مسجَّل لأصل بطريقة وحدات الإنتاج — أساس قسط الإهلاك.

    القسط عن فترة = (التكلفة − التخريدية) / إجمالي الوحدات المتوقعة
    × الوحدات المنتَجة في الفترة. لا قيد يُرحَّل هنا؛ الإهلاك الشهري
    يجمع إنتاج الشهر ويرحّل قسطه.
    """

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="productions",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)",
        related_name="productions",
    )
    production_date = models.DateField("تاريخ الإنتاج")
    units = models.DecimalField("الوحدات المنتَجة", max_digits=14, decimal_places=3)
    notes = models.CharField("ملاحظات", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إنتاج أصل"
        verbose_name_plural = "إنتاج الأصول"
        ordering = ["-production_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(units__gt=0), name="ck_asset_production_units_positive"),
        ]

    def __str__(self):
        return f"{self.asset.code} +{self.units} ({self.production_date})"


class AssetDepreciationRun(models.Model):
    """علامة تشغيل الإهلاك الشهري لوحدة وحدات إنتاج عن فترة.

    التشغيل بصفر إنتاج لا ينشئ قسطًا ولا قيدًا، لكن الفترة صارت
    مرحّلة ومقفلة أمام إنتاج رجعي؛ بلا هذه العلامة كان إنتاج
    يناير المسجل بعد تشغيل يناير يُترك خارج الإهلاك بصمت.
    """

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="depreciation_runs",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)",
        related_name="depreciation_runs",
    )
    period_date = models.DateField("تاريخ نهاية الفترة")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="شغّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تشغيل إهلاك شهري"
        verbose_name_plural = "تشغيلات الإهلاك الشهرية"
        ordering = ["period_date", "asset", "component"]
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "component", "period_date"],
                name="uq_asset_depr_run_unit_period",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        unit = self.component.code if self.component else "—"
        return f"{self.asset.code}/{unit} {self.period_date}"


class AssetEstimateChange(models.Model):
    """تغيير تقدير إهلاك مؤرخ لوحدة أصل — أثره مستقبلي فقط (prospective).

    بعد الاقتناء لا تُعدَّل التخريدية/العمر المتبقي/المعدل/الوحدات
    المتبقية مباشرة على الأصل أو المكوّن؛ يُسجَّل هذا الحدث بتاريخ
    سريان وسبب إلزامي ولقطة كاملة (قديم/جديد، القيمة الدفترية
    والمجمع لحظة السريان، القسط قبل/بعد). الأقساط المرحّلة قبل
    تاريخ السريان لا تُعاد كتابتها أبدًا، والإهلاك اللاحق يُحسب من
    القيمة الدفترية عند السريان على التقدير الجديد. لا قيد محاسبي
    لهذا الحدث بذاته — أثره يظهر في أقساط الإهلاك اللاحقة فقط.
    """

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="estimate_changes",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)",
        related_name="estimate_changes",
    )
    effective_date = models.DateField("تاريخ السريان")
    reason = models.TextField("سبب تغيير التقدير")
    old_salvage_value = models.DecimalField("التخريدية قبل", **MONEY)
    new_salvage_value = models.DecimalField("التخريدية بعد", **MONEY)
    old_remaining_life_months = models.DecimalField("العمر المتبقي قبل (شهر)", max_digits=8, decimal_places=2)
    new_remaining_life_months = models.DecimalField("العمر المتبقي بعد (شهر)", max_digits=8, decimal_places=2)
    old_declining_rate = models.DecimalField(
        "معدل المتناقص قبل %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    new_declining_rate = models.DecimalField(
        "معدل المتناقص بعد %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    old_remaining_units = models.DecimalField(
        "الوحدات المتبقية قبل", max_digits=14, decimal_places=3, null=True, blank=True
    )
    new_remaining_units = models.DecimalField(
        "الوحدات المتبقية بعد", max_digits=14, decimal_places=3, null=True, blank=True
    )
    book_value_at_effective = models.DecimalField("القيمة الدفترية عند السريان", **MONEY)
    accumulated_at_effective = models.DecimalField("المجمع عند السريان", **MONEY)
    previous_monthly_amount = models.DecimalField("القسط الشهري/الوحدة قبل", **MONEY)
    new_monthly_amount = models.DecimalField("القسط الشهري/الوحدة بعد", **MONEY)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
        related_name="asset_estimate_changes",
    )
    created_at = models.DateTimeField("تاريخ التسجيل", auto_now_add=True)

    class Meta:
        verbose_name = "تغيير تقدير إهلاك"
        verbose_name_plural = "تغييرات تقدير الإهلاك"
        ordering = ["effective_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(old_salvage_value__gte=0) & Q(new_salvage_value__gte=0),
                name="ck_asset_estimate_salvage_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(old_remaining_life_months__gte=0) & Q(new_remaining_life_months__gt=0),
                name="ck_asset_estimate_life_positive",
            ),
        ]

    def __str__(self):
        unit = self.component.code if self.component else "الجزء الأساسي"
        return f"تقدير {self.asset.code}/{unit} من {self.effective_date}"


class AssetAdjustment(models.Model):
    """تعديل على قيمة الأصل: انخفاض قيمة (اضمحلال) أو إعادة تقييم.

    - الانخفاض: مدين مصروف الإهلاك / دائن مجمع الإهلاك — يخفض القيمة
      الدفترية عبر المجمع، ولا يغيّر التكلفة الأصلية.
    - إعادة التقييم (زيادة): مدين حساب الأصل / دائن احتياطي إعادة
      التقييم (3210). (نقص): مدين الاحتياطي ثم المصروف / دائن الأصل.
    القيد يُرحَّل دائمًا من الخدمة؛ هذا السجل هو الأثر التاريخي.
    """

    class Kind(models.TextChoices):
        IMPAIRMENT = "IMPAIRMENT", "انخفاض قيمة (اضمحلال)"
        REVALUATION = "REVALUATION", "إعادة تقييم"

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="adjustments",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الأصل كله)",
        related_name="adjustments",
    )
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    event_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    # لإعادة التقييم: القيمة الدفترية الجديدة بعد التعديل.
    new_book_value = models.DecimalField("القيمة الدفترية الجديدة", **MONEY, null=True, blank=True)
    # توزيع زيادة إعادة التقييم: الجزء الذي ردّ انخفاضًا سابقًا محمّلًا
    # على قائمة الدخل (يُقيَّد دائنًا على حساب مصروف الإهلاك) والجزء
    # الذي ذهب إلى احتياطي إعادة التقييم (3210).
    to_expense = models.DecimalField("الجزء المردود على قائمة الدخل", **MONEY, default=Decimal("0"))
    to_surplus = models.DecimalField("الجزء المحمّل على الاحتياطي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="القيد",
        related_name="asset_adjustments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تعديل قيمة أصل"
        verbose_name_plural = "تعديلات قيم الأصول"
        ordering = ["-event_date", "-id"]

    def __str__(self):
        return f"{self.asset.code} — {self.get_kind_display()} {self.amount}"


class AssetAdjustmentReversal(models.Model):
    """مستند عكس تعديل قيمة أصل (إعادة تقييم أو اضمحلال).

    التعديل كان يُسجَّل نهائيًا: لا سبيل لعكس إعادة تقييم خاطئة أو اضمحلال
    سُجّل بالخطأ إلا بقيد يدوي خارج المستندات. هذا المستند يحفظ العكس بسبب
    مكتوب وقيد عكسي مربوط، ولا يحذف التعديل الأصلي (الأثر التاريخي يبقى).

    العكس **كامل** للتعديل: لا عكس جزئي، فمبلغ العكس = مبلغ التعديل،
    ولا يُعكس التعديل مرتين. وعكس العكس (`reverse`) يلغي المستند ويعيد
    أثر التعديل عبر `reverse_journal`.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "ملغى بعكس"

    adjustment = models.ForeignKey(
        AssetAdjustment,
        on_delete=models.PROTECT,
        verbose_name="التعديل المعكوس",
        related_name="reversals",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="adjustment_reversals",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الأصل كله)",
        related_name="adjustment_reversals",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    event_date = models.DateField("تاريخ العكس")
    amount = models.DecimalField("مبلغ العكس", **MONEY)
    reason = models.CharField("سبب العكس", max_length=255)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="قيد العكس",
        related_name="asset_adjustment_reversals",
    )
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد إلغاء العكس",
        related_name="asset_adjustment_reversal_undos",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّله",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عكس تعديل قيمة أصل"
        verbose_name_plural = "عكوس تعديلات قيم الأصول"
        ordering = ["-event_date", "-id"]

    def __str__(self):
        return f"{self.asset.code} — عكس {self.adjustment.get_kind_display()} {self.amount}"


class AssetImpairmentReversal(models.Model):
    """عكس اضمحلال (انخفاض قيمة) سابق لوحدة أصل — مستند بمرحلتين.

    يُنشأ مسودة بلقطة محسوبة من الخدمة: القيمة القابلة للاسترداد التي
    أدخلها المحاسب، والقيمة الدفترية قبل العكس، والقيمة الدفترية
    الافتراضية لو لم يحدث الاضمحلال أصلًا (التكلفة − الإهلاك الذي كان
    سيُرحَّل حتى التاريخ)، ومبلغ العكس = الأقل من القابلة للاسترداد
    والافتراضية ناقص القيمة قبل العكس، وبحد أقصى صافي الاضمحلال
    القائم — فلا تتجاوز القيمة الدفترية بعد العكس قيمتها الافتراضية
    بلا اضمحلال أبدًا (سقف IAS 36).

    الترحيل (`post`) يعيد الحساب لحظتها ويرحّل القيد: مدين مجمع
    الإهلاك / دائن إيرادات أخرى (4200) — دخل عكس الاضمحلال. والعكس
    (`reverse`) يلغي المستند المرحّل بقيد عكسي عبر `reverse_journal`
    فيبقى الأثران في التاريخ ولا يُحذف شيء.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="impairment_reversals",
    )
    component = models.ForeignKey(
        AssetComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)",
        related_name="impairment_reversals",
    )
    # أحدث اضمحلال مرحّل للوحدة لحظة الإنشاء — رابط أثري؛ العكس يعالج
    # صافي الاضمحلال القائم للوحدة لا قيدًا واحدًا بعينه.
    impairment = models.ForeignKey(
        AssetAdjustment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="أحدث اضمحلال للوحدة",
        related_name="impairment_reversals",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    event_date = models.DateField("تاريخ العكس")
    recoverable_value = models.DecimalField("القيمة القابلة للاسترداد", **MONEY)
    hypothetical_book_value = models.DecimalField("القيمة الدفترية الافتراضية بلا اضمحلال", **MONEY)
    carrying_amount_before = models.DecimalField("القيمة الدفترية قبل العكس", **MONEY)
    reversal_amount = models.DecimalField("مبلغ عكس الاضمحلال", **MONEY)
    notes = models.TextField("ملاحظات", blank=True)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد العكس (الدخل)",
        related_name="asset_impairment_reversals",
    )
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد إلغاء العكس",
        related_name="asset_impairment_reversal_undos",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    posted_at = models.DateTimeField("تاريخ الترحيل", null=True, blank=True)
    reversed_at = models.DateTimeField("تاريخ الإلغاء", null=True, blank=True)

    class Meta:
        verbose_name = "عكس اضمحلال أصل"
        verbose_name_plural = "عكسات اضمحلال الأصول"
        ordering = ["-event_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(recoverable_value__gte=0), name="ck_asset_imp_rev_recoverable_nonneg"),
            models.CheckConstraint(
                condition=Q(hypothetical_book_value__gte=0), name="ck_asset_imp_rev_hypothetical_nonneg"
            ),
            models.CheckConstraint(condition=Q(carrying_amount_before__gte=0), name="ck_asset_imp_rev_carrying_nonneg"),
            models.CheckConstraint(condition=Q(reversal_amount__gt=0), name="ck_asset_imp_rev_amount_positive"),
            # السقف نفسه قيدًا في القاعدة: بعد العكس لا تتجاوز القيمة
            # الدفترية القيمة الافتراضية بلا اضمحلال.
            models.CheckConstraint(
                condition=Q(
                    carrying_amount_before__lte=models.F("hypothetical_book_value") - models.F("reversal_amount")
                ),
                name="ck_asset_imp_rev_after_le_hypothetical",
            ),
        ]

    def __str__(self):
        return f"عكس اضمحلال {self.asset.code} {self.reversal_amount} ({self.get_status_display()})"

    @property
    def carrying_amount_after(self):
        return self.carrying_amount_before + self.reversal_amount

    @property
    def is_capped(self):
        """هل قصّ السقفُ الافتراضيُّ مبلغَ العكس دون القابلة للاسترداد؟"""
        return self.recoverable_value > self.hypothetical_book_value


class AssetCount(models.Model):
    """جرد فعلي للأصول — مقارنة السجل بالموجود فعليًا في تاريخ ما."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        COMPLETED = "COMPLETED", "مكتمل"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="asset_counts",
    )
    count_date = models.DateField("تاريخ الجرد")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جرد أصول"
        verbose_name_plural = "جرد الأصول"
        ordering = ["-count_date", "-id"]

    def __str__(self):
        return f"جرد {self.count_date} ({self.get_status_display()})"


class AssetCountLine(models.Model):
    """سطر جرد: أصل + هل وُجد فعليًا؟ الجرد تقرير فقط — لا يغيّر السجل
    ولا يرحّل قيودًا؛ الأصل المفقود يُبلَّغ عنه ليقرر المحاسب استبعاده."""

    count = models.ForeignKey(
        AssetCount,
        on_delete=models.CASCADE,
        verbose_name="الجرد",
        related_name="lines",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="count_lines",
    )
    found = models.BooleanField("موجود فعليًا", default=True)
    notes = models.CharField("ملاحظات", max_length=300, blank=True)

    class Meta:
        verbose_name = "سطر جرد أصول"
        verbose_name_plural = "سطور جرد الأصول"
        unique_together = [("count", "asset")]

    def __str__(self):
        return f"{self.asset.code} — {'موجود' if self.found else 'مفقود'}"


class AssetMovement(models.Model):
    """نقل أصل بين فرع/موظف/أمين/موقع — مستند بمرحلتين.

    يُنشأ مفتوحًا (OPEN) بلقطة من مكان الأصل الحالي، ثم يُكمَل
    (COMPLETED) فيطبَّق على الأصل (فرعه وأمينه وموقعه)، أو يُلغى.
    النقل حركة سجل فقط — لا يرحّل قيودًا (الأصل لا يغيّر قيمته ولا
    حساباته بالنقل)، لكنه يترك أثرًا كاملًا: كل نقل سطر في تاريخ الأصل.
    قيد واحد مفتوح فقط لكل أصل (قيد جزئي) فلا يتعارض نقلان على أصل واحد.
    """

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوح"
        COMPLETED = "COMPLETED", "مكتمل"
        CANCELLED = "CANCELLED", "ملغى"
        # عكس نقل مكتمل: مستند قائم يعيد الأصل إلى حالته قبل النقل، ويبقى
        # في السجل بدل أن يُحذف أو يُلغى كأنه لم يكن.
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="asset_movements",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="movements",
    )
    document_number = models.CharField("رقم المستند", max_length=32)
    movement_date = models.DateField("تاريخ النقل")
    from_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع المصدر",
        related_name="asset_movements_from",
    )
    to_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع الوجهة",
        related_name="asset_movements_to",
    )
    from_employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الموظف المصدر",
        related_name="asset_movements_from",
    )
    to_employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الموظف الوجهة",
        related_name="asset_movements_to",
    )
    from_custodian = models.CharField("الأمين المصدر", max_length=255, blank=True)
    to_custodian = models.CharField("الأمين الوجهة", max_length=255, blank=True)
    from_location = models.CharField("الموقع المصدر", max_length=255, blank=True)
    to_location = models.CharField("الموقع الوجهة", max_length=255, blank=True)
    reason = models.CharField("سبب النقل", max_length=300, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    completed_at = models.DateTimeField("تاريخ الإكمال", null=True, blank=True)
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)

    class Meta:
        verbose_name = "نقل أصل"
        verbose_name_plural = "نقل الأصول"
        unique_together = [("company", "document_number")]
        ordering = ["-movement_date", "-id"]
        constraints = [
            # نقل مفتوح واحد فقط لكل أصل في أي لحظة.
            models.UniqueConstraint(fields=["asset"], condition=Q(status="OPEN"), name="uq_asset_one_open_movement"),
        ]

    def __str__(self):
        return f"{self.document_number} — {self.asset.code} ({self.get_status_display()})"

    def clean(self):
        super().clean()
        for field in ("from_branch", "to_branch"):
            branch = getattr(self, field, None)
            if branch and branch.company_id != self.company_id:
                raise ValidationError({field: "الفرع لا يتبع الشركة."})
        for field in ("from_employee", "to_employee"):
            employee = getattr(self, field, None)
            if employee and employee.company_id != self.company_id:
                raise ValidationError({field: "الموظف لا يتبع الشركة."})
        if self.asset_id and self.asset.company_id != self.company_id:
            raise ValidationError({"asset": "الأصل لا يتبع الشركة."})


class AssetPhysicalInventory(models.Model):
    """جرد فعلي للأصول يقارن ويُسجّل الفروقات (خلاف AssetCount التقريري).

    السطر يحفظ المتوقع (فرع/موقع/أمين من السجل لحظة الإنشاء) مقابل
    المعدود فعليًا، والنتيجة: موجود / مفقود / منقول. عند الإتمام تُحل
    الفروقات سطرًا سطرًا: تأكيد النقل (ينشئ AssetMovement مكتملًا
    ويطبّقه)، أو تصحيح العدّ، أو تثبيت الفقدان بملاحظة — والفقدان
    المثبَّت لا يستبعد الأصل تلقائيًا (الاستبعاد قرار محاسبي بقيد).
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        COMPLETED = "COMPLETED", "مكتمل"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="asset_physical_inventories",
    )
    document_number = models.CharField("رقم الجرد", max_length=32)
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="الفرع (فارغ = كل الفروع)",
        related_name="asset_physical_inventories",
    )
    count_date = models.DateField("تاريخ الجرد")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جرد أصول فعلي"
        verbose_name_plural = "جرد الأصول الفعلي"
        unique_together = [("company", "document_number")]
        ordering = ["-count_date", "-id"]

    def __str__(self):
        return f"{self.document_number} — جرد {self.count_date} ({self.get_status_display()})"

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع لا يتبع الشركة."})


class AssetPhysicalInventoryLine(models.Model):
    """سطر جرد فعلي: متوقع مقابل معدود + نتيجة + تسوية."""

    class Result(models.TextChoices):
        FOUND = "FOUND", "موجود"
        MISSING = "MISSING", "مفقود"
        MOVED = "MOVED", "منقول"

    class Resolution(models.TextChoices):
        NONE = "NONE", "بلا تسوية"
        CONFIRM_MOVE = "CONFIRM_MOVE", "تأكيد النقل"
        CORRECT_COUNT = "CORRECT_COUNT", "تصحيح العدّ"
        MARK_MISSING = "MARK_MISSING", "تثبيت الفقدان"

    inventory = models.ForeignKey(
        AssetPhysicalInventory,
        on_delete=models.CASCADE,
        verbose_name="الجرد",
        related_name="lines",
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="physical_count_lines",
    )
    # المتوقع — لقطة من السجل لحظة إنشاء الجرد.
    expected_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع المتوقع",
        related_name="asset_physical_lines_expected",
    )
    expected_location = models.CharField("الموقع المتوقع", max_length=255, blank=True)
    expected_custodian = models.CharField("الأمين المتوقع", max_length=255, blank=True)
    # المعدود فعليًا — يبدأ مساويًا للمتوقع ويعدَّل عند وجود فرق.
    counted_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع المعدود",
        related_name="asset_physical_lines_counted",
    )
    counted_location = models.CharField("الموقع المعدود", max_length=255, blank=True)
    counted_custodian = models.CharField("الأمين المعدود", max_length=255, blank=True)
    found = models.BooleanField("موجود فعليًا", default=True)
    result = models.CharField("النتيجة", max_length=12, choices=Result.choices, default=Result.FOUND)
    resolved = models.BooleanField("سُوّي", default=False)
    resolution = models.CharField("التسوية", max_length=16, choices=Resolution.choices, default=Resolution.NONE)
    resolution_note = models.CharField("ملاحظة التسوية", max_length=300, blank=True)
    # النقل المنشأ عند تأكيد نقلٍ من الجرد.
    movement = models.ForeignKey(
        AssetMovement,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="نقل التسوية",
        related_name="physical_count_lines",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سوّاه",
    )
    resolved_at = models.DateTimeField("تاريخ التسوية", null=True, blank=True)
    notes = models.CharField("ملاحظات", max_length=300, blank=True)

    class Meta:
        verbose_name = "سطر جرد أصول فعلي"
        verbose_name_plural = "سطور جرد الأصول الفعلي"
        unique_together = [("inventory", "asset")]

    def __str__(self):
        return f"{self.asset.code} — {self.get_result_display()}"

    def clean(self):
        super().clean()
        for field in ("expected_branch", "counted_branch"):
            branch = getattr(self, field, None)
            if branch and branch.company_id != self.inventory.company_id:
                raise ValidationError({field: "الفرع لا يتبع الشركة."})
        if self.asset_id and self.asset.company_id != self.inventory.company_id:
            raise ValidationError({"asset": "الأصل لا يتبع الشركة."})


class AssetInsuranceClaim(models.Model):
    """حادث/تلف أصل ومطالبة تأمينه — دورة حياة بلا إيراد قبل الاستحقاق.

    السياسة المحاسبية:
    - تسجيل الحادث والمطالبة (SUBMITTED) بلا أي قيد: التعويض المحتمل
      ليس إيرادًا ولا ذمة قبل اعتماد شركة التأمين للمبلغ.
    - الاعتماد (APPROVED) هو لحظة الاستحقاق: مدين ذمم تعويضات تأمين
      الأصول (1420) / دائن تعويضات تأمين الأصول (4220) بالمبلغ المعتمد
      (جزئي أو كامل، لا يتجاوز المطالب به)، مرة واحدة فقط.
    - التحصيل (PARTIALLY_COLLECTED ثم COLLECTED): مدين الخزينة/البنك /
      دائن 1420، بلا إيراد ثانٍ وبلا مساس بقيمة الأصل.
    - خسارة التلف منفصلة: `damage_loss_amount` مبلغها المسجل، وترحيلها
      اختياري صريح عبر مسار انخفاض القيمة القائم (`damage_adjustment`)
      فيخفض القيمة الدفترية عبر المجمع — لا تُخصم من التعويض ولا تُدمج فيه.
    """

    class IncidentType(models.TextChoices):
        ACCIDENT = "ACCIDENT", "حادث"
        DAMAGE = "DAMAGE", "تلف"
        FIRE = "FIRE", "حريق"
        THEFT = "THEFT", "سرقة"
        OTHER = "OTHER", "أخرى"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "مطالبة مقدمة"
        APPROVED = "APPROVED", "معتمدة (مستحقة)"
        PARTIALLY_COLLECTED = "PARTIALLY_COLLECTED", "محصلة جزئيًا"
        COLLECTED = "COLLECTED", "محصلة بالكامل"
        REJECTED = "REJECTED", "مرفوضة"
        # مسار المنازعة: مرفوضة ← منازع فيها ← تسوية جزئية/كاملة.
        # التسوية بديل الاعتماد لا إضافة عليه (قيد استحقاق واحد فقط).
        DISPUTED = "DISPUTED", "منازع فيها"
        SETTLED_PARTIAL = "SETTLED_PARTIAL", "تسوية جزئية"
        SETTLED_FULL = "SETTLED_FULL", "تسوية كاملة"

    asset = models.ForeignKey(
        Asset,
        on_delete=models.PROTECT,
        verbose_name="الأصل",
        related_name="insurance_claims",
    )
    incident_date = models.DateField("تاريخ الحادث/التلف")
    incident_type = models.CharField(
        "نوع الحادث", max_length=16, choices=IncidentType.choices, default=IncidentType.DAMAGE
    )
    description = models.TextField("وصف الحادث", blank=True)
    # لقطة القيمة الدفترية لحظة التسجيل — مرجع المطالبة، لا تتغير لاحقًا.
    net_book_value_at_incident = models.DecimalField("القيمة الدفترية عند الحادث", **MONEY)
    damage_loss_amount = models.DecimalField("خسارة التلف المسجلة", **MONEY, default=Decimal("0"))
    damage_adjustment = models.ForeignKey(
        AssetAdjustment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد خسارة التلف (انخفاض قيمة)",
        related_name="insurance_claims",
    )
    claimed_amount = models.DecimalField("المبلغ المطالب به", **MONEY)
    approved_amount = models.DecimalField("المبلغ المعتمد", **MONEY, null=True, blank=True)
    approval_date = models.DateField("تاريخ الاعتماد", null=True, blank=True)
    entitlement_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد استحقاق التعويض",
        related_name="asset_insurance_entitlements",
    )
    approval_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الاعتماد",
        related_name="asset_insurance_approval_reversals",
    )
    collected_amount = models.DecimalField("المحصل", **MONEY, default=Decimal("0"))
    # قاعدة الحالة: **لا تُشتق من مجموع المال** — مبلغ صفر لا يعني «معتمدة».
    # الحالة تتغيّر بإجراء صريح (اعتماد، رفض، منازعة، تسوية، تحصيل)، والعكس
    # يعيد الحالة السابقة. لهذا تُلتقط الحالة قبل أول تحصيل هنا وتُستعاد عند
    # عكس التحصيل، بدل استنتاجها من المقارنة بالمعتمد أو بالصفر.
    status_before_collection = models.CharField(
        "الحالة قبل التحصيل", max_length=24, choices=Status.choices, blank=True, default=""
    )
    status = models.CharField("الحالة", max_length=24, choices=Status.choices, default=Status.SUBMITTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجّلها",
        related_name="asset_insurance_claims",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("تاريخ التحديث", auto_now=True)

    class Meta:
        verbose_name = "مطالبة تأمين أصل"
        verbose_name_plural = "مطالبات تأمين الأصول"
        ordering = ["-incident_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(claimed_amount__gt=0), name="ck_claim_claimed_positive"),
            models.CheckConstraint(condition=Q(damage_loss_amount__gte=0), name="ck_claim_damage_nonnegative"),
            models.CheckConstraint(condition=Q(collected_amount__gte=0), name="ck_claim_collected_nonnegative"),
            models.CheckConstraint(
                condition=Q(approved_amount__isnull=True) | Q(approved_amount__gt=0),
                name="ck_claim_approved_positive",
            ),
        ]

    @property
    def outstanding_amount(self):
        # بعد عكس الاعتماد تعود المطالبة مقدمة ولا مستحق لها،
        # ولو بقي المبلغ المعتمد مسجلًا للتدقيق/إعادة الاعتماد.
        if self.approved_amount is None or self.status == self.Status.SUBMITTED:
            return Decimal("0")
        return self.approved_amount - self.collected_amount

    def __str__(self):
        return f"مطالبة تأمين {self.asset.code} ({self.incident_date}) — {self.get_status_display()}"


class AssetInsuranceCollection(models.Model):
    """تحصيل (جزئي أو كامل) لتعويض معتمد — قيد وحركة خزينة لكل تحصيل."""

    claim = models.ForeignKey(
        AssetInsuranceClaim,
        on_delete=models.PROTECT,
        verbose_name="المطالبة",
        related_name="collections",
    )
    collection_date = models.DateField("تاريخ التحصيل")
    amount = models.DecimalField("المبلغ المحصل", **MONEY)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="asset_insurance_collections",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="قيد التحصيل",
        related_name="asset_insurance_collections",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        verbose_name="حركة الخزينة",
        related_name="asset_insurance_collections",
    )
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس التحصيل",
        related_name="asset_insurance_collection_reversals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حصّلها",
        related_name="asset_insurance_collections",
    )

    @property
    def is_reversed(self):
        return self.reversal_journal_id is not None

    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تحصيل تعويض تأمين أصل"
        verbose_name_plural = "تحصيلات تعويضات تأمين الأصول"
        ordering = ["collection_date", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_claim_collection_positive"),
        ]

    def __str__(self):
        return f"تحصيل {self.amount} من مطالبة {self.claim_id} ({self.collection_date})"
