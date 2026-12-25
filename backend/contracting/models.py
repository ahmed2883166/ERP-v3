"""نماذج المقاولات — التدفقات الكاملة (المرحلة 4).


التصميم المحاسبي:
  - المستخلص: عند الاعتماد يرحّل قيدًا — مدين: العملاء (1100) بالصافي
    + محجوز ضمان مستخلصات (1310) بالمحجوز / دائن: إيرادات عقود (4300)
    بالإجمالي. التحصيل يقبض الصافي فقط، والمحجوز يُفرَج عنه عند التسليم
    (مدين 1100 / دائن 1310) ثم يُحصَّل كأي ذمة عميل.
  - صرف مواد لمشروع: من المخزون بتكلفة محرك الجرد المستمر (FIFO/متوسط/
    معياري) — مدين: تكاليف المشاريع (6300) / دائن: المخزون (1200).
  - مصروف مباشر: صرف خزينة مقابل تكاليف المشاريع (6300).
  - مدفوعات مقاولي الباطن: صرف خزينة مقابل تكاليف المشاريع (6300)؛
    والمحجوز منهم يُسجَّل مدين 6300 / دائن محجوز ضمان مقاولي الباطن (2300).
    لا يُستخدم حساب الموردين (2000) لأن الاعتماد لا ينشئ ذمة دائنة سابقة.
  - العكس دائمًا بقيد عكسي أو بحركة خزينة عكسية — لا حذف صامت أبدًا.
"""

from core.models import NumberedDocumentMixin

from decimal import Decimal

from django.conf import settings
from django.db import models


MONEY = {"max_digits": 15, "decimal_places": 2}
QTY = {"max_digits": 12, "decimal_places": 3}


class Project(models.Model):
    """مشروع مقاولات."""

    class Status(models.TextChoices):
        PLANNING = "PLANNING", "تخطيط"
        ACTIVE = "ACTIVE", "جاري"
        ON_HOLD = "ON_HOLD", "متوقف مؤقتًا"
        COMPLETED = "COMPLETED", "مكتمل"
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="projects",
    )
    # فرع المشروع: قيود المستخلصات وشهادات مقاولي الباطن والإفراج
    # عن المحجوز تُنسب إليه فتظهر في ميزان مراجعة الفرع. بلا فرع =
    # على مستوى الشركة (تظهر في «كل الفروع» فقط) — سياسة موثّقة.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="projects",
    )
    name = models.CharField("اسم المشروع", max_length=255)
    client = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="projects",
    )
    location = models.CharField("الموقع", max_length=255, blank=True)
    start_date = models.DateField("تاريخ البداية", null=True, blank=True)
    end_date = models.DateField("تاريخ النهاية", null=True, blank=True)
    budget = models.DecimalField("الميزانية", max_digits=15, decimal_places=2, default=Decimal("0"))

    class BudgetEnforcement(models.TextChoices):
        INHERIT = "INHERIT", "حسب ضبط الشركة"
        WARN = "WARN", "تحذير فقط"
        BLOCK = "BLOCK", "منع التجاوز"

    # مقاولات ١٠ (دفعة ٣): منع/تحذير الميزانية لكل مشروع لا للشركة كلها.
    budget_enforcement = models.CharField(
        "ضبط تجاوز الميزانية", max_length=8, choices=BudgetEnforcement.choices, default=BudgetEnforcement.INHERIT
    )
    # مركز تكلفة المشروع (بند ٨٧): مصدر الوراثة لمستندات المصروف على
    # المشروع عندما لا يختار المستخدم مركزًا. اختياري.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="contracting_projects",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.PLANNING)

    class Meta:
        verbose_name = "مشروع"
        verbose_name_plural = "المشاريع"
        ordering = ["-id"]

    def __str__(self):
        return self.name


