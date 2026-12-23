"""نماذج الشركاء: العملاء والموردون مع الأرصدة الافتتاحية.

- شروط السداد (PaymentTerm): نقدي / آجل بعد N يومًا — تُحفظ على الشريك
  وتُورَّث للفاتورة الجديدة (تاريخ استحقاق = تاريخ الفاتورة + الأيام).
- خصم العميل: نسبة % أو مبلغ ثابت يُطبَّق تلقائيًا على فواتيره الجديدة
  (خصم الفاتورة)، ويمكن تجاوزه في كل فاتورة على حدة.
- حد الائتمان: حقل موجود منذ البداية، والفحص عند ترحيل البيع الآجل
  في retail/services.py::post_sales_invoice.
"""

from decimal import Decimal

from django.db import models


class PaymentTerm(models.Model):
    """شرط سداد: عدد أيام الاستحقاق بعد تاريخ الفاتورة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="payment_terms",
    )
    name = models.CharField("الاسم", max_length=64)
    days = models.PositiveIntegerField("عدد الأيام", default=0)
    is_default = models.BooleanField("الافتراضي", default=False)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "شرط سداد"
        verbose_name_plural = "شروط السداد"
        ordering = ["days", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "is_default"),
                condition=models.Q(is_default=True),
                name="uq_payment_term_default_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.days} يوم)"


class Customer(models.Model):
    """عميل."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="customers",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    address = models.TextField("العنوان", blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    credit_limit = models.DecimalField("حد الائتمان", max_digits=15, decimal_places=2, default=Decimal("0"))
    opening_balance = models.DecimalField(
        "الرصيد الافتتاحي (مدين)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    # التاريخ الذي أدخله المستخدم للرصيد الافتتاحي (بند ٢٣): تاريخ القيد
    # وحده لا يميّز تاريخًا صريحًا من التاريخ الافتراضي (أول السنة المالية)،
    # فكان افتتاحي مؤرخ ١ يناير يُقرأ افتراضيًا ويُستبدل بتاريخ إنشاء الملف
    # فيسقط من تقرير الأعمار. NULL = لم يُدخَل تاريخ صريح.
    opening_date = models.DateField("تاريخ الرصيد الافتتاحي", null=True, blank=True)
    # خصم العميل — يُطبَّق تلقائيًا على فواتيره الجديدة: النسبة أولًا،
    # وإن كانت صفرًا يُستخدم المبلغ الثابت. صفر/صفر = بلا خصم.
    discount_percent = models.DecimalField("خصم العميل %", max_digits=5, decimal_places=2, default=Decimal("0"))
    discount_fixed = models.DecimalField(
        "خصم العميل (مبلغ ثابت)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    payment_term = models.ForeignKey(
        PaymentTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="شرط السداد",
        related_name="customers",
    )
    # مهلة سداد خاصة بالعميل بالأيام: تسبق شرط السداد والافتراضي العام.
    payment_terms_days = models.PositiveIntegerField("مهلة السداد (أيام)", null=True, blank=True)
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة أسعار البيع",
        related_name="customers",
    )
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عميل"
        verbose_name_plural = "العملاء"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(discount_percent__gte=0) & models.Q(discount_percent__lte=100),
                name="ck_customer_discount_percent_range",
            ),
            models.CheckConstraint(
                condition=models.Q(discount_fixed__gte=0),
                name="ck_customer_discount_fixed_nonnegative",
            ),
        ]

    def __str__(self):
        return self.name


class Supplier(models.Model):
    """مورّد."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="suppliers",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    address = models.TextField("العنوان", blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    opening_balance = models.DecimalField(
        "الرصيد الافتتاحي (دائن)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    # تاريخ الرصيد الافتتاحي الصريح — نفس قاعدة العميل (بند ٢٣).
    opening_date = models.DateField("تاريخ الرصيد الافتتاحي", null=True, blank=True)
    payment_term = models.ForeignKey(
        PaymentTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="شرط السداد",
        related_name="suppliers",
    )
    # مهلة سداد خاصة بالمورّد بالأيام: تسبق شرط السداد والافتراضي العام.
    payment_terms_days = models.PositiveIntegerField("مهلة السداد (أيام)", null=True, blank=True)
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة أسعار الشراء",
        related_name="suppliers",
    )
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مورّد"
        verbose_name_plural = "الموردون"
        ordering = ["name"]

    def __str__(self):
        return self.name
