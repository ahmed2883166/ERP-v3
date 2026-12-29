"""نماذج الضرائب: نسب خصم المنبع وإقرارات القيمة المضافة.

- خصم المنبع: نسبة على فاتورة الشراء (تُخصم من المستحق للمورّد)،
  ونسبة على فاتورة البيع الآجل (يخصمها العميل منا).
- إقرار القيمة المضافة: نموذج عن فترة، يُملأ تلقائيًا من الفواتير
  المرحّلة، ويُراجَع ويُعدَّل قبل التقديم، ثم تُسوَّى نتيجته بقيد.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models


class WithholdingTaxRate(models.Model):
    """نسبة خصم منبع معرَّفة للشركة (قابلة للتعديل والإضافة)."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="wht_rates",
    )
    name = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "نسبة خصم منبع"
        verbose_name_plural = "نسب خصم المنبع"
        unique_together = [("company", "name")]
        ordering = ["rate", "name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100),
                name="ck_wht_rate_range",
            ),
        ]

    def __str__(self):
        return f"{self.name} — {self.rate}%"


class TaxCode(models.Model):
    """كود ضريبي معرَّف للشركة: معدل + سريان + فئة + قابلية استرداد.

    سطور الفواتير تشير للكود بدل نسبة حرة؛ تغيير سعر ضريبة = تعديل
    الكود (أو إيقافه وإنشاء كود جديد بسريان جديد)، لا تدوير على
    السطور. النسبة المخزنة على كل سطر تظل مصدر الحقيقة لحساب الضريبة
    والتقارير — الكود مرجع وتنظيم، لا بديل عنها.
    """

    class Category(models.TextChoices):
        GENERAL = "GENERAL", "قيمة مضافة عامة"
        ZERO_RATED = "ZERO_RATED", "خاضعة بسعر صفر (تصدير)"
        EXEMPT = "EXEMPT", "معفاة"
        SCHEDULE = "SCHEDULE", "ضريبة جدول"
        OTHER = "OTHER", "أخرى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="tax_codes",
    )
    code = models.CharField("الكود", max_length=32)
    name = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    category = models.CharField(
        "الفئة",
        max_length=16,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    # ضريبة المدخلات بهذا الكود قابلة للخصم/الاسترداد في الإقرار
    # (مثال: 14% العامة والتصدير بصفر نعم؛ المعفاة وضريبة الجدول لا).
    is_recoverable = models.BooleanField("ضريبة مدخلات قابلة للاسترداد", default=True)
    valid_from = models.DateField("سارٍ من", null=True, blank=True)
    valid_to = models.DateField("سارٍ حتى", null=True, blank=True)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "كود ضريبي"
        verbose_name_plural = "أكواد ضريبية"
        unique_together = [("company", "code")]
        ordering = ["rate", "code"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100),
                name="ck_tax_code_rate_range",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True)
                | models.Q(valid_from__isnull=True)
                | models.Q(valid_to__gte=models.F("valid_from")),
                name="ck_tax_code_valid_range",
            ),
        ]

    def __str__(self):
        return f"{self.code} — {self.name} ({self.rate}%)"

    def is_effective_on(self, day) -> bool:
        """هل الكود سارٍ في تاريخ معين (فارغ = مفتوح الطرف)؟"""
        if not self.is_active:
            return False
        if self.valid_from is not None and day < self.valid_from:
            return False
        if self.valid_to is not None and day > self.valid_to:
            return False
        return True

    def effectiveness_error(self, day) -> str | None:
        """سبب عدم سريان الكود في تاريخ معين، أو None إن كان ساريًا."""
        if not self.is_active:
            return f"الكود الضريبي {self.code} غير نشط."
        if self.valid_from is not None and day < self.valid_from:
            return f"الكود الضريبي {self.code} لا يسري قبل {self.valid_from}."
        if self.valid_to is not None and day > self.valid_to:
            return f"الكود الضريبي {self.code} انتهى سريانه في {self.valid_to}."
        return None