class Contract(NumberedDocumentMixin, models.Model):
    """عقد مقاولات مرتبط بمشروع."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACTIVE = "ACTIVE", "ساري"
        COMPLETED = "COMPLETED", "منتهي"
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="contracts",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="contracts",
    )
    number = models.CharField("رقم العقد", max_length=64, blank=True, default="")
    title = models.CharField("عنوان العقد", max_length=255)
    amount = models.DecimalField("قيمة العقد", max_digits=15, decimal_places=2, default=Decimal("0"))
    retention_rate = models.DecimalField(
        "نسبة محجوز الضمان %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("5.00"),
    )
    start_date = models.DateField("تاريخ البداية", null=True, blank=True)
    end_date = models.DateField("تاريخ النهاية (التسليم المتفق عليه)", null=True, blank=True)
    # M-019: غرامة التأخير — نسبة يومية من قيمة العقد بسقف نسبة، تُخصم من
    # المستخلص (تخفيض إيراد العقد 4300) لا تُسجَّل إيرادًا مستقلًا.
    # الافتراضي صفر: لا غرامة إلا إذا كتبها المستخدم في العقد صراحةً —
    # 0.5% يوميًا كافتراضي كانت تخصم آلافًا من عقد لم يتفق طرفاه على غرامة.
    late_penalty_rate = models.DecimalField(
        "غرامة التأخير اليومية %", max_digits=5, decimal_places=2, default=Decimal("0")
    )
    late_penalty_cap_pct = models.DecimalField(
        "سقف غرامة التأخير % من قيمة العقد", max_digits=5, decimal_places=2, default=Decimal("10.00")
    )
    # تاريخ التسليم الفعلي: به تُحسب أيام التأخير. فارغ = لم يُسلَّم بعد.
    actual_delivery_date = models.DateField("تاريخ التسليم الفعلي", null=True, blank=True)
    # مقاولات ١٣ (دفعة ٣): استحقاق إفراج محجوز الضمان — قبله لا إفراج.
    retention_due_date = models.DateField("تاريخ استحقاق إفراج المحجوز", null=True, blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "project__branch"

    class Meta:
        verbose_name = "عقد مقاولات"
        verbose_name_plural = "عقود المقاولات"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_contract_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.title}"


class BOQItem(models.Model):
    """بند مقايسة (Bill of Quantities) داخل مشروع."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="boq_items",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="boq_items",
    )
    code = models.CharField("كود البند", max_length=32)
    description = models.CharField("البيان", max_length=500)
    unit = models.CharField("الوحدة", max_length=32, default="م")
    quantity = models.DecimalField("الكمية", max_digits=12, decimal_places=3, default=Decimal("0"))
    unit_price = models.DecimalField("سعر الوحدة", max_digits=15, decimal_places=2, default=Decimal("0"))

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "project__branch"

    class Meta:
        verbose_name = "بند مقايسة"
        verbose_name_plural = "بنود المقايسات"
        unique_together = [("project", "code")]
        ordering = ["project", "code"]

    @property
    def total(self) -> Decimal:
        return self.quantity * self.unit_price

    def __str__(self):
        return f"{self.code} — {self.description}"


class Subcontractor(NumberedDocumentMixin, models.Model):
    """مقاول باطن."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="subcontractors",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المورّد المرتبط",
        related_name="subcontractors",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    specialty = models.CharField("التخصص", max_length=255, blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "مقاول باطن"
        verbose_name_plural = "مقاولو الباطن"
        ordering = ["name"]

    def __str__(self):
        return self.name


class SubcontractorContract(NumberedDocumentMixin, models.Model):
    """عقد مقاول باطن — نطاقه بنود مقايسة من مشروع."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACTIVE = "ACTIVE", "ساري"
        COMPLETED = "COMPLETED", "منتهي"
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="subcontractor_contracts",
    )
    subcontractor = models.ForeignKey(
        Subcontractor,
        on_delete=models.CASCADE,
        verbose_name="مقاول الباطن",
        related_name="contracts",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="subcontractor_contracts",
    )
    number = models.CharField("رقم العقد", max_length=64, blank=True, default="")
    title = models.CharField("عنوان العقد", max_length=255)
    amount = models.DecimalField("قيمة العقد", max_digits=15, decimal_places=2, default=Decimal("0"))
    retention_rate = models.DecimalField(
        "نسبة محجوز الضمان %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("5.00"),
    )
    start_date = models.DateField("تاريخ البداية", null=True, blank=True)
    end_date = models.DateField("تاريخ النهاية", null=True, blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "project__branch"

    class Meta:
        verbose_name = "عقد مقاول باطن"
        verbose_name_plural = "عقود مقاولي الباطن"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_subcontractor_contract_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.title}"


class SubcontractorContractLine(models.Model):
    """بند في عقد مقاول باطن — مرتبط ببند مقايسة أو حر."""

    contract = models.ForeignKey(
        SubcontractorContract,
        on_delete=models.CASCADE,
        verbose_name="العقد",
        related_name="lines",
    )
    boq_item = models.ForeignKey(
        BOQItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند المقايسة",
        related_name="subcontractor_lines",
    )
    description = models.CharField("البيان", max_length=500)
    unit = models.CharField("الوحدة", max_length=32, default="م")
    quantity = models.DecimalField("الكمية", **QTY, default=Decimal("0"))
    unit_price = models.DecimalField("سعر الوحدة", **MONEY, default=Decimal("0"))

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "contract__project__branch"

    class Meta:
        verbose_name = "بند عقد مقاول باطن"
        verbose_name_plural = "بنود عقود مقاولي الباطن"
        ordering = ["contract", "id"]

    @property
    def total(self) -> Decimal:
        return self.quantity * self.unit_price

    def __str__(self):
        return f"{self.description} — {self.total}"


