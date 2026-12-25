"""نماذج موازنات الشركة: مبلغ مخطط لكل حساب ولكل شهر من السنة المالية."""

from decimal import Decimal

from django.db import models

# أقصى مبلغ في سطر موازنة: max_digits=15 وdecimal_places=2 → 13 خانة صحيحة.
MAX_BUDGET_AMOUNT = Decimal("9999999999999.99")

# كلمات حساب عكسي (م-13): خصومات/مجمعات/مخصصات/مردودات طبيعتها عكس
# نوعها، فموازنتها المخططة سالبة في الاتجاه الطبيعي (−20,000 خصومات).
CONTRA_ACCOUNT_WORDS = ("خصم", "خصومات", "حسم", "مجمع", "مخصص", "مردود", "مرتجع", "عكسي", "مسموحات")


def negative_budget_allowed(account, allow_negative=False) -> bool:
    """موازنة سالبة لحساب عكسي فقط (م-13) — بالاسم أو بإعلان صريح."""
    if allow_negative:
        return True
    name = getattr(account, "name_ar", "") or ""
    return any(word in name for word in CONTRA_ACCOUNT_WORDS)


class BudgetLine(models.Model):
    """سطر موازنة: مبلغ مخطط لحساب في شهر من السنة المالية."""

    class ControlBasis(models.TextChoices):
        MONTHLY = "monthly", "شهري"
        CUMULATIVE = "cumulative", "تراكمي من أول السنة"
        ANNUAL = "annual", "سنوي"

    class GuardMode(models.TextChoices):
        AUTO = "auto", "تلقائي (مصروف وأصول)"
        ON = "on", "مفعَّل"
        OFF = "off", "موقوف"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_lines",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_lines",
    )
    # الحذف محمي: CASCADE كان يمحو تاريخ موازنة الحساب مع الحساب، فتتغيّر
    # تقارير سنوات سابقة بلا أثر (BG-11). حساب له سطر موازنة يُعطَّل لا يُحذف.
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="budget_lines",
    )
    month = models.PositiveIntegerField("الشهر (1-12)")
    amount = models.DecimalField("المبلغ المخطط", max_digits=15, decimal_places=2, default=Decimal("0"))
    # نطاق السطر (بند ١٥٣): فراغ = مستوى الشركة (كل الفروع / كل المراكز)،
    # وهو معنى كل سطر قائم قبل الهجرة فلا يتغيّر أي رقم. سطر بفرع يحكم
    # فرعه فقط، وسطر بمركز تكلفة يحكم مركزه فقط — والأخص أولًا.
    # الحذف محمي: سطر موازنة تاريخ سنة مالية لا يُمسح بحذف فرع أو مركز.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="budget_lines",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="budget_lines",
    )
    # أساس الرقابة (م-7): شهري (الافتراضي، سلوك قائم) أو تراكمي من أول
    # السنة حتى الشهر أو سنوي بسقف السنة كلها. يناير صفر وفبراير 15,000
    # على 10,000 شهريًا تحذير شهريًا ولا تحذير تراكميًا (15,000 < 20,000).
    control_basis = models.CharField(
        "أساس الرقابة", max_length=16, choices=ControlBasis.choices, default=ControlBasis.MONTHLY
    )
    # حارس الترحيل (م-9): تلقائي = مصروف وأصول كما كان، ومفعَّل يمدّ
    # الحارس للإيراد والالتزام وحقوق الملكية اختيارًا، وموقوف يوقف سطرًا.
    guard_mode = models.CharField("حارس الموازنة", max_length=8, choices=GuardMode.choices, default=GuardMode.AUTO)
    # موازنة سالبة معلنة لحساب عكسي (م-13) حين لا يدل الاسم وحده.
    allow_negative = models.BooleanField("موازنة سالبة (حساب عكسي)", default=False)
    # عملة الموازنة (م-15): فراغ = عملة الشركة. بعملة أجنبية يُحفظ
    # المبلغ الأصلي والسعر المخطط، و`amount` مقابله بالأساسية
    # (amount_fc × planned_rate) — فيُفكَّك الانحراف سعرًا وكمية.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عملة الموازنة",
        related_name="budget_lines",
    )
    amount_fc = models.DecimalField("المبلغ بعملة الموازنة", max_digits=15, decimal_places=2, null=True, blank=True)
    planned_rate = models.DecimalField("سعر الصرف المخطط", max_digits=14, decimal_places=6, null=True, blank=True)

    @property
    def guard_enabled(self) -> bool:
        """هل يحرس هذا السطر الترحيل؟ (م-9)"""
        if self.guard_mode == self.GuardMode.ON:
            return True
        if self.guard_mode == self.GuardMode.OFF:
            return False
        return self.account.kind in ("expense", "asset")

    class Meta:
        verbose_name = "سطر موازنة"
        verbose_name_plural = "موازنات الشركة"
        ordering = ["fiscal_year", "account__code", "month"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="ck_budget_month_range",
            ),
            # التفرّد بالبُعدين الجديدين. `nulls_distinct=False` ضروري: في
            # PostgreSQL اعتبار NULL مختلفًا كان يسمح بسطرين متطابقين على
            # مستوى الشركة لنفس الحساب والشهر.
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "account", "month", "branch", "cost_center"],
                name="uniq_budget_line_scope",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        return f"{self.fiscal_year.name} — {self.account.code} — شهر {self.month}: {self.amount}"


