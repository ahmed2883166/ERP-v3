"""نماذج الشركاء: العملاء والموردون مع الأرصدة الافتتاحية.

- شروط السداد (PaymentTerm): نقدي / آجل بعد N يومًا — تُحفظ على الشريك
  وتُورَّث للفاتورة الجديدة (تاريخ استحقاق = تاريخ الفاتورة + الأيام).
- خصم العميل: نسبة % أو مبلغ ثابت يُطبَّق تلقائيًا على فواتيره الجديدة
  (خصم الفاتورة)، ويمكن تجاوزه في كل فاتورة على حدة.
- حد الائتمان: حقل موجود منذ البداية، والفحص عند ترحيل البيع الآجل
  في retail/services.py::post_sales_invoice.
"""

from decimal import Decimal

from django.db import models, transaction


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

    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="merged_from",
        verbose_name="دُمج في",
    )
    merged_reason = models.CharField("سبب الإغلاق بالدمج", max_length=255, blank=True)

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

    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="merged_from",
        verbose_name="دُمج في",
    )
    merged_reason = models.CharField("سبب الإغلاق بالدمج", max_length=255, blank=True)

    def __str__(self):
        return self.name


class PartnerContact(models.Model):
    """جهة اتصال لعميل أو مورّد (ه١٥ — ٢٧ ديسمبر ٢٠٢٦).

    الشريك كان له اسم وتليفون وبريد واحد فقط، والشركة تتعامل مع أكثر من
    شخص عنده (المشتريات، الحسابات، الاستلام). هنا جهات متعددة لكل شريك
    مع **جهة أساسية واحدة** تظهر على الفاتورة/الكشف.

    الحقول القديمة على الشريك (`phone`/`email`) باقية كما هي ولا تُمسّ:
    جهة الاتصال الأساسية إضافة لا بديل، فالشاشات والتقارير القديمة
    تعمل بلا تغيير.

    الجهة تخص عميلًا أو مورّدًا — لا الاثنين (`ck_partner_contact_one_side`)
    — والفريد الجزئي يضمن أساسية واحدة لكل شريك.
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
        verbose_name="المورّد",
        related_name="contacts",
    )
    name = models.CharField("الاسم", max_length=255)
    job_title = models.CharField("الوظيفة", max_length=120, blank=True)
    phone = models.CharField("التليفون", max_length=32, blank=True)
    mobile = models.CharField("الموبايل", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    is_primary = models.BooleanField("جهة الاتصال الأساسية", default=False)
    is_active = models.BooleanField("نشطة", default=True)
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
                name="ck_partner_contact_one_side",
            ),
            models.UniqueConstraint(
                fields=["customer"],
                condition=models.Q(is_primary=True),
                name="uq_partner_contact_primary_customer",
            ),
            models.UniqueConstraint(
                fields=["supplier"],
                condition=models.Q(is_primary=True),
                name="uq_partner_contact_primary_supplier",
            ),
        ]

    def __str__(self):
        return f"{self.name} — {self.job_title}" if self.job_title else self.name

    def save(self, *args, **kwargs):
        """أساسية واحدة لكل شريك: تعيين جهة أساسية يخفض غيرها تلقائيًا."""
        if self.customer_id is not None and self.supplier_id is not None:
            raise ValueError("جهة الاتصال تخص عميلًا أو مورّدًا — لا الاثنين.")
        if self.customer_id is None and self.supplier_id is None:
            raise ValueError("جهة الاتصال تحتاج عميلًا أو مورّدًا.")
        if self.company_id is None:
            owner = self.customer or self.supplier
            if owner is not None:
                self.company_id = owner.company_id
        with transaction.atomic():
            if self.is_primary:
                siblings = PartnerContact.objects.filter(
                    company_id=self.company_id,
                    is_primary=True,
                ).exclude(pk=self.pk)
                if self.customer_id is not None:
                    siblings = siblings.filter(customer_id=self.customer_id)
                else:
                    siblings = siblings.filter(supplier_id=self.supplier_id)
                siblings.update(is_primary=False)
            super().save(*args, **kwargs)


class PartnerMergeLog(models.Model):
    """سجل دمج شريكين — يسمح بالعكس بالمعرّفات المنقولة (ه١٤).

    الدمج بيحوّل كل مستندات المصدر للهدف ويقفل المصدر. السجل بيحفظ
    المعرّفات نفسها مش الأعداد، فالعكس بيرجّعها لمكانها بدقة، ومعاه قيد
    فرق الرصيد لو كان فيه فرق.
    """

    class Side(models.TextChoices):
        CUSTOMER = "customer", "عميل"
        SUPPLIER = "supplier", "مورّد"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, related_name="partner_merge_logs", verbose_name="الشركة"
    )
    side = models.CharField("النوع", max_length=16, choices=Side.choices)
    source_id = models.BigIntegerField("معرّف المصدر")
    source_name = models.CharField("اسم المصدر", max_length=255)
    target_id = models.BigIntegerField("معرّف الهدف")
    target_name = models.CharField("اسم الهدف", max_length=255)
    reason = models.CharField("السبب", max_length=255, blank=True)
    preview_token = models.CharField("بصمة المعاينة", max_length=64, blank=True)
    balance_before = models.DecimalField("رصيد المصدر قبل", max_digits=15, decimal_places=2, default=Decimal("0"))
    balance_after = models.DecimalField("رصيد المصدر بعد", max_digits=15, decimal_places=2, default=Decimal("0"))
    variance_amount = models.DecimalField("قيد فرق الرصيد", max_digits=15, decimal_places=2, default=Decimal("0"))
    opening_moved = models.DecimalField(
        "الرصيد الافتتاحي المنقول", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    moved = models.JSONField("المعرّفات المنقولة", default=list, blank=True)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="قيد فرق الرصيد",
    )
    created_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="نُفّذ بواسطة"
    )
    created_at = models.DateTimeField("تاريخ التنفيذ", auto_now_add=True)
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)
    reversed_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="عُكس بواسطة"
    )

    class Meta:
        verbose_name = "سجل دمج شريك"
        verbose_name_plural = "سجلات دمج الشركاء"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.source_name} → {self.target_name}"