class SubcontractorCertificate(NumberedDocumentMixin, models.Model):
    """شهادة أعمال معتمَدة لمقاول باطن — أساس الاستحقاق لتكلفة المشروع.

    قبل هذه الشهادة كانت تكلفة مقاول الباطن تُعترف بها عند الدفع
    فقط، فيظهر ربح المشروع مضخَّمًا ما دامت الأعمال المعتمَدة لم
    تُدفع بعد. الاعتماد يرحّل قيد استحقاق (مدين 6300 / دائن 2000)،
    والدفعة المرتبطة بالشهادة تسدّد الذمة (مدين 2000 / دائن الخزينة)
    فلا ازدواج في التكلفة.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        APPROVED = "APPROVED", "معتمَدة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="subcontractor_certificates",
    )
    contract = models.ForeignKey(
        SubcontractorContract,
        on_delete=models.CASCADE,
        verbose_name="العقد",
        related_name="certificates",
    )
    number = models.CharField("رقم الشهادة", max_length=64, blank=True, default="")
    certificate_date = models.DateField("تاريخ الشهادة")
    amount = models.DecimalField("قيمة الأعمال المعتمَدة", **MONEY)
    # ضريبة القيمة المضافة والخصم من المنبع على شهادة مقاول الباطن.
    # صفر افتراضيًا = السلوك القديم بالحرف (شهادات قائمة بلا ضريبة ولا خصم).
    tax_rate = models.DecimalField("نسبة ضريبة القيمة المضافة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    withholding_rate = models.DecimalField(
        "نسبة الخصم من المنبع %", max_digits=7, decimal_places=4, default=Decimal("0")
    )
    tax_amount = models.DecimalField("ضريبة القيمة المضافة", **MONEY, default=Decimal("0"))
    withholding_amount = models.DecimalField("المخصوم من المنبع", **MONEY, default=Decimal("0"))
    retention_amount = models.DecimalField("محجوز الضمان المحتجَز", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الاستحقاق",
        related_name="subcontractor_certificates",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "contract__project__branch"

    class Meta:
        verbose_name = "شهادة أعمال مقاول باطن"
        verbose_name_plural = "شهادات أعمال مقاولي الباطن"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_subcontractor_certificate_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class SubcontractorCertificateLine(models.Model):
    """بند في شهادة أعمال مقاول باطن — مربوط ببند عقد مقاول الباطن (M-025).

    قبل هذا الجدول كانت الشهادة مبلغًا إجماليًا واحدًا بلا بنود، فلا
    يُعرف أي بند عقد استُهلك ولا يُمنع تجاوز كميته، ولا يمكن ربط
    الشهادة ببنود العقد بندًا ببند.
    """

    certificate = models.ForeignKey(
        SubcontractorCertificate,
        on_delete=models.CASCADE,
        verbose_name="الشهادة",
        related_name="lines",
    )
    contract_line = models.ForeignKey(
        SubcontractorContractLine,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="بند عقد مقاول الباطن",
        related_name="certificate_lines",
    )
    description = models.CharField("البيان", max_length=500, blank=True)
    quantity = models.DecimalField("الكمية المعتمدة", **QTY)
    unit_price = models.DecimalField("سعر الوحدة", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند شهادة مقاول باطن"
        verbose_name_plural = "بنود شهادات مقاولي الباطن"
        ordering = ["certificate", "id"]

    @property
    def amount(self) -> Decimal:
        return self.quantity * self.unit_price

    def __str__(self):
        return (
            f"{self.description or (self.contract_line.description if self.contract_line_id else '')} × {self.quantity}"
        )


class SubcontractorPayment(NumberedDocumentMixin, models.Model):
    """دفعة لمقاول باطن عبر الخزينة — تكلفة مشروع (6300) تُعترف بها عند الدفع."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="subcontractor_payments",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="subcontractor_payments",
    )
    contract = models.ForeignKey(
        SubcontractorContract,
        on_delete=models.CASCADE,
        verbose_name="العقد",
        related_name="payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="subcontractor_payments",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="subcontractor_payments",
    )
    certificate = models.ForeignKey(
        SubcontractorCertificate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="شهادة الأعمال المرتبطة",
        related_name="payments",
    )
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="subcontractor_payment_reversals",
    )
    number = models.CharField("رقم الدفعة", max_length=64, blank=True, default="")
    payment_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ المدفوع نقدًا", **MONEY)
    retention_held = models.DecimalField("المحجوز من هذه الدفعة", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة مقاول باطن"
        verbose_name_plural = "مدفوعات مقاولي الباطن"
        ordering = ["-payment_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_subcontractor_payment_company_number",
            ),
        ]

    @property
    def certified_amount(self) -> Decimal:
        """المبلغ المعتمَد في هذه الدفعة = النقدي + المحجوز."""
        return self.amount + self.retention_held

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class SubcontractorRetentionRelease(NumberedDocumentMixin, models.Model):
    """صرف محجوز ضمان مقاول باطن — مدين 2300 / دائن الخزينة.

    المحجوز يُحتجز عند اعتماد الشهادة (دائن 2300) أو عند الدفعة بلا شهادة،
    وكان لا سبيل لصرفه بعد انتهاء فترة الضمان فيبقى التزامًا دائمًا في
    2300. هذا المستند هو الصرف الفعلي، وسقفه ما زال محتجزًا للعقد.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="subcontractor_retention_releases",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="subcontractor_retention_releases",
    )
    contract = models.ForeignKey(
        SubcontractorContract,
        on_delete=models.CASCADE,
        verbose_name="العقد",
        related_name="retention_releases",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="subcontractor_retention_releases",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="subcontractor_retention_releases",
    )

    class Status(models.TextChoices):
        POSTED = "POSTED", "مصروف"
        REVERSED = "REVERSED", "معكوس"

    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.POSTED)
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة عكس الصرف",
        related_name="subcontractor_retention_release_reversals",
    )
    number = models.CharField("رقم المستند", max_length=20, blank=True)
    release_date = models.DateField("تاريخ الصرف")
    amount = models.DecimalField("المبلغ المصروف", **MONEY, default=Decimal("0"))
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
        verbose_name = "صرف محجوز مقاول باطن"
        verbose_name_plural = "صرف محتجَزات مقاولي الباطن"
        ordering = ["-release_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_subcontractor_retention_release_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class ProgressBilling(NumberedDocumentMixin, models.Model):
    """مستخلص أعمال (فاتورة مرحلية) لمشروع.

    amount = الإجمالي المنفَّذ (سعر البنود)، retention_amount = المحجوز،
    net_amount = الصافي القابل للتحصيل فورًا.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"
        APPROVED = "APPROVED", "معتمَد"
        PAID = "PAID", "مدفوع"
        REVERSED = "REVERSED", "معكوس"

    class Kind(models.TextChoices):
        """نوع المستخلص: جزئي أثناء التنفيذ، وختامي واحد يقفل حساب العقد (بند ٦٨)."""

        PARTIAL = "PARTIAL", "مستخلص جزئي"
        FINAL = "FINAL", "مستخلص ختامي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="progress_billings",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="billings",
    )
    contract = models.ForeignKey(
        Contract,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العقد",
        related_name="billings",
    )
    number = models.CharField("رقم المستخلص", max_length=64, blank=True, default="")
    kind = models.CharField("نوع المستخلص", max_length=8, choices=Kind.choices, default=Kind.PARTIAL)
    billing_date = models.DateField("التاريخ")
    retention_rate = models.DecimalField(
        "نسبة محجوز الضمان %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("5.00"),
    )
    amount = models.DecimalField("الإجمالي المنفَّذ", max_digits=15, decimal_places=2, default=Decimal("0"))
    retention_amount = models.DecimalField("المحجوز", max_digits=15, decimal_places=2, default=Decimal("0"))
    net_amount = models.DecimalField("الصافي القابل للتحصيل", max_digits=15, decimal_places=2, default=Decimal("0"))
    tax_rate = models.DecimalField(
        "نسبة ضريبة القيمة المضافة %",
        max_digits=7,
        decimal_places=4,
        default=Decimal("0"),
    )
    adjustments_total = models.DecimalField(
        "صافي الإضافات والخصومات", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    tax_total = models.DecimalField("إجمالي الضريبة", max_digits=15, decimal_places=2, default=Decimal("0"))
    # خصم منبع العميل على المستخلص (مقاولات ٥): خارج أساس VAT والربحية —
    # العميل يخصمه من الصافي ويورّده، فيُقيَّد مدين 1140 لا بند خصم على الإيراد.
    wht_rate = models.DecimalField("نسبة الخصم من المنبع %", max_digits=7, decimal_places=4, default=Decimal("0"))
    wht_amount = models.DecimalField("المخصوم من المنبع", max_digits=15, decimal_places=2, default=Decimal("0"))
    # M-019: غرامة التأخير المحسوبة عند الاعتماد من شروط العقد — بند ظاهر
    # في كشف المستخلص، تُخصم من إيراد العقد قبل المحجوز والضريبة.
    late_penalty_amount = models.DecimalField(
        "غرامة التأخير المخصومة", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    # المسترد من الدفعات المقدمة على العقد داخل هذا المستخلص — مدين 2140
    # ودائنه على ذمة العميل، فلا يُحصَّل ما استُرد من مقدمة سابقة.
    advance_deducted = models.DecimalField(
        "المسترد من الدفعات المقدمة", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="progress_billing",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "project__branch"

    class Meta:
        verbose_name = "مستخلص"
        verbose_name_plural = "المستخلصات"
        ordering = ["-billing_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_progress_billing_company_number",
            ),
            # بند ٦٨: مستخلص ختامي واحد لكل عقد — العقد لا يُغلق بمستخلصين
            # ختاميين، والمعكوس لا يمنع إنشاء بديله.
            models.UniqueConstraint(
                fields=["contract"],
                condition=models.Q(kind="FINAL") & ~models.Q(status="REVERSED") & models.Q(contract__isnull=False),
                name="uniq_final_billing_per_contract",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class BillingLine(models.Model):
    """سطر مستخلص: كمية منفَّذة من بند مقايسة في هذا المستخلص."""

    billing = models.ForeignKey(
        ProgressBilling,
        on_delete=models.CASCADE,
        verbose_name="المستخلص",
        related_name="lines",
    )
    boq_item = models.ForeignKey(
        BOQItem,
        on_delete=models.PROTECT,
        verbose_name="بند المقايسة",
        related_name="billing_lines",
    )
    executed_quantity = models.DecimalField("الكمية المنفَّذة", **QTY)
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "billing__project__branch"

    class Meta:
        verbose_name = "سطر مستخلص"
        verbose_name_plural = "سطور المستخلصات"
        ordering = ["billing", "id"]

    @property
    def amount(self) -> Decimal:
        return self.executed_quantity * self.unit_price

    def __str__(self):
        return f"{self.boq_item.code} × {self.executed_quantity}"


class BillingCollection(NumberedDocumentMixin, models.Model):
    """تحصيل من مستخلص عبر الخزينة — مقابل ذمم العميل (1100)."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="billing_collections",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="billing_collections",
    )
    billing = models.ForeignKey(
        ProgressBilling,
        on_delete=models.CASCADE,
        verbose_name="المستخلص",
        related_name="collections",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="billing_collections",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="billing_collections",
    )
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="billing_collection_reversals",
    )
    number = models.CharField("رقم التحصيل", max_length=64, blank=True, default="")
    collection_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تحصيل مستخلص"
        verbose_name_plural = "تحصيلات المستخلصات"
        ordering = ["-collection_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_billing_collection_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class RetentionRelease(models.Model):
    """إفراج عن محجوز ضمان مستخلص عند التسليم: مدين 1100 / دائن 1310."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="retention_releases",
    )
    billing = models.ForeignKey(
        ProgressBilling,
        on_delete=models.CASCADE,
        verbose_name="المستخلص",
        related_name="retention_releases",
    )
    release_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="retention_release",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "billing__project__branch"

    class Meta:
        verbose_name = "إفراج عن محجوز ضمان"
        verbose_name_plural = "إفراجات محجوز الضمان"
        ordering = ["-release_date", "-id"]

    def __str__(self):
        return f"إفراج {self.amount} — {self.billing.display_number}"


class ContractAdvance(NumberedDocumentMixin, models.Model):
    """دفعة مقدمة من العميل على عقد مقاولات — التزام إيراد مقدم (2140).

    قبض الدفعة: مدين الخزينة/البنك / دائن 2140، ولا يمس إيرادًا ولا ذمة.
    تُسترد بنسبة من قيمة كل مستخلص يُعتمد (مدين 2140 / دائن 1100 داخل قيد
    المستخلص) بسقف المتبقي منها، وعند المستخلص الختامي — بلوغ مجموع
    المعتمد قيمة العقد — يُسترد المتبقي كله فلا يبقى رصيد عالقًا في 2140.
    والعقد الذي يُنهى بمنفَّذ أقل من قيمته (أو يُلغى) لا يبلغ الختامي،
    فيُصفّى فرق المقدمة بمستند رد/تسوية (ContractAdvanceRefund) نقدًا
    للعميل، ولا يُقفل العقد وفي 2140 رصيد مقدمة غير مسوّى.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="contract_advances",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="contract_advances",
    )
    contract = models.ForeignKey(
        Contract,
        on_delete=models.PROTECT,
        verbose_name="العقد",
        related_name="advances",
    )
    number = models.CharField("رقم الدفعة المقدمة", max_length=64, blank=True, default="")
    advance_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    # نسبة تُسترد من قيمة كل مستخلص معتمد. صفر = لا استرداد تدريجي،
    # ويبقى الاسترداد كله للمستخلص الختامي.
    recovery_rate = models.DecimalField(
        "نسبة الاسترداد من كل مستخلص %", max_digits=5, decimal_places=2, default=Decimal("10.00")
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="contract_advances",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="contract_advance",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    audit_branch_field = "branch"

    class Meta:
        verbose_name = "دفعة مقدمة على عقد مقاولات"
        verbose_name_plural = "دفعات مقدمة على عقود المقاولات"
        ordering = ["-advance_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_contract_advance_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"

    @property
    def recovered_amount(self):
        """المسترد فعليًا من الدفعة (استردادات المستخلصات غير المعكوسة)."""
        total = self.recoveries.filter(status=ContractAdvanceRecovery.Status.POSTED).aggregate(
            total=models.Sum("amount")
        )["total"] or Decimal("0")
        return Decimal(total).quantize(Decimal("0.01"))

    @property
    def refunded_amount(self):
        """المردود منها بمستندات رد غير معكوسة."""
        total = self.refunds.filter(reversed=False).aggregate(total=models.Sum("amount"))["total"] or Decimal("0")
        return Decimal(total).quantize(Decimal("0.01"))

    @property
    def remaining_amount(self):
        if self.status == ContractAdvance.Status.REVERSED:
            return Decimal("0.00")
        remaining = Decimal(self.amount or 0) - self.recovered_amount - self.refunded_amount
        if remaining < 0:
            remaining = Decimal("0")
        return remaining.quantize(Decimal("0.01"))


class ContractAdvanceRecovery(models.Model):
    """استرداد جزء من الدفعة المقدمة داخل قيد مستخلص: مدين 2140 / دائن 1100.

    لا قيد مستقل: الاسترداد سطر داخل قيد المستخلص نفسه، والسجل يربط
    المبلغ بالدفعة والمستخلص ليُعكس مع عكس المستخلص ويُقرأ المتبقي.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    advance = models.ForeignKey(
        ContractAdvance,
        on_delete=models.PROTECT,
        verbose_name="الدفعة المقدمة",
        related_name="recoveries",
    )
    billing = models.ForeignKey(
        ProgressBilling,
        on_delete=models.PROTECT,
        verbose_name="المستخلص",
        related_name="advance_recoveries",
    )
    amount = models.DecimalField("المبلغ المسترد", **MONEY)
    recovery_date = models.DateField("تاريخ الاسترداد")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استرداد دفعة مقدمة"
        verbose_name_plural = "استردادات الدفعات المقدمة"
        ordering = ["-recovery_date", "-id"]

    def __str__(self):
        return f"{self.advance.display_number} ← {self.billing.display_number}: {self.amount}"


class ContractAdvanceRefund(models.Model):
    """رد/تسوية الجزء غير المسترد من دفعة مقدمة: مدين 2140 / دائن الخزينة.

    المستخلصات تسترد نسبة من كل مستخلص معتمد، والمستخلص الختامي يسترد
    المتبقي كله عند بلوغ المنفَّذ قيمة العقد. عقد يُنهى بمنفَّذ أقل من
    قيمته — أو يُلغى — لا يبلغ الختامي، فيبقى فرق المقدمة عالقًا في 2140
    بلا مسار. هذا المستند يُصفّي الفرق نقدًا للعميل، ويُعكس بحركة خزينة
    عكسية فتعود الدفعة كما كانت.
    """

    advance = models.ForeignKey(
        ContractAdvance,
        on_delete=models.PROTECT,
        verbose_name="الدفعة المقدمة",
        related_name="refunds",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="contract_advance_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="contract_advance_refund",
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    refund_date = models.DateField("تاريخ الرد")
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    audit_branch_field = "advance__branch"

    class Meta:
        verbose_name = "رد من دفعة مقدمة على عقد"
        verbose_name_plural = "ردود الدفعات المقدمة على عقود المقاولات"
        ordering = ["-refund_date", "-id"]

    def __str__(self):
        return f"{self.advance.display_number} — رد {self.amount}"


class ContractPenaltySettlement(NumberedDocumentMixin, models.Model):
    """تسوية غرامة تأخير تجاوزت قيمة المستخلصات: مدين 4300 / دائن 1100.

    الغرامة التراكمية تُخصم من كل مستخلص بما لا يزيد على قيمة المنفَّذ
    فيه، فما زاد لا يجد مستخلصًا يستوعبه. التسوية تُثبته تخفيضًا لإيراد
    العقد مقابل رصيد دائن للعميل (يُرد أو يُخصم من مستحقات لاحقة) بدل أن
    يبقى غير مسجَّل، وتُعكس بقيد عكسي.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="contract_penalty_settlements",
    )
    contract = models.ForeignKey(
        Contract,
        on_delete=models.PROTECT,
        verbose_name="العقد",
        related_name="penalty_settlements",
    )
    number = models.CharField("رقم التسوية", max_length=64, blank=True, default="")
    settlement_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="contract_penalty_settlement",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    audit_branch_field = "contract__project__branch"

    class Meta:
        verbose_name = "تسوية غرامة تأخير"
        verbose_name_plural = "تسويات غرامات التأخير"
        ordering = ["-settlement_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_contract_penalty_settlement_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.amount}"


class MaterialIssue(NumberedDocumentMixin, models.Model):
    """صرف مواد من المخزون لمشروع — بتكلفة محرك الجرد المستمر."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="material_issues",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="material_issues",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="material_issues",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="الصنف",
        related_name="material_issues",
    )
    quantity = models.DecimalField("الكمية", **QTY)
    # مخزن الصرف (اختياري): بلا تحديد يُصرف من المخزن الافتراضي للفرع.
    # بتحديده يخرج الصنف وتكلفته من هذا المخزن وحده، ويُرفض الترحيل إن
    # لم يكفِ رصيده — بلا سحب صامت من مخزن آخر.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن الصرف",
        related_name="material_issues",
    )
    # شرائح الطبقات المستهلَكة عند الترحيل [{layer_id, quantity,
    # unit_cost}] — العكس يعيد الطبقات بعينها لا متوسطًا مخلوطًا.
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة", default=list, blank=True)
    # شرائح التشغيلات التي خرجت من المخزون عند الترحيل [{batch_id,
    # quantity}] — يحفظها الصرف لأن رصيد التشغيلة لا يتغيّر مع محرك
    # التكلفة وحده: بلا حفظها كان المرتجع/العكس يرد الكمية للمخزون
    # العام ولا يردّها للتشغيلة، فيختلف الرصيد عن مجموع التشغيلات.
    batch_breakdown = models.JSONField("تفصيل التشغيلات المصروفة", default=list, blank=True)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=15, decimal_places=4, default=Decimal("0"))
    total_cost = models.DecimalField("إجمالي التكلفة", max_digits=15, decimal_places=2, default=Decimal("0"))
    issue_date = models.DateField("التاريخ")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="material_issue",
    )
    # المرتجع التراكمي من الصرفية (مجموع المرتجعات المرحّلة). الصرفية
    # تبقى POSTED بعد الإرجاع الجزئي: المرتجع مستند مستقل بتاريخه، وإلا
    # محا العكس تاريخ الصرف الأصلي.
    returned_quantity = models.DecimalField("المرتجع التراكمي", default=Decimal("0"), **QTY)
    number = models.CharField("رقم الصرفية", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "صرفية مواد لمشروع"
        verbose_name_plural = "صرفيات مواد المشاريع"
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_material_issue_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.product.name} × {self.quantity}"

    @property
    def remaining_quantity(self):
        return self.quantity - self.returned_quantity