class BudgetPlan(models.Model):
    """حالة اعتماد موازنة سنة مالية ونسختها المعتمدة الحاكمة (م-1).

    قبل أول اعتماد: السطور مسودة تحكم الحارس والتقرير كما كانت (لا تختفي
    رقابة قائمة عند العميل القائم). الاعتماد يلقط السطور في
    `BudgetApprovedLine` برقم نسخة ويقفل التعديل؛ وفتح مراجعة
    (`REVISING`) يسمح بتعديل المسودة لكن النسخة المعتمدة الأخيرة تبقى هي
    الحاكمة للحارس والتقرير حتى تُعتمد المراجعة نسخةً جديدة — فرفع سطر
    بعد تجاوز لا يمحو التجاوز لا في القفل ولا أثناء المراجعة.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمدة مقفلة"
        REVISING = "revising", "مراجعة مفتوحة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_plans",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_plans",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    # رقم آخر نسخة معتمدة (0 = لم تُعتمد بعد). النسخ المرقمة محفوظة كلها
    # في BudgetApprovedLine، والحاكمة هي هذا الرقم وحده.
    approved_version = models.PositiveIntegerField("رقم النسخة المعتمدة", default=0)
    approved_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="اعتمدها",
        related_name="approved_budget_plans",
    )
    approved_at = models.DateTimeField("وقت الاعتماد", null=True, blank=True)
    # سبب فتح المراجعة الحالية — إلزامي عند الفتح، ويبقى ظاهرًا حتى الاعتماد التالي.
    revision_reason = models.CharField("سبب المراجعة", max_length=255, blank=True)
    revision_opened_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فتح المراجعة",
        related_name="revised_budget_plans",
    )
    revision_opened_at = models.DateTimeField("وقت فتح المراجعة", null=True, blank=True)
    created_at = models.DateTimeField("أُنشئت", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "حالة اعتماد موازنة"
        verbose_name_plural = "حالات اعتماد الموازنات"
        constraints = [
            models.UniqueConstraint(fields=["company", "fiscal_year"], name="uniq_budget_plan_year"),
        ]

    def __str__(self):
        return f"{self.fiscal_year.name} — {self.get_status_display()} — نسخة {self.approved_version}"


class BudgetApprovedLine(models.Model):
    """سطر من نسخة موازنة معتمدة: لقطة مقفلة لا تُعدَّل (م-1).

    الاعتماد ينسخ سطور المسودة هنا برقم النسخة، والحارس والتقرير يقرآن
    آخر نسخة معتمدة لا المسودة — فتعديل المسودة أثناء مراجعة مفتوحة لا
    يغيّر السقف الحاكم حتى تُعتمد المراجعة. كل النسخ تبقى محفوظة.
    """

    plan = models.ForeignKey(
        BudgetPlan,
        on_delete=models.CASCADE,
        verbose_name="حالة الاعتماد",
        related_name="approved_lines",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_approved_lines",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_approved_lines",
    )
    version = models.PositiveIntegerField("رقم النسخة")
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="budget_approved_lines",
    )
    month = models.PositiveIntegerField("الشهر (1-12)")
    amount = models.DecimalField("المبلغ المعتمد", max_digits=15, decimal_places=2)
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="budget_approved_lines",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="budget_approved_lines",
    )
    # حقول الرقابة كما اعتُمدت (م-7/م-9/م-13/م-15): اللقطة بلا أساس
    # رقابة وحارس وعملة كانت تكسر الحارس والتقرير بعد الاعتماد أو
    # تعيدهما لافتراضي المسودة — الاعتماد يقفل هذه القيم أيضًا.
    control_basis = models.CharField(
        "أساس الرقابة",
        max_length=16,
        choices=BudgetLine.ControlBasis.choices,
        default=BudgetLine.ControlBasis.MONTHLY,
    )
    guard_mode = models.CharField(
        "حارس الموازنة", max_length=8, choices=BudgetLine.GuardMode.choices, default=BudgetLine.GuardMode.AUTO
    )
    allow_negative = models.BooleanField("موازنة سالبة (حساب عكسي)", default=False)
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عملة الموازنة",
        related_name="budget_approved_lines",
    )
    amount_fc = models.DecimalField("المبلغ بعملة الموازنة", max_digits=15, decimal_places=2, null=True, blank=True)
    planned_rate = models.DecimalField("سعر الصرف المخطط", max_digits=14, decimal_places=6, null=True, blank=True)

    @property
    def guard_enabled(self) -> bool:
        """هل يحرس هذا السطر المعتمد الترحيل؟ (م-9)"""
        if self.guard_mode == BudgetLine.GuardMode.ON:
            return True
        if self.guard_mode == BudgetLine.GuardMode.OFF:
            return False
        return self.account.kind in ("expense", "asset")

    class Meta:
        verbose_name = "سطر موازنة معتمد"
        verbose_name_plural = "سطور الموازنة المعتمدة"
        ordering = ["version", "account__code", "month"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="ck_budget_approved_month_range",
            ),
            models.UniqueConstraint(
                fields=["plan", "version", "account", "month", "branch", "cost_center"],
                name="uniq_budget_approved_line_scope",
                nulls_distinct=False,
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "fiscal_year", "version", "month"],
                name="budget_appr_scope_idx",
            ),
        ]

    def __str__(self):
        return f"نسخة {self.version} — {self.account_id} — شهر {self.month}: {self.amount}"


class BudgetLineRevision(models.Model):
    """نسخة من تعديل سطر موازنة: من كم إلى كم، من عدّله ومتى ولماذا (بند ١٥٩).

    الموازنة رقم معلن يُقارَن به الصرف، فتعديله بعد الترحيل يغيّر الحكم على
    قيود سبق أن مرّت: رفع السقف بعد تجاوز يمحو التجاوز من التقرير. النسخة
    تُبقي الأثر كاملًا (المبلغ قبل وبعد، الفاعل، الوقت، السبب)، فيبقى تعديل
    الموازنة رجعيًا مرئيًا لا صامتًا. وبعد الاعتماد يقفل التعديل أصلًا
    (م-1: `BudgetPlan`)، ولا يُفتح إلا بمراجعة مرقمة بسبب، وتبقى النسخة
    المعتمدة حاكمة حتى اعتماد المراجعة.
    """

    class Source(models.TextChoices):
        GRID = "grid", "شبكة الموازنة"
        API = "api", "شاشة السطر"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_revisions",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_revisions",
    )
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="budget_revisions",
    )
    month = models.PositiveIntegerField("الشهر (1-12)")
    # نطاق السطر وقت التعديل — النسخة تحمل نطاقها، فتعديل سطر فرع لا
    # يُقرأ كتعديل على سطر الشركة.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="budget_revisions",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="budget_revisions",
    )
    # None في `old_amount` = إنشاء سطر، وفي `new_amount` = حذف سطر.
    old_amount = models.DecimalField("المبلغ قبل", max_digits=15, decimal_places=2, null=True, blank=True)
    new_amount = models.DecimalField("المبلغ بعد", max_digits=15, decimal_places=2, null=True, blank=True)
    reason = models.CharField("سبب التعديل", max_length=255, blank=True)
    changed_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عدّله",
        related_name="budget_revisions",
    )
    changed_at = models.DateTimeField("وقت التعديل", auto_now_add=True)
    source = models.CharField("المصدر", max_length=16, choices=Source.choices, default=Source.API)

    class Meta:
        verbose_name = "نسخة تعديل موازنة"
        verbose_name_plural = "نسخ تعديل الموازنات"
        ordering = ["fiscal_year", "account__code", "month", "changed_at"]
        indexes = [
            models.Index(fields=["company", "fiscal_year", "account", "month"], name="budget_rev_scope_idx"),
        ]

    def __str__(self):
        return f"{self.account_id} — شهر {self.month}: {self.old_amount} ← {self.new_amount}"