# أكواد الضريبة القياسية ونسب خصم المنبع انتقلت إلى حزمة البلد
# (`countries.PackTaxCode` / `countries.PackWhtRate`)، ويُبذر بها
# `tax.services.seed_tax_codes` و`seed_wht_rates`. لا تُكتب هنا مرة أخرى.


class VatReturn(models.Model):
    """إقرار قيمة مضافة عن فترة شهرية (مفتاح الفترة YYYY-MM)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"
        # مشتق لا مُدخل يدوي: يصير SETTLED حين يساوي مجموع الدفعات صافي
        # الإقرار، ويرجع SUBMITTED لو أُلغيت دفعة. لا يُضبط من الواجهة.
        SETTLED = "SETTLED", "مسدد"
        # إقرار مقدَّم لم يُسدد نقدًا لأن رصيد 2100 صفر أو دائن: الضريبة
        # أُلغيت بقيد عكس مستندها. الإقفال إجراء صريح يقرره المحاسب بسبب
        # مكتوب — لا يقع تلقائيًا أبدًا.
        OFFSET = "OFFSET", "مسوّى مقابل رصيد دائن"
        # رصيد دائن استُرد نقدًا بالكامل: حركة قبض على الخزينة مقابل 2100.
        # مشتق من صفوف الاسترداد مثل SETTLED، لا يُضبط يدويًا.
        REFUND = "REFUND", "مسترد (رصيد دائن)"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vat_returns",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    # أرقام الإقرار (بالعملة الأساسية) — تُملأ تلقائيًا عند الإنشاء.
    # الرصيد الافتتاحي: رصيد 2100 قبل أول يوم في الفترة (موجب = دائن لنا
    # علينا يُرحّل من شهور سابقة، سالب = مدين لنا). الرصيد الدائن آخر شهر
    # لا يُسترد تلقائيًا؛ يبقى في 2100 فيدخل افتتاحيًا في إقرار الشهر التالي.
    opening_balance = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    output_tax = models.DecimalField("ضريبة المخرجات", max_digits=15, decimal_places=2, default=Decimal("0"))
    input_tax = models.DecimalField("ضريبة المدخلات", max_digits=15, decimal_places=2, default=Decimal("0"))
    # حركات 2100 داخل الفترة التي لا تفسّرها الفواتير ولا قيود الإقرار
    # (قيود يدوية: تسويات ضريبية). تُحسب من الدفتر وقت التقديم فتصفّر
    # التسويةُ الحسابَ كاملًا، ويظهر مصدرها صريحًا في الإقرار.
    other_movements = models.DecimalField(
        "حركات أخرى على 2100 داخل الفترة", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    # تسوية يدوية موجبة/سالبة مع سبب — تُسجَّل في سجل التدقيق عند التقديم.
    adjustment = models.DecimalField("تسوية", max_digits=15, decimal_places=2, default=Decimal("0"))
    adjustment_reason = models.CharField("سبب التسوية", max_length=300, blank=True)
    net_payable = models.DecimalField(
        "الصافي المستحق (موجب = مستحق، سالب = رصيد دائن يُرحّل)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    settlement_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد التسوية",
        related_name="vat_return_settlement",
    )
    # إقفال مقابل رصيد دائن (بلا حركة نقدية): مَن قرره ومتى ولماذا.
    offset_reason = models.CharField("سبب الإقفال مقابل الرصيد الدائن", max_length=300, blank=True)
    offset_settled_at = models.DateTimeField("وقت الإقفال مقابل الرصيد الدائن", null=True, blank=True)
    offset_settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أقفل الإقرار مقابل الرصيد الدائن",
        related_name="offset_settled_vat_returns",
    )
    filed_record = models.OneToOneField(
        "alerts.TaxFilingRecord",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجل التقديم",
        related_name="vat_return",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قدّمه",
        related_name="submitted_vat_returns",
    )
    submitted_at = models.DateTimeField("وقت التقديم", null=True, blank=True)
    # المسدَّد فعليًا على الإقرار: مجموع دفعاته الحيّة (غير الملغاة).
    # مخزَّن لا محسوب في كل قراءة لأن الحالة («مسدد جزئيًا/مسدد»)
    # تُقرأ في القوائم والتقارير كثيرًا، ويُعاد حسابه من الدفعات عند
    # كل سداد أو إلغاء سداد فلا ينفصل عن مصدره.
    paid_amount = models.DecimalField("المسدَّد", max_digits=15, decimal_places=2, default=Decimal("0"))
    # لحظة تمام السداد (المتبقي صفر) — بها يُقفل الإقرار ماليًا.
    settled_at = models.DateTimeField("وقت تمام السداد", null=True, blank=True)
    # A2: لقطة تفصيلة الأكواد لحظة التقديم (الكود/النسبة/المبلغ/
    # الفئة/قابلية الاسترداد) — قراءة الإقرار المقدَّم منها لا من
    # بطاقة الكود الحالية، فلا يتغير بأثر رجعي عند تعديل الكود.
    code_breakdown_snapshot = models.JSONField("لقطة تفصيلة الأكواد عند التقديم", default=dict, blank=True)
    # غرامة التأخير (هـ١٢): تُقيَّم لحظة التقديم مقابل تاريخ الاستحقاق في
    # التقويم الضريبي. الصفر = لا تأخير أو لا سياسة مضبوطة للشركة.
    late_days = models.PositiveIntegerField("أيام التأخير في التقديم", default=0)
    late_penalty = models.DecimalField("غرامة تأخير التقديم", max_digits=15, decimal_places=2, default=Decimal("0"))
    penalty_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد غرامة التأخير",
        related_name="vat_return_penalty",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقرار قيمة مضافة"
        verbose_name_plural = "إقرارات القيمة المضافة"
        unique_together = [("company", "period_key")]
        ordering = ["-period_end"]

    def __str__(self):
        return f"إقرار {self.period_key} — {self.company.name} ({self.get_status_display()})"

    @property
    def remaining_amount(self) -> Decimal:
        """المتبقي غير المسدَّد من الإقرار (صفر إن لم يبقَ أو كان رصيدًا دائنًا)."""
        remaining = (self.net_payable or Decimal("0")) - (self.paid_amount or Decimal("0"))
        return remaining if remaining > 0 else Decimal("0")

    @property
    def payment_status(self) -> str:
        """حالة السداد: بلا مستحق / غير مسدد / مسدد جزئيًا / مسدد بالكامل."""
        if self.status == self.Status.DRAFT:
            return "DRAFT"
        if self.status == self.Status.OFFSET:
            return "OFFSET"
        if self.status == self.Status.REFUND:
            return "REFUND"
        net = self.net_payable or Decimal("0")
        if net <= 0:
            return "NONE"
        paid = self.paid_amount or Decimal("0")
        if paid <= 0:
            return "UNPAID"
        if paid < net:
            return "PARTIAL"
        return "PAID"


class VatReturnPayment(models.Model):
    """دفعة على إقرار قيمة مضافة — جزئية أو كاملة.

    الدفعة تُنسب للإقرار الذي دُفعت عنه صراحةً، لا لأقدم رصيد مستحق
    (FIFO): المصلحة تقيّد السداد على الإقرار بصيغة فترته، ونسبُ دفعة
    دُفعت عن شهر إلى شهر آخر يترك الشهر المقصود «غير مسدد» في الدفاتر
    ويُخفي مستحقًا قائمًا عليه. والزيادة على المتبقي مرفوضة لا تُرحّل
    رصيدًا لشهر آخر بلا قرار صريح من المحاسب.

    الإلغاء لا يحذف الصف: يُعكس قيده ويُوسم ملغى بالسبب ومَن ألغاه،
    فيبقى أثر الدفعة في السجل والتدقيق.
    """

    vat_return = models.ForeignKey(
        VatReturn,
        on_delete=models.PROTECT,
        verbose_name="الإقرار",
        related_name="payments",
    )
    # موجب = سداد نقدي، سالب = استرداد رصيد دائن من نفس الإقرار.
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    payment_date = models.DateField("تاريخ السداد الفعلي")
    # فارغ في صف المقاصة: إقفال مقابل رصيد دائن بلا حركة خزينة، لكنه
    # «سُدّد» في السجل فيجب أن يظهر فيه.
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="vat_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="vat_payment",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد إلغاء الدفعة",
        related_name="vat_payment_reversal",
    )
    cancelled_at = models.DateTimeField("وقت الإلغاء", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="ألغاها",
        related_name="cancelled_vat_payments",
    )
    cancel_reason = models.CharField("سبب الإلغاء", max_length=300, blank=True)
    note = models.CharField("ملاحظة", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="vat_payments_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة إقرار قيمة مضافة"
        verbose_name_plural = "دفعات إقرارات القيمة المضافة"
        ordering = ["payment_date", "pk"]
        # لا قيد «المبلغ موجب»: صف الدفعة صار يحمل **الحركة النقدية الموقعة**
        # على الإقرار — موجب سداد، سالب استرداد رصيد دائن. الاسترداد كان
        # يُرحّل قيدًا في الخزينة بلا صف في السجل، فيبقى الدين موثّقًا في
        # تعليق كود لا في البيانات. القيد يُسقط بهجرة 0012.
        constraints = []

    def __str__(self):
        return f"دفعة {self.amount} — إقرار {self.vat_return.period_key}"

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None


class VatReturnRefund(models.Model):
    """استرداد رصيد دائن لإقرار قيمة مضافة — حركة قبض على الخزينة مقابل 2100.

    الرصيد الدائن لا يُسترد تلقائيًا: يُرحّل افتتاحيًا إلى إقرار الشهر
    التالي حتى يُستهلك، والاسترداد النقدي إجراء صريح. بلا هذا الصف كان
    الإقرار يبقى «مقدَّمًا» بعد رد النقد بلا مبلغ ولا تاريخ ولا أثر، فلا
    يُعرف من الدفاتر أُعيد النقد أم لا. الصف يبقى بعد إلغائه (موسومًا)
    مثل دفعات السداد، ولا يُحذف.
    """

    vat_return = models.ForeignKey(
        VatReturn,
        on_delete=models.PROTECT,
        verbose_name="الإقرار",
        related_name="refunds",
    )
    amount = models.DecimalField("المبلغ المسترد", max_digits=15, decimal_places=2)
    refund_date = models.DateField("تاريخ الاسترداد الفعلي")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="vat_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="vat_refund",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد إلغاء الاسترداد",
        related_name="vat_refund_reversal",
    )
    cancelled_at = models.DateTimeField("وقت الإلغاء", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="ألغاه",
        related_name="cancelled_vat_refunds",
    )
    cancel_reason = models.CharField("سبب الإلغاء", max_length=300, blank=True)
    note = models.CharField("ملاحظة", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="vat_refunds_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استرداد رصيد دائن لإقرار قيمة مضافة"
        verbose_name_plural = "استردادات أرصدة إقرارات القيمة المضافة"
        ordering = ["refund_date", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="ck_vat_refund_amount_positive",
            ),
        ]

    def __str__(self):
        return f"استرداد {self.amount} — إقرار {self.vat_return.period_key}"

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None


class WhtSettlement(models.Model):
    """مستند تسوية خصم المنبع: ربط المخصوم في الدفتر (2130) بالإقرار المدفوع.

    الخصم يُسجَّل على فواتير الشراء المرحّلة (دائن 2130)، ويبقى في الحساب
    حتى يُورَّد للمصلحة. المستند يجمّد صورة الفترة — مَن خُصم منه، وأي
    فواتير وبأي تواريخ، وبأي مبالغ — ثم يسجّل السداد الفعلي على 2130،
    فيبقى الفرق بين الدفتر والمستند ظاهرًا لا مخفيًا.

    الفترة شهرية (مفتاح YYYY-MM)، ومستند الفترة واحد لكل شركة: تكراره
    كان يسمح بتسوية الخصم نفسه مرتين.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة (لم يُسدد)"
        PARTIAL = "PARTIAL", "مسدد جزئيًا"
        PAID = "PAID", "مسدد بالكامل"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="wht_settlements",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    # إجمالي المخصوم في الفترة (لقطة وقت الإنشاء) والمسدَّد منه.
    total_withheld = models.DecimalField("إجمالي المخصوم", max_digits=15, decimal_places=2, default=Decimal("0"))
    paid_amount = models.DecimalField("المسدَّد", max_digits=15, decimal_places=2, default=Decimal("0"))
    # رصيد 2130 في الدفتر لحظة إنشاء المستند — الفرق عنه هو ما لم يُورَّد بعد.
    ledger_balance = models.DecimalField("رصيد 2130 عند الإنشاء", max_digits=15, decimal_places=2, default=Decimal("0"))
    notes = models.CharField("ملاحظات", max_length=300, blank=True)
    settled_at = models.DateTimeField("وقت تمام السداد", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="wht_settlements_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تسوية خصم منبع"
        verbose_name_plural = "تسويات خصم المنبع"
        unique_together = [("company", "period_key")]
        ordering = ["-period_end"]

    def __str__(self):
        return f"تسوية خصم منبع {self.period_key} — {self.company.name} ({self.get_status_display()})"

    @property
    def remaining_amount(self) -> Decimal:
        remaining = (self.total_withheld or Decimal("0")) - (self.paid_amount or Decimal("0"))
        return remaining if remaining > 0 else Decimal("0")


class WhtSettlementLine(models.Model):
    """سطر في تسوية خصم المنبع: مورّد واحد وما خُصم منه في الفترة.

    ``documents`` لقطة الفواتير (رقم/تاريخ/أساس/مخصوم) وقت الإنشاء —
    المستند يُقرأ بعد شهور كما كان، لا كما صارت الفواتير.
    """

    settlement = models.ForeignKey(
        WhtSettlement,
        on_delete=models.CASCADE,
        verbose_name="التسوية",
        related_name="lines",
    )
    # الطرف قد يكون مقاول باطن لا مورّد فاتورة شراء: صف الشهادة في تقرير
    # خصم المنبع يأتي بلا supplier_id، والعمود غير القابل للفراغ كان يُسقط
    # مستند التسوية كله بـ IntegrityError. فالمورّد اختياري هنا، والاسم
    # المحفوظ هو ما يُعرض، ويُربط المورّد حين يكون للمقاول مورّد مرتبط.
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="wht_settlement_lines",
    )
    supplier_name = models.CharField("اسم الطرف", max_length=255)
    invoices_count = models.IntegerField("عدد الفواتير", default=0)
    base_amount = models.DecimalField("الصافي قبل الضريبة", max_digits=15, decimal_places=2, default=Decimal("0"))
    wht_amount = models.DecimalField("المخصوم", max_digits=15, decimal_places=2, default=Decimal("0"))
    documents = models.JSONField("لقطة الفواتير", default=list, blank=True)

    class Meta:
        verbose_name = "سطر تسوية خصم منبع"
        verbose_name_plural = "سطور تسويات خصم المنبع"
        ordering = ["supplier_name", "pk"]