class MaterialIssueReturn(NumberedDocumentMixin, models.Model):
    """مرتجع جزئي من صرفية مواد: يعيد كمية من المصروف للمخزن المستلم
    بشرائح طبقاتها الأصلية، بقيد عكسي مدين 1200 / دائن 6300."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="material_issue_returns",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="material_issue_returns",
    )
    material_issue = models.ForeignKey(
        MaterialIssue,
        on_delete=models.PROTECT,
        verbose_name="صرفية المواد",
        related_name="returns",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="الصنف",
        related_name="material_issue_returns",
    )
    quantity = models.DecimalField("الكمية المرتجعة", **QTY)
    # المخزن المستلم إلزامي: الإرجاع لمخزن الصرف نفسه يفترض أن الصرف كان
    # منه، والصرفية لا تحمل مخزنًا.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        verbose_name="المخزن المستلم",
        related_name="material_issue_returns",
    )
    # الشرائح المُعادة فعليًا [{layer_id, quantity, unit_cost, warehouse_id}]
    # — تُحفظ للعكس ولتدقيق التكلفة، لا تُحسب مرة أخرى عند العكس.
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة", default=list, blank=True)
    # التشغيلات التي أُعيدت فعليًا [{batch_id, quantity}] — عكس المرتجع
    # يخصم هذه التشغيلات بعينها لا تشغيلة أخرى.
    batch_breakdown = models.JSONField("تفصيل التشغيلات المُعادة", default=list, blank=True)
    total_cost = models.DecimalField("قيمة المرتجع", max_digits=15, decimal_places=2, default=Decimal("0"))
    return_date = models.DateField("تاريخ المرتجع")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="material_issue_return",
    )
    number = models.CharField("رقم المرتجع", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مرتجع صرفية مواد"
        verbose_name_plural = "مرتجعات صرفيات المواد"
        ordering = ["-return_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_material_issue_return_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.product.name} × {self.quantity}"


class ProjectResourceCost(NumberedDocumentMixin, models.Model):
    """تكلفة عمالة أو معدات على مشروع — ساعات × سعر (M-024/ب).

    قبل هذا المستند كانت تكلفة المشروع تعرف المواد والمصروف المباشر
    ومقاولي الباطن فقط؛ العمالة والمعدات كانت تُدفع من الخزينة كمصروف
    عام بلا مشروع ولا تفصيل. هنا التكلفة مهيكلة: نوع (عمالة/معدات)،
    بيان المورد، الساعات، سعر الساعة، وتاريخ، ومركز تكلفة اختياري.
    """

    class Kind(models.TextChoices):
        LABOR = "LABOR", "عمالة"
        EQUIPMENT = "EQUIPMENT", "معدات"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="project_resource_costs"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع", related_name="project_resource_costs"
    )
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, verbose_name="المشروع", related_name="resource_costs"
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices, default=Kind.LABOR)
    description = models.CharField("البيان", max_length=500)
    hours = models.DecimalField("الساعات", max_digits=12, decimal_places=2, default=Decimal("0"))
    rate = models.DecimalField("سعر الساعة", max_digits=15, decimal_places=4, default=Decimal("0"))
    amount = models.DecimalField("الإجمالي", max_digits=15, decimal_places=2, default=Decimal("0"))
    cost_date = models.DateField("التاريخ")
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="project_resource_costs",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="project_resource_costs",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="project_resource_costs",
    )
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="project_resource_cost_reversals",
    )
    number = models.CharField("رقم المستند", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تكلفة عمالة/معدات"
        verbose_name_plural = "تكاليف العمالة والمعدات"
        ordering = ["-cost_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_project_resource_cost_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.description} — {self.amount}"


class MaterialLoss(NumberedDocumentMixin, models.Model):
    """إتلاف أو فاقد مواد — خروج مخزون بتكلفته بسبب مصنَّف (M-024).

    قبل هذا المستند كان لا سبيل لتسجيل تلف/فاقد: المخزون يُصرف للمشروع أو
    يُباع، فأي نقص حقيقي كان يظهر كتسوية جرد بلا سبب. هنا الخروج له سبب
    مكتوب (تلف · فاقد · سرقة · انتهاء صلاحية) وقيد: مدين 6300 لو مربوطًا
    بمشروع (التكلفة تكلفة المشروع) أو 5200 «فروقات جرد المخزون» لو مستودع
    عام، ودائن 1200 المخزون.
    """

    class Reason(models.TextChoices):
        DAMAGE = "DAMAGE", "تلف"
        LOSS = "LOSS", "فاقد"
        THEFT = "THEFT", "سرقة"
        EXPIRY = "EXPIRY", "انتهاء صلاحية"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="material_losses"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع", related_name="material_losses"
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المشروع (إن كان الفاقد في الموقع)",
        related_name="material_losses",
    )
    product = models.ForeignKey(
        "retail.Product", on_delete=models.PROTECT, verbose_name="الصنف", related_name="material_losses"
    )
    quantity = models.DecimalField("الكمية", **QTY)
    reason = models.CharField("السبب", max_length=12, choices=Reason.choices, default=Reason.DAMAGE)
    loss_date = models.DateField("التاريخ")
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=15, decimal_places=4, default=Decimal("0"))
    total_cost = models.DecimalField("إجمالي التكلفة", max_digits=15, decimal_places=2, default=Decimal("0"))
    # شرائح الطبقات المستهلَكة — العكس يعيدها بعينها لا بمتوسط مخلوط.
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة", default=list, blank=True)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="material_loss",
    )
    number = models.CharField("رقم المستند", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إتلاف/فاقد مواد"
        verbose_name_plural = "إتلاف وفاقد المواد"
        ordering = ["-loss_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_material_loss_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.display_number} — {self.product.name} × {self.quantity} ({self.get_reason_display()})"


class DirectExpense(NumberedDocumentMixin, models.Model):
    """مصروف مباشر على مشروع — صرف خزينة مقابل تكاليف المشاريع (6300)."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="direct_expenses",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="direct_expenses",
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        verbose_name="المشروع",
        related_name="direct_expenses",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="direct_expenses",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="direct_expenses",
    )
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="direct_expense_reversals",
    )
    # مركز التكلفة (بند ٨٧): المصروف المباشر يُقيَّد على 6300 وهو حساب
    # مصروف تحليلي، فمركزه يُحفظ على سطر القيد ويظهر في تقرير المصروفات
    # حسب المركز. اختياري، ويصبح مطلوبًا إذا كانت الشركة تعمل بمراكز نشطة.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="direct_expenses",
    )
    description = models.CharField("البيان", max_length=500)
    amount = models.DecimalField("المبلغ", **MONEY)
    expense_date = models.DateField("التاريخ")
    number = models.CharField("رقم المصروف", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مصروف مباشر لمشروع"
        verbose_name_plural = "مصروفات المشاريع المباشرة"
        ordering = ["-expense_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_direct_expense_company_number",
            ),
        ]

    def __str__(self):
        return f"{self.description} — {self.amount}"


