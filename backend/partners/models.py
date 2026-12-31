"""نماذج الشركاء: العملاء والموردون مع الأرصدة الافتتاحية.

- شروط السداد (PaymentTerm): نقدي / آجل بعد N يومًا — تُحفظ على الشريك
  وتُورَّث للفاتورة الجديدة (تاريخ استحقاق = تاريخ الفاتورة + الأيام).
- خصم العميل: نسبة % أو مبلغ ثابت يُطبَّق تلقائيًا على فواتيره الجديدة
  (خصم الفاتورة)، ويمكن تجاوزه في كل فاتورة على حدة.
- حد الائتمان: حقل موجود منذ البداية، والفحص عند ترحيل البيع الآجل
  في retail/services.py::post_sales_invoice.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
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
    # الرقم القومي / رقم جواز السفر — عمود «ID» في شيت إقرار القيمة المضافة
    # الذي ترفعه مصلحة الضرائب (إلزامي لفاتورة المستهلك النهائي المحلي حتى
    # ٥٠٬٠٠٠ جم، وللمستهلك الأجنبي الطبيعي حتى ٥٬٠٠٠ جم). فارغ = لا يُكتب
    # في الملف، والبوابة ترد بالنقص إن كان لازمًا لهذه الفاتورة.
    national_id = models.CharField("الرقم القومي / رقم جواز السفر", max_length=32, blank=True)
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
    # دمج الطرف المكرر (ه١٤ — قرار أحمد ٢٩/١٢): المكرر لا يُحذف — يُقفل
    # ويُعلَّم «مدمج في» الطرف الأساسي، فتبقى مستنداته القديمة مفهومة ولا
    # يضيع أثر الدمج.
    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="merged_duplicates",
        verbose_name="مدمج في",
    )
    merged_at = models.DateTimeField("تاريخ الدمج", null=True, blank=True)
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
    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="merged_duplicates",
        verbose_name="مدمج في",
    )
    merged_at = models.DateTimeField("تاريخ الدمج", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مورّد"
        verbose_name_plural = "الموردون"
        ordering = ["name"]

    def __str__(self):
        return self.name


class PartnerContact(models.Model):
    """جهة اتصال إضافية على العميل أو المورد (هـ١٥).

    الشريك له جهة اتصال رئيسية واحدة (تُستخدم في الطباعة والمراسلة) وأي
    عدد من جهات الاتصال الأخرى (محاسب العميل، مسؤول المشتريات، فني…).
    العميل أو المورد واحد فقط لكل جهة اتصال — قيد قاعدة بيانات لا فحص
    واجهة، فلا تُنشأ جهة اتصال معلّقة بين طرفين.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="partner_contacts",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="contacts",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="المورد",
        related_name="contacts",
    )
    name = models.CharField("الاسم", max_length=255)
    job_title = models.CharField("المسمى الوظيفي", max_length=120, blank=True)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    mobile = models.CharField("المحمول", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    is_primary = models.BooleanField("جهة الاتصال الرئيسية", default=False)
    is_active = models.BooleanField("نشطة", default=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جهة اتصال شريك"
        verbose_name_plural = "جهات اتصال الشركاء"
        ordering = ["-is_primary", "name", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(customer__isnull=False, supplier__isnull=True)
                    | models.Q(customer__isnull=True, supplier__isnull=False)
                ),
                name="ck_partner_contact_one_owner",
            ),
            models.UniqueConstraint(
                fields=("customer",),
                condition=models.Q(is_primary=True),
                name="uq_partner_contact_primary_customer",
            ),
            models.UniqueConstraint(
                fields=("supplier",),
                condition=models.Q(is_primary=True),
                name="uq_partner_contact_primary_supplier",
            ),
        ]

    def clean(self):
        super().clean()
        owner_company = None
        if self.customer_id:
            owner_company = self.customer.company_id
        elif self.supplier_id:
            owner_company = self.supplier.company_id
        if owner_company is not None and self.company_id and owner_company != self.company_id:
            raise ValidationError({"company": "جهة الاتصال يجب أن تكون في شركة الطرف نفسه."})

    def __str__(self):
        return f"{self.name} — {self.phone or self.mobile or self.email}"
