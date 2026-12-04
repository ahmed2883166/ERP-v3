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
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum

MONEY = {"max_digits": 15, "decimal_places": 2}


class AssetCategory(models.Model):
    """فئة أصل (أراضٍ، مبانٍ، سيارات...) مع حسابات افتراضية اختيارية."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="asset_categories",
    )
    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("اسم الفئة", max_length=180)
    # حسابات افتراضية للفئة — إن لم تُضبط استُخدمت حسابات النظام (1400/1410/...).
    asset_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب الأصل", related_name="asset_categories_cost",
    )
    accumulated_depreciation_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب مجمع الإهلاك", related_name="asset_categories_accum",
    )
    depreciation_expense_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب مصروف الإهلاك", related_name="asset_categories_expense",
    )
    disposal_gain_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب أرباح الاستبعاد", related_name="asset_categories_gain",
    )
    disposal_loss_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب خسائر الاستبعاد", related_name="asset_categories_loss",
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

    def clean(self):
        super().clean()
        for field in ("asset_account", "accumulated_depreciation_account",
                      "depreciation_expense_account", "disposal_gain_account",
                      "disposal_loss_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})


class Asset(models.Model):
    """أصل ثابت في السجل — تكلفته ومجمع إهلاكه وقيمته الدفترية."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        DISPOSED = "DISPOSED", "مستبعد"

    class Method(models.TextChoices):
        # القسط الثابت فقط في المرحلة 5؛ المتناقص ووحدات الإنتاج في الخارطة.
        STRAIGHT_LINE = "STRAIGHT_LINE", "القسط الثابت"

    class AcquisitionSource(models.TextChoices):
        NONE = "NONE", "لم يُقتنَ بعد"
        CASH = "CASH", "نقدي (خزينة/بنك)"
        SUPPLIER_INVOICE = "SUPPLIER_INVOICE", "فاتورة مورّد (آجلة)"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="assets",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="assets",
    )
    category = models.ForeignKey(
        AssetCategory, on_delete=models.PROTECT, verbose_name="الفئة",
        related_name="assets",
    )
    code = models.CharField("كود الأصل", max_length=32)
    name_ar = models.CharField("اسم الأصل", max_length=255)
    description = models.TextField("الوصف", blank=True)
    location = models.CharField("الموقع", max_length=255, blank=True)
    custodian = models.CharField("العهدة / المسؤول", max_length=255, blank=True)
    serial_number = models.CharField("الرقم التسلسلي", max_length=128, blank=True)
    acquisition_date = models.DateField("تاريخ الاقتناء")
    depreciation_start_date = models.DateField("بداية الإهلاك")
    # التكلفة الإجمالية المرسملة = base_cost + مجموع تكاليف المكونات النشطة.
    # تُحدَّث من الخدمات عند كل تغيير للمكونات (انظر sync_asset_cost).
    base_cost = models.DecimalField(
        "التكلفة غير الموزعة على مكونات", **MONEY, default=Decimal("0"))
    original_cost = models.DecimalField("التكلفة الأصلية", **MONEY)
    salvage_value = models.DecimalField(
        "القيمة التخريدية", **MONEY, default=Decimal("0"))
    useful_life_months = models.PositiveIntegerField("العمر الإنتاجي (شهر)")
    depreciation_method = models.CharField(
        "طريقة الإهلاك", max_length=24, choices=Method.choices,
        default=Method.STRAIGHT_LINE)
    asset_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT,
        verbose_name="حساب الأصل", related_name="assets_cost",
    )
    accumulated_depreciation_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT,
        verbose_name="حساب مجمع الإهلاك", related_name="assets_accum",
    )
    depreciation_expense_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT,
        verbose_name="حساب مصروف الإهلاك", related_name="assets_expense",
    )
    disposal_gain_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT,
        verbose_name="حساب أرباح الاستبعاد", related_name="assets_gain",
    )
    disposal_loss_account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT,
        verbose_name="حساب خسائر الاستبعاد", related_name="assets_loss",
    )
    acquisition_source = models.CharField(
        "مصدر الاقتناء", max_length=24, choices=AcquisitionSource.choices,
        default=AcquisitionSource.NONE)
    acquisition_journal = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="قيد الاقتناء", related_name="acquired_assets",
    )
    acquisition_treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT,
        null=True, blank=True, verbose_name="حركة خزينة الاقتناء",
        related_name="asset_acquisitions",
    )
    status = models.CharField(
        "الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    disposed_at = models.DateField("تاريخ الاستبعاد", null=True, blank=True)
    disposal_proceeds = models.DecimalField(
        "متحصلات الاستبعاد", **MONEY, null=True, blank=True)
    disposal_journal = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="قيد الاستبعاد", related_name="disposed_assets",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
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
            models.CheckConstraint(
                condition=Q(original_cost__gte=0),
                name="ck_asset_cost_nonnegative"),
            models.CheckConstraint(
                condition=Q(salvage_value__gte=0), name="ck_asset_salvage_nonnegative"),
            models.CheckConstraint(
                condition=Q(useful_life_months__gt=0), name="ck_asset_life_positive"),
            models.CheckConstraint(
                condition=Q(base_cost__gte=0), name="ck_asset_base_cost_nonnegative"),
        ]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع لا يتبع الشركة."})
        if self.category_id and self.category.company_id != self.company_id:
            raise ValidationError({"category": "الفئة لا تتبع الشركة."})
        if self.salvage_value > self.original_cost:
            raise ValidationError(
                {"salvage_value": "القيمة التخريدية لا يمكن أن تتجاوز التكلفة."})
        if self.depreciation_start_date < self.acquisition_date:
            raise ValidationError(
                {"depreciation_start_date": "بداية الإهلاك لا تسبق تاريخ الاقتناء."})
        for field in ("asset_account", "accumulated_depreciation_account",
                      "depreciation_expense_account", "disposal_gain_account",
                      "disposal_loss_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})

    # -- وحدات الإهلاك: الجزء غير الموزع + كل مكوّن نشط -------------------
    def units(self):
        """قائمة وحدات الإهلاك: (component أو None، التكلفة، التخريدية، العمر، البداية)."""
        result = []
        if self.base_cost > 0:
            result.append((None, self.base_cost, self.salvage_value,
                           self.useful_life_months, self.depreciation_start_date))
        for comp in self.components.filter(
                status=AssetComponent.Status.ACTIVE).order_by("code"):
            result.append((comp, comp.original_cost, comp.salvage_value,
                           comp.useful_life_months,
                           comp.depreciation_start_date or self.depreciation_start_date))
        return result

    def accumulated_for_unit(self, component):
        """مجمع إهلاك وحدة (مكوّن أو الجزء الأساسي) من سطور الإهلاك المرحّلة."""
        rows = self.depreciations.filter(component=component)
        return rows.aggregate(total=Sum("amount"))["total"] or Decimal("0")

    @property
    def accumulated_depreciation(self):
        """مجمع الإهلاك الحالي — الوحدات النشطة فقط + الجزء الأساسي.

        سطور إهلاك مكوّن مستبعد لا تُحتسب هنا لأن قيد استبعاده أقفل مجمعه
        في دفتر الأستاذ؛ الاحتفاظ بها في السجل للتاريخ فقط.
        """
        total = Decimal("0")
        for component, _cost, _salv, _life, _start in self.units():
            total += self.accumulated_for_unit(component)
        return total

    @property
    def net_book_value(self):
        return self.original_cost - self.accumulated_depreciation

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

    def check_cost_consistent(self):
        """تحقق أن التكلفة الإجمالية تطابق المكونات — يرفع إن اختلّت.

        هذا هو إصلاح خلل التطبيق القديم: كان فحص المطابقة عند الإنشاء
        فقط فينفسخ بعد استبدال يغيّر التكلفة. هنا تُصان المطابقة من
        الخدمات عند كل تغيير، وهذا الفحص يثبتها (يُستخدم في الاختبارات).
        """
        if self.original_cost != self.expected_cost_total():
            raise ValidationError(
                f"تكلفة الأصل {self.code} ({self.original_cost}) لا تطابق "
                f"مجموع مكوناته النشطة + الجزء الأساسي ({self.expected_cost_total()}).")


class AssetComponent(models.Model):
    """مكوّن جوهري من الأصل له تكلفة وعمر مستقلان — يشارك حسابات الأصل الأم."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        DISPOSED = "DISPOSED", "مستبعد"
        REPLACED = "REPLACED", "مستبدَل"

    asset = models.ForeignKey(
        Asset, on_delete=models.PROTECT, verbose_name="الأصل",
        related_name="components",
    )
    code = models.CharField("كود المكوّن", max_length=40)
    name_ar = models.CharField("اسم المكوّن", max_length=255)
    original_cost = models.DecimalField("تكلفة المكوّن", **MONEY)
    salvage_value = models.DecimalField(
        "القيمة التخريدية", **MONEY, default=Decimal("0"))
    useful_life_months = models.PositiveIntegerField("العمر الإنتاجي (شهر)")
    depreciation_start_date = models.DateField(
        "بداية الإهلاك", null=True, blank=True)
    status = models.CharField(
        "الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    disposed_at = models.DateField("تاريخ الاستبعاد", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مكوّن أصل"
        verbose_name_plural = "مكونات الأصول"
        unique_together = [("asset", "code")]
        ordering = ["asset", "code"]
        constraints = [
            models.CheckConstraint(
                condition=Q(original_cost__gt=0),
                name="ck_asset_component_cost_positive"),
            models.CheckConstraint(
                condition=Q(salvage_value__gte=0),
                name="ck_asset_component_salvage_nonnegative"),
            models.CheckConstraint(
                condition=Q(useful_life_months__gt=0),
                name="ck_asset_component_life_positive"),
        ]

    def __str__(self):
        return f"{self.asset.code}/{self.code} — {self.name_ar}"

    def clean(self):
        super().clean()
        if self.salvage_value > self.original_cost:
            raise ValidationError(
                {"salvage_value": "القيمة التخريدية للمكوّن لا تتجاوز تكلفته."})
        if self.depreciation_start_date and self.asset_id:
            if self.depreciation_start_date < self.asset.acquisition_date:
                raise ValidationError(
                    {"depreciation_start_date":
                     "بداية إهلاك المكوّن لا تسبق تاريخ اقتناء الأصل."})

    @property
    def accumulated_depreciation(self):
        return self.asset.accumulated_for_unit(self)

    @property
    def net_book_value(self):
        return self.original_cost - self.accumulated_depreciation


class AssetDepreciation(models.Model):
    """قسط إهلاك وحدة (أصل أو مكوّن) عن فترة — سطر في قيد الشهر المجمّع."""

    asset = models.ForeignKey(
        Asset, on_delete=models.PROTECT, verbose_name="الأصل",
        related_name="depreciations",
    )
    component = models.ForeignKey(
        AssetComponent, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="المكوّن (فارغ = الجزء الأساسي)", related_name="depreciations",
    )
    period_date = models.DateField("تاريخ الفترة")
    amount = models.DecimalField("مبلغ القسط", **MONEY)
    is_partial = models.BooleanField("قسط جزئي (حتى تاريخ حدث)", default=False)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT,
        verbose_name="القيد", related_name="asset_depreciations",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قسط إهلاك"
        verbose_name_plural = "أقساط الإهلاك"
        ordering = ["period_date", "asset", "component"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="ck_asset_depr_positive"),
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
        Asset, on_delete=models.PROTECT, verbose_name="الأصل",
        related_name="disposals",
    )
    component = models.ForeignKey(
        AssetComponent, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="المكوّن (فارغ = الأصل كله)", related_name="disposals",
    )
    disposal_date = models.DateField("تاريخ الاستبعاد")
    proceeds = models.DecimalField("متحصلات البيع", **MONEY, default=Decimal("0"))
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب الخزينة", related_name="asset_disposals",
    )
    accumulated_depreciation = models.DecimalField(
        "مجمع الإهلاك عند الاستبعاد", **MONEY)
    net_book_value = models.DecimalField("القيمة الدفترية عند الاستبعاد", **MONEY)
    gain = models.DecimalField("ربح الاستبعاد", **MONEY, default=Decimal("0"))
    loss = models.DecimalField("خسارة الاستبعاد", **MONEY, default=Decimal("0"))
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT,
        verbose_name="قيد الاستبعاد", related_name="asset_disposals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استبعاد أصل"
        verbose_name_plural = "استبعادات الأصول"
        ordering = ["-disposal_date", "-id"]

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

    asset = models.ForeignKey(
        Asset, on_delete=models.PROTECT, verbose_name="الأصل",
        related_name="replacements",
    )
    old_component = models.ForeignKey(
        AssetComponent, on_delete=models.PROTECT, verbose_name="المكوّن القديم",
        related_name="replacements_as_old",
    )
    new_component = models.ForeignKey(
        AssetComponent, on_delete=models.PROTECT, verbose_name="المكوّن الجديد",
        related_name="replacements_as_new",
    )
    replacement_date = models.DateField("تاريخ الاستبدال")
    new_cost = models.DecimalField("تكلفة المكوّن الجديد", **MONEY)
    # تقييم صريح لاستبدال الضمان — لا صفر صامت: صفر بلا تقييم مرفوض.
    valuation_amount = models.DecimalField(
        "قيمة التقييم (للضمان)", **MONEY, null=True, blank=True)
    is_warranty = models.BooleanField("استبدال ضمان", default=False)
    purchase_source = models.CharField(
        "مصدر الشراء", max_length=24, choices=PurchaseSource.choices)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حساب الخزينة", related_name="asset_replacements",
    )
    supplier_invoice = models.ForeignKey(
        "purchasing.PurchaseInvoice", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="فاتورة المورّد", related_name="asset_replacements",
    )
    purchase_journal = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="قيد الشراء", related_name="asset_replacement_purchases",
    )
    retirement_journal = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="قيد تقاعد القديم", related_name="asset_replacement_retirements",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استبدال مكوّن"
        verbose_name_plural = "استبدالات المكونات"
        ordering = ["-replacement_date", "-id"]

    def __str__(self):
        return (f"استبدال {self.asset.code}: {self.old_component.code} ← "
                f"{self.new_component.code} ({self.replacement_date})")
