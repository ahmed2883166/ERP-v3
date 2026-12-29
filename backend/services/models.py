"""نماذج الخدمات العامة: عقود، أوامر شغل، تنفيذ، ودورات فوترة شهرية.

العقد الشهري يغطي أجرة الخدمة في دورته؛ الخامات القابلة للفوترة
تُضاف إلى فاتورة الدورة. أمر الشغل المرتبط بعقد شهري لا يُفوتر
منفردًا حتى لا تُحتسب الخدمة مرتين.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

MONEY = {"max_digits": 14, "decimal_places": 2}
QTY = {"max_digits": 14, "decimal_places": 3}
RATE = {"max_digits": 5, "decimal_places": 2}


class ServiceContract(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACTIVE = "ACTIVE", "نشط"
        COMPLETED = "COMPLETED", "مكتمل"
        CANCELLED = "CANCELLED", "ملغي"
        # إنهاء منتصف الفترة بتسوية: العقد يتوقف قبل نهايته المتفق عليها،
        # ويُردّ الجزء غير المستخدم بإشعار دائن على فاتورة الدورة (MH-009).
        TERMINATED = "TERMINATED", "منتهٍ بتسوية"

    class BillingMode(models.TextChoices):
        ONE_OFF = "ONE_OFF", "مرة واحدة"
        MONTHLY = "MONTHLY", "اشتراك شهري"
        # اشتراك سنوي: فترة فوترة سنة كاملة (من تاريخ البدء أو من أول
        # يناير)، وقيمة العقد السنوية تُفوتر مرة كل سنة لا كل شهر. أيام
        # العقد الأقل من سنة تُفوتر بالتناسب.
        ANNUAL = "ANNUAL", "اشتراك سنوي"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="service_contracts"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="service_contracts",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="service_contracts",
    )
    title = models.CharField("عنوان العقد", max_length=200)
    service_type = models.CharField("نوع الخدمة", max_length=120, blank=True)
    category = models.CharField("تصنيف الخدمة", max_length=120, blank=True)
    description = models.TextField("الوصف", blank=True)
    start_date = models.DateField("تاريخ البدء", null=True, blank=True)
    end_date = models.DateField("تاريخ الانتهاء", null=True, blank=True)
    billing_mode = models.CharField(
        "طريقة الفوترة", max_length=12, choices=BillingMode.choices, default=BillingMode.ONE_OFF
    )
    # price هو السعر الحالي: إجمالي العقد لمرة واحدة، أو قيمة الشهر
    # للاشتراك الشهري، أو القيمة السنوية للاشتراك السنوي. total_amount
    # حقل قديم يُزامَن معه لتوافق البيانات.
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    total_amount = models.DecimalField("إجمالي العقد", **MONEY, default=Decimal("0"))
    hourly_rate = models.DecimalField("سعر الساعة", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", **RATE, default=Decimal("0"))
    # خدمي ٩ (دفعة ٣): خصم منبع العميل على العقد — ترثه فاتورة الدورة
    # وفاتورة الأوامر فلا يُدخل يدويًا كل شهر ويُنسى شهر فيتضخم 1100.
    wht_rate = models.DecimalField("نسبة خصم المنبع %", **RATE, default=Decimal("0"))
    # عملة العقد: خدمة تُتعاقد بالدولار لا تُفوتر بالجنيه بسعر يوم الفوترة
    # (يخالف العقد ويخلق فرق عملة وهمي). الفاتورة ترث عملة العقد وسعر
    # الصرف الفعّال في تاريخها، والأمر يرث عملة عقده (MH-096).
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="service_contracts",
    )
    billing_day = models.PositiveSmallIntegerField("يوم الفوترة الشهري", default=1)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    # تجديد بسعر جديد = عقد جديد يبدأ بعد نهاية هذا العقد، لا تعديل سعر
    # في العقد القائم (الذي يُجمَّد بعد أول دورة فوترة). الرابط يحفظ سلسلة
    # التجديد للتقارير والأثر.
    renewed_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مجدد عن عقد",
        related_name="renewals",
    )
    termination_date = models.DateField("تاريخ الإنهاء", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_service_contracts",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "عقد خدمة"
        verbose_name_plural = "عقود الخدمة"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=0), name="ck_service_contract_price_nonnegative"),
            models.CheckConstraint(condition=Q(hourly_rate__gte=0), name="ck_service_contract_hourly_rate_nonnegative"),
            models.CheckConstraint(
                condition=Q(tax_rate__gte=0) & Q(tax_rate__lte=100), name="ck_service_contract_tax_rate_range"
            ),
            models.CheckConstraint(
                condition=Q(billing_day__gte=1) & Q(billing_day__lte=28),
                name="ck_service_contract_billing_day_range",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True)
                | Q(end_date__isnull=True)
                | Q(end_date__gte=models.F("start_date")),
                name="ck_service_contract_date_range",
            ),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "العميل يجب أن يتبع نفس الشركة."})

    def save(self, *args, **kwargs):
        if not self.price and self.total_amount:
            self.price = self.total_amount
        self.total_amount = self.price
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ServiceBillingCycle(models.Model):
    """دورة فوترة شهرية واحدة لعقد — فاتورة مسودة واحدة لكل فترة."""

    class Status(models.TextChoices):
        GENERATED = "GENERATED", "تم إنشاء الفاتورة"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="service_billing_cycles"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="service_billing_cycles",
    )
    contract = models.ForeignKey(
        ServiceContract, on_delete=models.PROTECT, verbose_name="العقد", related_name="billing_cycles"
    )
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    invoice_date = models.DateField("تاريخ الفاتورة")
    amount = models.DecimalField("قيمة الاشتراك", **MONEY, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.GENERATED)
    sales_invoice = models.OneToOneField(
        "retail.SalesInvoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة المبيعات",
        related_name="service_billing_cycle",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="created_service_billing_cycles",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "دورة فوترة خدمة"
        verbose_name_plural = "دورات فوترة الخدمات"
        ordering = ["-period_start", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("contract", "period_start", "period_end"),
                condition=~Q(status="CANCELLED"),
                name="uq_service_cycle_contract_period_active",
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")), name="ck_service_cycle_period_range"
            ),
            models.CheckConstraint(condition=Q(amount__gte=0), name="ck_service_cycle_amount_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.contract_id and self.contract.company_id != self.company_id:
            raise ValidationError({"contract": "العقد يجب أن يتبع نفس الشركة."})
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})

    def __str__(self):
        return f"{self.contract.title} — {self.period_start:%Y-%m}"


class ServiceOrder(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ASSIGNED = "ASSIGNED", "مُسند"
        IN_PROGRESS = "IN_PROGRESS", "قيد التنفيذ"
        DONE = "DONE", "منفذ"
        INVOICED = "INVOICED", "مفوتر"
        CANCELLED = "CANCELLED", "ملغي"

    class Priority(models.TextChoices):
        LOW = "LOW", "منخفضة"
        NORMAL = "NORMAL", "عادية"
        HIGH = "HIGH", "عالية"
        URGENT = "URGENT", "عاجلة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="service_orders"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="service_orders",
    )
    contract = models.ForeignKey(
        ServiceContract,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العقد",
        related_name="orders",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="service_orders",
    )
    technician = models.ForeignKey(
        "hr.Employee",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفني",
        related_name="service_work_orders",
    )
    title = models.CharField("عنوان الأمر", max_length=200)
    description = models.TextField("الوصف", blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField("الأولوية", max_length=12, choices=Priority.choices, default=Priority.NORMAL)
    amount = models.DecimalField("أجرة الخدمة", **MONEY, default=Decimal("0"))
    hourly_rate = models.DecimalField("سعر الساعة", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", **RATE, default=Decimal("0"))
    order_date = models.DateField("تاريخ الأمر", null=True, blank=True)
    scheduled_date = models.DateField("تاريخ التنفيذ المجدول", null=True, blank=True)
    checklist = models.JSONField("قائمة المهام", default=list, blank=True)
    actual_hours = models.DecimalField("ساعات التنفيذ الفعلية", **QTY, default=Decimal("0"))
    completion_notes = models.TextField("ملاحظات الإنجاز", blank=True)
    completed_at = models.DateTimeField("وقت الإنجاز", null=True, blank=True)
    # التاريخ المحاسبي للإنجاز: هو اللي تحته تُنقل تكلفة الخامات إلى 5000
    # ويُقاس عليه حارس «لا إيراد قبل التنفيذ»، لا لحظة التسجيل. السبب: أمر
    # اتنفّذ ١٠ يناير واتسجّل ٣١ يناير لازم تكلفته وإيراده يقعوا في يناير،
    # وإلا ظهرت التكلفة في شهر والإيراد في شهر آخر. في التشغيل العادي
    # يساوي «النهاردة»؛ ويُدخَل صراحةً عند التسجيل المتأخر أو المراجعة
    # التاريخية. completed_at يبقى اللحظة الحقيقية للتدقيق والترتيب.
    completed_date = models.DateField("تاريخ الإنجاز المحاسبي", null=True, blank=True)
    sales_invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة المبيعات",
        related_name="service_orders",
    )
    billing_cycle = models.ForeignKey(
        ServiceBillingCycle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="دورة الفوترة",
        related_name="work_orders",
    )
    # خارج نطاق الاشتراك: التزام أداء منفصل يُفوتر بقيمته فوق قيمة الاشتراك.
    # مغلقة افتراضيًا: الاشتراك يغطي الخدمة فلا فوترة مزدوجة (قرار ١٦/١٢).
    bill_outside_subscription = models.BooleanField("خارج نطاق الاشتراك — يُفوتر بقيمته منفصلًا", default=False)
    billed_amount = models.DecimalField("المبلغ المفوتر قبل الضريبة", **MONEY, default=Decimal("0"))
    invoiced_at = models.DateTimeField("وقت الفوترة", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_service_orders",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "أمر شغل"
        verbose_name_plural = "أوامر الشغل"
        ordering = ["-scheduled_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=0), name="ck_service_order_amount_nonnegative"),
            models.CheckConstraint(condition=Q(hourly_rate__gte=0), name="ck_service_order_hourly_rate_nonnegative"),
            models.CheckConstraint(condition=Q(actual_hours__gte=0), name="ck_service_order_actual_hours_nonnegative"),
            models.CheckConstraint(
                condition=Q(tax_rate__gte=0) & Q(tax_rate__lte=100), name="ck_service_order_tax_rate_range"
            ),
            models.CheckConstraint(
                condition=Q(billed_amount__gte=0), name="ck_service_order_billed_amount_nonnegative"
            ),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "العميل يجب أن يتبع نفس الشركة."})
        if self.contract_id:
            if self.contract.company_id != self.company_id:
                raise ValidationError({"contract": "العقد يجب أن يتبع نفس الشركة."})
            if self.customer_id and self.contract.customer_id and self.customer_id != self.contract.customer_id:
                raise ValidationError({"customer": "عميل أمر الشغل يجب أن يطابق عميل العقد."})
            if self.branch_id and self.contract.branch_id and self.branch_id != self.contract.branch_id:
                raise ValidationError({"branch": "فرع أمر الشغل يجب أن يطابق فرع العقد."})
        if self.technician_id:
            if self.technician.company_id != self.company_id:
                raise ValidationError({"technician": "الفني يجب أن يتبع نفس الشركة."})
            if self.branch_id and self.technician.branch_id and self.branch_id != self.technician.branch_id:
                raise ValidationError({"technician": "الفني يجب أن يتبع نفس فرع أمر الشغل."})
        if not isinstance(self.checklist, list):
            raise ValidationError({"checklist": "قائمة المهام يجب أن تكون قائمة."})

    def save(self, *args, **kwargs):
        if self.scheduled_date is None:
            self.scheduled_date = self.order_date
        if self.order_date is None:
            self.order_date = self.scheduled_date
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ServiceWorkOrderMaterial(models.Model):
    """خامة مستخدمة في تنفيذ أمر شغل — تُصرف مرة واحدة فقط."""

    order = models.ForeignKey(
        ServiceOrder, on_delete=models.CASCADE, verbose_name="أمر الشغل", related_name="materials"
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="الخامة",
        related_name="service_work_order_materials",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="service_work_order_materials",
    )
    location = models.ForeignKey(
        "warehouses.StorageLocation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="موقع التخزين",
        related_name="service_work_order_materials",
    )
    batch = models.ForeignKey(
        "retail.ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="service_work_order_materials",
    )
    serial_numbers = models.JSONField("أرقام السيريال", default=list, blank=True)
    quantity = models.DecimalField("الكمية", **QTY)
    unit_price = models.DecimalField("سعر البيع للعميل", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", **RATE, default=Decimal("0"))
    is_billable = models.BooleanField("قابلة للفوترة للعميل", default=True)
    consumed = models.BooleanField("تم صرفها من المخزون", default=False)
    consumed_at = models.DateTimeField("وقت الصرف", null=True, blank=True)
    unit_cost = models.DecimalField("تكلفة الوحدة الفعلية", max_digits=14, decimal_places=4, default=Decimal("0"))
    total_cost = models.DecimalField("إجمالي التكلفة", **MONEY, default=Decimal("0"))
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد التكلفة",
        related_name="service_material_issues",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="created_service_materials",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "خامة أمر شغل"
        verbose_name_plural = "خامات أوامر الشغل"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="ck_service_material_quantity_positive"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="ck_service_material_unit_price_nonnegative"),
            models.CheckConstraint(
                condition=Q(tax_rate__gte=0) & Q(tax_rate__lte=100), name="ck_service_material_tax_rate_range"
            ),
        ]

    def clean(self):
        super().clean()
        order = self.order
        if self.product_id and self.product.company_id != order.company_id:
            raise ValidationError({"product": "الخامة يجب أن تتبع نفس الشركة."})
        if self.product_id and getattr(self.product, "is_service", False):
            raise ValidationError({"product": "لا يمكن صرف منتج خدمة من المخزون كخامة."})
        if self.warehouse_id:
            if self.warehouse.company_id != order.company_id:
                raise ValidationError({"warehouse": "المخزن يجب أن يتبع نفس الشركة."})
            if order.branch_id and self.warehouse.branch_id != order.branch_id:
                raise ValidationError({"warehouse": "المخزن يجب أن يتبع فرع أمر الشغل."})
            if self.warehouse.is_transit:
                raise ValidationError({"warehouse": "لا يمكن صرف خامات من مخزن عابر."})
        if self.location_id and self.warehouse_id and self.location.warehouse_id != self.warehouse_id:
            raise ValidationError({"location": "موقع التخزين يجب أن يتبع المخزن المحدد."})
        if self.batch_id and (self.batch.product_id != self.product_id or self.batch.branch_id != order.branch_id):
            raise ValidationError({"batch": "التشغيلة لا تخص الخامة في فرع أمر الشغل."})
        if not isinstance(self.serial_numbers, list):
            raise ValidationError({"serial_numbers": "أرقام السيريال يجب أن تكون قائمة."})

    @property
    def charge_amount(self) -> Decimal:
        if not self.is_billable:
            return Decimal("0")
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"