class WhtSettlementPayment(models.Model):
    """دفعة على مستند تسوية خصم المنبع: مدين 2130 / دائن الخزينة.

    الدفعة تُلغى ولا تُحذف: قيدها يُعكس بقيد عكسي، والصف يبقى موسومًا
    بالسبب ومَن ألغاه وقيد الإلغاء، فيبقى أثر السداد في السجل والتدقيق،
    ويعود المتبقي على المستند بقدر ما أُلغي.
    """

    settlement = models.ForeignKey(
        WhtSettlement,
        on_delete=models.PROTECT,
        verbose_name="التسوية",
        related_name="payments",
    )
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    payment_date = models.DateField("تاريخ السداد الفعلي")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="wht_settlement_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="wht_settlement_payment",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد إلغاء الدفعة",
        related_name="wht_settlement_payment_reversal",
    )
    cancelled_at = models.DateTimeField("وقت الإلغاء", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="ألغاها",
        related_name="cancelled_wht_settlement_payments",
    )
    cancel_reason = models.CharField("سبب الإلغاء", max_length=300, blank=True)
    note = models.CharField("ملاحظة", max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="wht_settlement_payments_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة تسوية خصم منبع"
        verbose_name_plural = "دفعات تسويات خصم المنبع"
        ordering = ["payment_date", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="ck_wht_settlement_payment_amount_positive",
            ),
        ]

    def __str__(self):
        return f"دفعة {self.amount} — تسوية {self.settlement.period_key}"

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None


