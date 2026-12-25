"""قوالب الطباعة — اختيار شكل الورقة لكل نوع مستند قبل الطباعة.

ثلاثة قوالب حقيقية (لا لون فقط): كلاسيكي رسمي بترويسة وتذييل، عصري
بسيط، ومدمج كثيف الجداول. الاختيار محفوظ لكل شركة ولكل نوع مستند.

الطباعة نفسها تتم في المتصفح (window.print مع ورقة طباعة مخصصة) —
والـ PDF هو «حفظ كـ PDF» من نافذة الطباعة نفسها: لا مكتبة PDF
خادمية في المشروع، وإضافة واحدة (reportlab/weasyprint) كانت ستعني
محرك عرض ثانيًا يختلف عن معاينة المتصفح، فتختلف الورقة عما رآه
المستخدم. المعاينة والورقة المطبوعة مصدر واحد.
"""

from django.db import models

# أنواع المستندات القابلة للطباعة بقالب.
DOC_TYPES = [
    ("sales_invoice", "فاتورة مبيعات"),
    ("purchase_invoice", "فاتورة شراء"),
    # مستندات التشغيل: عرض سعر وأوامر بيع وشراء وأذون الاستلام والمردودات
    # والسندات والشيكات والمستخلصات وبوالص النقل — لكل منها قالب ورقة
    # مستقل يُحفظ للشركة مثل الفواتير.
    ("sales_quotation", "عرض سعر"),
    ("sales_order", "أمر بيع"),
    ("purchase_order", "أمر شراء"),
    ("goods_receipt", "إذن استلام"),
    ("sales_return", "مردود بيع"),
    ("purchase_return", "مردود شراء"),
    ("customer_receipt", "سند قبض"),
    ("supplier_payment", "سند صرف"),
    ("cheque", "شيك"),
    ("subcontractor_certificate", "مستخلص مقاول"),
    ("waybill", "بوليصة نقل"),
    ("owner_settlement", "تصفية صاحب عربية"),
    ("journal_entry", "قيد يومية"),
    ("payslip", "قسيمة راتب"),
    ("trial_balance", "ميزان المراجعة"),
    ("income_statement", "قائمة الدخل"),
    ("balance_sheet", "الميزانية العمومية"),
    ("general_ledger", "دفتر الأستاذ العام"),
    ("partner_statement", "كشف حساب شريك"),
    ("ar_aging", "أعمار الذمم المدينة"),
    ("ap_aging", "أعمار الذمم الدائنة"),
]

# القوالب المتاحة: مفتاح → (الاسم العربي، الوصف).
TEMPLATES = {
    "classic": (
        "كلاسيكي رسمي",
        "ترويسة كبيرة باسم الشركة وبياناتها، جدول بخطوط واضحة، "
        "كتلة إجماليات مؤطرة، وتذييل بتوقيعين (أُعدّت بواسطة / اعتمدها).",
    ),
    "modern": (
        "عصري بسيط",
        "ترويسة خفيفة بخط كبير، جدول بلا حدود عمودية، إجماليات بخط عريض، وتذييل قصير.",
    ),
    "compact": (
        "مدمج",
        "ترويسة في سطر واحد، جدول كثيف بخط أصغر، والإجماليات في سطر واحد — لطباعة أوراق طويلة في صفحات أقل.",
    ),
}

DEFAULT_TEMPLATE = "classic"


class PrintTemplateSetting(models.Model):
    """القالب الافتراضي لنوع مستند في شركة — سطر واحد لكل (شركة، نوع)."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="print_template_settings",
    )
    doc_type = models.CharField(
        "نوع المستند",
        max_length=32,
        choices=[(k, v) for k, v in DOC_TYPES],
    )
    template = models.CharField("القالب", max_length=16, default=DEFAULT_TEMPLATE)

    class Meta:
        verbose_name = "إعداد قالب طباعة"
        verbose_name_plural = "إعدادات قوالب الطباعة"
        unique_together = [("company", "doc_type")]

    def __str__(self):
        return f"{self.company.name} — {self.doc_type}: {self.template}"
