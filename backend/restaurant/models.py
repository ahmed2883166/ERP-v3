"""نماذج المطعم — نشاط حقيقي: صنف قائمة + طلب طاولة ببنود، بلا مخزون ولا وصفات (RES-1)."""

from decimal import Decimal, ROUND_HALF_UP

from django.db import models
from django.utils import timezone

MONEY = {"max_digits": 14, "decimal_places": 2}


class MenuItem(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="menu_items",
    )
    name = models.CharField("الاسم", max_length=128)
    category = models.CharField("التصنيف", max_length=64, blank=True)
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    is_available = models.BooleanField("متاح", default=True)

    class Meta:
        verbose_name = "صنف قائمة"
        verbose_name_plural = "قائمة الطعام"
        ordering = ["category", "name"]

    def __str__(self):
        return self.name


class RestaurantOrder(models.Model):
    """طلب طاولة — نشاط حقيقي: بنود (صنف/كمية/سعر/ضريبة) ثم ترحيل عند الدفع.

    البنود أساس الضريبة والمرتجع. الطلب القديم بلا بنود إجماليه مكتوب
    يدويًا ويُعامل كله قبل الضريبة (لا تُخترع له ضريبة). حالة PAID تُرحّل
    قبض خزينة فرع الطلب بقيده مرة واحدة (مدين الخزينة / دائن 4000 + 2100)،
    والمرتجع الجزئي يعكس نصيب بنوده، وإلغاء المدفوع يعكس القبض بسبب إلزامي.

    **لا مخزون ولا وصفات ولا تكلفة بضاعة:** ``post_restaurant_order`` لا يمسّ
    1200 ولا 5000، وتقرير النشاط يقول صراحةً إن التكلفة غير محتسبة (RES-1،
    قرار ٢٠/١٢). الوصفات (BOM) والخصم من المخزون ميزة مؤجلة بعد دورة العيوب.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        PREPARING = "PREPARING", "قيد التحضير"
        SERVED = "SERVED", "تم التقديم"
        PAID = "PAID", "مدفوع"
        PARTIALLY_RETURNED = "PARTIALLY_RETURNED", "مرتجع جزئي"
        RETURNED = "RETURNED", "مرتجع"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="restaurant_orders",
    )
    # فرع الطلب: مثله مثل بقية مستندات التشغيل، يقرأه مستخدم الفرع
    # ويُنشأ فيه وحده. يقبل الفراغ لأن طلبات أُنشئت قبل إضافة العمود لا
    # تحمل فرعًا في أي مكان منها، فلا يُخترع لها فرع — والصف بلا فرع
    # يبقى ظاهرًا في كل الفروع حتى يُنسب (قاعدة المشروع).
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="restaurant_orders",
    )
    table_number = models.CharField("رقم الطاولة", max_length=16)
    status = models.CharField("الحالة", max_length=20, choices=Status.choices, default=Status.PENDING)
    total_amount = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    # الإجمالي قبل الضريبة والضريبة نفسها: يُحسبان من بنود الطلب عند
    # الدفع ويُخزنان مع الطلب، فالفاتورة/القيد لا يعتمدان على إعادة حساب
    # لحظية تتغير لو عُدّل صنف أو سعره بعد الدفع.
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)

    # وسيلة الدفع (مطاعم ٥): نقدي لصندوق الفرع، وبطاقة/منصة لبنك الفرع
    # (أو خزينة مختارة صراحة) بعمولة تُقيَّد مصروفًا 6010 ويُقبض الصافي —
    # طلب منصة بعمولة ١٥٪ كان يُسجَّل نقدًا كاملًا فيخالف النقد الفعلي.
    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "نقدي"
        CARD = "CARD", "بطاقة"
        PLATFORM = "PLATFORM", "منصة توصيل"

    payment_method = models.CharField(
        "وسيلة الدفع", max_length=16, choices=PaymentMethod.choices, default=PaymentMethod.CASH
    )
    commission_amount = models.DecimalField("عمولة البطاقة/المنصة", **MONEY, default=Decimal("0"))
    payment_treasury = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="restaurant_orders",
        verbose_name="خزينة القبض المختارة",
    )
    # عند الانتقال إلى «مدفوع» تُنشأ حركة خزينة (قبض) بقيدها:
    # مدين الخزينة / دائن إيرادات المبيعات. الحقل يحفظ الحركة نفسها
    # فلا تُرحَّل مرتين.
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="restaurant_order",
        verbose_name="حركة الخزينة",
    )
    # إلغاء طلب مدفوع: عكس القبض على نفس خزينة الفرع مرة واحدة. الحركة
    # المحفوظة هنا هي القيد الفريد الذي يمنع إلغاءً ثانيًا ولو تزامن طلبان،
    # والسبب إلزامي لأن حركة نقد عكسية بلا سبب تجعل التدقيق أعمى.
    cancelled_at = models.DateTimeField("تاريخ الإلغاء", null=True, blank=True)
    cancellation_reason = models.CharField("سبب الإلغاء", max_length=500, blank=True)
    cancellation_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="restaurant_order_cancellation",
        verbose_name="حركة عكس القبض",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طلب طاولة"
        verbose_name_plural = "طلبات الطاولات"
        ordering = ["-id"]

    def __str__(self):
        return f"طاولة {self.table_number} — {self.get_status_display()}"


class RestaurantOrderLine(models.Model):
    """بند طلب: صنف من القائمة بكمية وسعر ونسبة ضريبة.

    الطلب كان إجماليه رقمًا مكتوبًا يدويًا بلا بنود، فلا يمكن حساب ضريبة
    على بنوده ولا ترجيع صنف بعينه. البند هو أساس الاثنين: ضريبة كل سطر
    بنسبته، والمرتجع الجزئي بكمية من سطر محدد.
    """

    order = models.ForeignKey(
        RestaurantOrder,
        on_delete=models.CASCADE,
        related_name="lines",
        verbose_name="الطلب",
    )
    menu_item = models.ForeignKey(
        MenuItem,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_lines",
        verbose_name="الصنف",
    )
    description = models.CharField("البيان", max_length=128, blank=True)
    quantity = models.DecimalField("الكمية", max_digits=12, decimal_places=3, default=Decimal("1"))
    unit_price = models.DecimalField("سعر الوحدة", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    # ما رُجّع من هذا البند: لا يتجاوز الكمية، والباقي وحده قابل للترجيع.
    returned_quantity = models.DecimalField("المرتجع من الكمية", max_digits=12, decimal_places=3, default=Decimal("0"))
    # سبب بيع البند بأقل من سعر القائمة (خصم). السعر كان يجي من العميل حرًّا
    # بلا مقارنة بالقائمة، فصنف سعره 1000 يُباع بـ1.00 صامتًا. النقص مسموح
    # بشرط سبب مكتوب يُحفظ مع البند ويظهر في تفاصيل الطلب.
    price_override_reason = models.CharField("سبب مخالفة سعر القائمة", max_length=255, blank=True, default="")

    class Meta:
        verbose_name = "بند طلب"
        verbose_name_plural = "بنود الطلبات"
        ordering = ["id"]

    def __str__(self):
        return f"{self.description or self.menu_item_id} × {self.quantity}"

    @property
    def line_subtotal(self) -> Decimal:
        return (self.quantity or Decimal("0")) * (self.unit_price or Decimal("0"))

    @property
    def line_tax(self) -> Decimal:
        return (self.line_subtotal * (self.tax_rate or Decimal("0")) / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


class RestaurantOrderReturn(models.Model):
    """مرتجع على طلب مدفوع: قيد عكس على نفس خزينة القبض، مرة واحدة لكل مرتجع.

    المرتجع جزئي بالبنود: كمية من بند أو أكثر، ويُعكس نصيبها وحده — إيراد
    وضريبة وخزينة. الحركة المحفوظة هنا هي ما يمنع ترحيل نفس المرتجع مرتين.
    """

    order = models.ForeignKey(
        RestaurantOrder,
        on_delete=models.CASCADE,
        related_name="returns",
        verbose_name="الطلب",
    )
    return_date = models.DateField("تاريخ المرتجع", default=timezone.localdate)
    subtotal = models.DecimalField("قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    # نصيب المرتجع من عمولة الدفع المعكوس (دائن 6010) حتى يجمع مجموع
    # المرتجعات عمولة الطلب بالقرش عند اكتماله.
    commission_amount = models.DecimalField("العمولة المعكوسة", **MONEY, default=Decimal("0"))
    reason = models.CharField("السبب", max_length=255, blank=True)
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="restaurant_order_return",
        verbose_name="حركة الخزينة",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مرتجع طلب"
        verbose_name_plural = "مرتجعات الطلبات"
        ordering = ["id"]

    def __str__(self):
        return f"مرتجع طلب {self.order_id} — {self.total}"


class RestaurantOrderReturnLine(models.Model):
    """كمية مرتجعة من بند واحد داخل مرتجع."""

    return_document = models.ForeignKey(
        RestaurantOrderReturn,
        on_delete=models.CASCADE,
        related_name="lines",
        verbose_name="المرتجع",
    )
    order_line = models.ForeignKey(
        RestaurantOrderLine,
        on_delete=models.PROTECT,
        related_name="return_lines",
        verbose_name="بند الطلب",
    )
    quantity = models.DecimalField("الكمية", max_digits=12, decimal_places=3)
    subtotal = models.DecimalField("قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند مرتجع"
        verbose_name_plural = "بنود المرتجع"
        ordering = ["id"]