class VatFilingPenaltyPolicy(models.Model):
    """سياسة غرامة تأخير تقديم إقرار القيمة المضافة — لكل شركة.

    النسب والمبالغ تُضبط من الشاشة لا تُثبَّت في الكود: قانون الضرائب
    يتغير، والبرنامج يحسب بالقيم المضبوطة وقت التقديم. القيمة الافتراضية
    صفر (بلا غرامة) حتى يضبط المحاسب أرقام القانون السارية.

    الحسابان ربط صريح: غيابهما لا يمنع تقديم إقرار في موعده، ويمنع فقط
    تقييد غرامة مستحقة برسالة تسمّي الناقص — بلا إنشاء صامت في الشجرة.
    """

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vat_filing_penalty_policy",
    )
    fixed_amount = models.DecimalField("غرامة ثابتة", max_digits=15, decimal_places=2, default=Decimal("0"))
    percent_per_month = models.DecimalField(
        "نسبة من الضريبة لكل شهر تأخير %", max_digits=6, decimal_places=3, default=Decimal("0")
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف غرامات التأخير",
        related_name="+",
    )
    payable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب غرامات مستحقة للمصلحة",
        related_name="+",
    )

    class Meta:
        verbose_name = "سياسة غرامة تأخير الإقرار"
        verbose_name_plural = "سياسات غرامة تأخير الإقرار"

    def __str__(self):
        return f"غرامة تأخير الإقرار — {self.company_id}"