class ContractingInvoiceAdjustmentItem(models.Model):
    """بند إضافة/خصم مرن خاص بعميل على مستخلصات المقاولات."""

    class Kind(models.TextChoices):
        ADDITION = "ADDITION", "إضافة"
        DEDUCTION = "DEDUCTION", "خصم"

    class CalcType(models.TextChoices):
        FIXED = "FIXED", "مبلغ ثابت"
        PERCENT = "PERCENT", "نسبة من قيمة المستخلص"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="contracting_adjustment_items")
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.CASCADE,
        verbose_name="العميل",
        related_name="contracting_adjustment_items",
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    calc_type = models.CharField("طريقة الحساب", max_length=12, choices=CalcType.choices, default=CalcType.FIXED)
    value = models.DecimalField("القيمة", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="contracting_adjustment_items",
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    apply_by_default = models.BooleanField("يُطبق افتراضيًا", default=False)
    is_active = models.BooleanField("نشط", default=True)
    sort_order = models.PositiveIntegerField("الترتيب", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "بند إضافة/خصم مقاولات"
        verbose_name_plural = "بنود إضافات وخصومات المقاولات"
        ordering = ["customer__name", "sort_order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="contracting_adj_item_value_nonneg"),
            models.CheckConstraint(condition=models.Q(tax_rate__gte=0), name="contracting_adj_item_tax_nonneg"),
            # بند متوسط: نسبة الضريبة بلا حد أعلى كانت تقبل 150% و500% فتنفخ
            # فاتورة العميل. النسبة بين 0 و100 كسائر نسب البرنامج.
            models.CheckConstraint(condition=models.Q(tax_rate__lte=100), name="contracting_adj_item_tax_max"),
        ]


class ContractingInvoiceAdjustment(models.Model):
    """لقطة بند مطبق على مستخلص — لا تتغير بتعديل البند بعد الإنشاء."""

    billing = models.ForeignKey(ProgressBilling, on_delete=models.CASCADE, related_name="adjustments")
    item = models.ForeignKey(
        ContractingInvoiceAdjustmentItem, on_delete=models.PROTECT, related_name="applied_adjustments"
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=ContractingInvoiceAdjustmentItem.Kind.choices)
    amount = models.DecimalField("المبلغ", **MONEY)
    account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, related_name="applied_contracting_adjustments"
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # فرع المستند للتدقيق: بلا حقل فرع مباشر، وفرعه فرع مشروعه
    # (يقرأه audit.services.document_branch).
    audit_branch_field = "billing__project__branch"

    class Meta:
        verbose_name = "إضافة/خصم مطبق على مستخلص"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["billing", "item"], name="uniq_contracting_adj_billing_item"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="contracting_adj_amount_nonneg"),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION else -self.amount

    @property
    def signed_tax(self):
        tax = (self.amount * self.tax_rate / Decimal("100")).quantize(Decimal("0.01"))
        return tax if self.kind == ContractingInvoiceAdjustmentItem.Kind.ADDITION else -tax
