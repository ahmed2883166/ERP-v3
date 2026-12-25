"""نماذج العملات الأجنبية: أسعار الصرف اليدوية حسب التاريخ.

السعر = وحدات العملة الأساسية لكل وحدة من العملة الأجنبية
(مثلًا USD = 48.50 جنيه). الأسعار تُدخل يدويًا من الإدارة —
لا يوجد مصدر أسعار حي في النظام.
"""

from django.conf import settings
from django.db import models


class ExchangeRate(models.Model):
    """سعر صرف عملة أجنبية مقابل عملة الشركة الأساسية، سارٍ من تاريخه."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="exchange_rates",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة",
        related_name="exchange_rates",
    )
    rate_date = models.DateField("ساري من تاريخ")
    rate = models.DecimalField(
        "سعر الصرف",
        max_digits=14,
        decimal_places=6,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أدخله",
    )
    created_at = models.DateTimeField("تاريخ الإدخال", auto_now_add=True)

    class Meta:
        verbose_name = "سعر صرف"
        verbose_name_plural = "أسعار الصرف"
        unique_together = [("company", "currency", "rate_date")]
        ordering = ["company", "currency", "-rate_date"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gt=0),
                name="ck_exchange_rate_positive",
            ),
        ]

    def __str__(self):
        return f"{self.currency.code} = {self.rate} في {self.rate_date}"


class FxInvoiceRevaluation(models.Model):
    """إعادة تقييم عملة لكل فاتورة مفتوحة (ذمم مدينة/دائنة).

    كل صف = تشغيل واحد لفاتورة واحدة بقيدها الخاص القابل للعكس.
    difference موقَّعة في الاتجاه الطبيعي للحساب: زيادة قيمة الذمة
    المدينة (1100) أو زيادة الالتزام (2000) كلاهما موجب؛ أثر الربح/
    الخسارة يُشتق من نوع الفاتورة (بيع: موجب ربح 4710، شراء: موجب
    خسارة 5710). cumulative_difference = مجموع الفروق المرحّلة غير
    المعكوسة للفاتورة حتى هذا الصف — به يُمنع احتساب الفرق مرتين
    عند إعادة التشغيل بالسعر نفسه (الفرق يصبح صفرًا فلا صف ولا قيد).
    """

    class InvoiceKind(models.TextChoices):
        SALES = "SALES", "فاتورة بيع (ذمم مدينة 1100)"
        PURCHASE = "PURCHASE", "فاتورة شراء (ذمم دائنة 2000)"
        # ذمة مورد شحنة استيراد مستلمة (FT-2): ليست فاتورة شراء،
        # فكانت خارج إعادة التقييم كلها ويظهر فرقها عند السداد في
        # سنة تالية. تُعامل كالتزام شراء على 2000.
        SHIPMENT = "SHIPMENT", "شحنة استيراد (ذمم دائنة 2000)"

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="fx_invoice_revaluations",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة",
        related_name="fx_invoice_revaluations",
    )
    invoice_kind = models.CharField("نوع الفاتورة", max_length=8, choices=InvoiceKind.choices)
    sales_invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فاتورة البيع",
        related_name="fx_revaluations",
    )
    purchase_invoice = models.ForeignKey(
        "purchasing.PurchaseInvoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فاتورة الشراء",
        related_name="fx_revaluations",
    )
    shipment = models.ForeignKey(
        "foreigntrade.Shipment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="شحنة الاستيراد",
        related_name="fx_revaluations",
    )
    as_of_date = models.DateField("تاريخ إعادة التقييم")
    rate = models.DecimalField("سعر الصرف الحالي", max_digits=14, decimal_places=6)
    remaining_fc = models.DecimalField("المتبقي بالعملة الأجنبية", max_digits=15, decimal_places=2)
    carrying_base_before = models.DecimalField("القيمة الدفترية قبل (أساسي)", max_digits=15, decimal_places=2)
    target_base = models.DecimalField("القيمة المستهدفة (أساسي)", max_digits=15, decimal_places=2)
    difference = models.DecimalField("الفرق المرحّل", max_digits=15, decimal_places=2)
    cumulative_difference = models.DecimalField("الفرق التراكمي بعد هذا التشغيل", max_digits=15, decimal_places=2)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الفرق",
        related_name="fx_invoice_revaluations",
    )
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="fx_invoice_revaluation_reversals",
    )
    status = models.CharField("الحالة", max_length=8, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="رحّلها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إعادة تقييم عملة لفاتورة"
        verbose_name_plural = "إعادة تقييم عملة للفواتير"
        ordering = ["-as_of_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        invoice_kind="SALES",
                        sales_invoice__isnull=False,
                        purchase_invoice__isnull=True,
                        shipment__isnull=True,
                    )
                    | models.Q(
                        invoice_kind="PURCHASE",
                        purchase_invoice__isnull=False,
                        sales_invoice__isnull=True,
                        shipment__isnull=True,
                    )
                    | models.Q(
                        invoice_kind="SHIPMENT",
                        shipment__isnull=False,
                        sales_invoice__isnull=True,
                        purchase_invoice__isnull=True,
                    )
                ),
                name="ck_fx_invoice_reval_one_invoice",
            ),
            models.CheckConstraint(
                condition=~models.Q(difference=0),
                name="ck_fx_invoice_reval_nonzero",
            ),
            # حماية أخيرة ضد الازدواج: صف مرحّل واحد لكل فاتورة في
            # تاريخ إعادة التقييم نفسه (المعكوس يحرّر الموضع فتصح
            # إعادة التشغيل بعد العكس). القفل في الخدمة يسلّسل
            # التشغيلات، وهذا القيد يمنع أي مسار آخر من التكرار.
            models.UniqueConstraint(
                fields=["sales_invoice", "as_of_date"],
                condition=models.Q(status="POSTED", sales_invoice__isnull=False),
                name="uq_fx_reval_sales_invoice_date_posted",
            ),
            models.UniqueConstraint(
                fields=["purchase_invoice", "as_of_date"],
                condition=models.Q(status="POSTED", purchase_invoice__isnull=False),
                name="uq_fx_reval_purchase_invoice_date_posted",
            ),
            models.UniqueConstraint(
                fields=["shipment", "as_of_date"],
                condition=models.Q(status="POSTED", shipment__isnull=False),
                name="uq_fx_reval_shipment_date_posted",
            ),
        ]

    def __str__(self):
        if self.shipment_id:
            return f"إعادة تقييم شحنة {self.shipment.display_number}: {self.difference} في {self.as_of_date}"
        inv = self.sales_invoice or self.purchase_invoice
        return f"إعادة تقييم {inv.number if inv else '?'}: {self.difference} في {self.as_of_date}"