class VatReturnAmendment(models.Model):
    """إقرار قيمة مضافة معدّل (تصحيحي) لفترة سبق تقديمها — هـ١٣.

    لا يعدّل الإقرار الأصلي ولا يمسّه: يسجّل الرقم الصحيح للفترة ويقيّد
    **الفرق وحده** بينه وبين آخر رقم أُعلن (الأصلي أو آخر تعديل له).
    لذلك تصحيحان متتاليان بنفس الرقم لا يضاعفان الأثر: الثاني فرقه صفر
    فلا يُقيَّد. الفرق الموجب (ضريبة إضافية) دائن ٢١٠٠ / مدين حساب فرق
    الإقرار، والفرق السالب عكس ذلك.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مقيَّد"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vat_return_amendments",
    )
    original = models.ForeignKey(
        VatReturn,
        on_delete=models.PROTECT,
        verbose_name="الإقرار الأصلي",
        related_name="amendments",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    reason = models.CharField("سبب التعديل", max_length=300)
    declared_net_payable = models.DecimalField(
        "الصافي المُعلن قبل التعديل", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    corrected_net_payable = models.DecimalField("الصافي الصحيح", max_digits=15, decimal_places=2, default=Decimal("0"))
    difference = models.DecimalField("الفرق المقيَّد", max_digits=15, decimal_places=2, default=Decimal("0"))
    difference_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب فرق الإقرار",
        related_name="+",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الفرق",
        related_name="+",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="+",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقرار قيمة مضافة معدّل"
        verbose_name_plural = "إقرارات القيمة المضافة المعدّلة"
        ordering = ["-id"]

    def __str__(self):
        return f"تعديل {self.period_key} — فرق {self.difference}"
