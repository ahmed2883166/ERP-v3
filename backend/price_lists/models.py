"""نماذج قوائم الأسعار — قائمة مسماة + بنود لكل منتج.

قائمة واحدة افتراضية لكل شركة ونوع (بيع/شراء). القائمة تُربط بشريك
(عميل/مورّد) أو تُختار صراحةً على المستند؛ والسعر الصريح في البند
يلغيها دائمًا. البند قد يحدّد حدًا أدنى للكمية وفترة صلاحية.

الخصومات (٢٣ ديسمبر ٢٠٢٦): على القائمة (نسبة أو مبلغ مقطوع على إجمالي
المستند)، وعلى البند (نسبة أو مبلغ على قيمة البند)، وشرائح كمية لكل
بند (من كمية ← إلى كمية + خصم). كل الخصومات تُخفّض الإيراد ولا تُقيَّد
مصروفًا، والضريبة تُحسب بعد الخصم.
"""

from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q

MONEY = {"max_digits": 14, "decimal_places": 2}
QUANTITY = {"max_digits": 14, "decimal_places": 3}


class DiscountType(models.TextChoices):
    """نوع الخصم في أي مستوى (قائمة/بند/شريحة)."""

    NONE = "", "بلا خصم"
    PERCENT = "PERCENT", "نسبة %"
    AMOUNT = "AMOUNT", "مبلغ مقطوع"


class PriceList(models.Model):
    class Kind(models.TextChoices):
        SALE = "SALE", "بيع"
        PURCHASE = "PURCHASE", "شراء"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="price_lists",
    )
    name = models.CharField("اسم القائمة", max_length=128)
    kind = models.CharField(
        "النوع",
        max_length=10,
        choices=Kind.choices,
        default=Kind.SALE,
    )
    # عملة القائمة: فارغة = عملة الشركة. قائمة بعملة تخالف عملة المستند
    # لا تُطبَّق عليه (رسالة صريحة بدل تحويل صامت بسعر غير معروف).
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="price_lists",
    )
    # العميل/المورّد الذي تخصّه القائمة — فارغ = قائمة عامة لكل الشركاء.
    # عميل واحد قد تخصّه عدة قوائم؛ يُطبَّق الأحدث سريانًا (valid_from)
    # في تاريخ المستند.
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="price_lists",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="price_lists",
    )
    is_default = models.BooleanField("الافتراضية", default=False)
    # قائمة موقوفة تبقى محفوظة وتاريخها محفوظ، لكن لا تُسعّر مستندًا جديدًا.
    is_active = models.BooleanField("نشِطة", default=True)
    valid_from = models.DateField("صالحة من", null=True, blank=True)
    valid_to = models.DateField("صالحة حتى", null=True, blank=True)
    # خصم على مستوى القائمة: يُطبَّق على إجمالي المستند بعد خصومات البنود.
    discount_type = models.CharField(
        "نوع خصم القائمة",
        max_length=8,
        choices=DiscountType.choices,
        blank=True,
        default=DiscountType.NONE,
    )
    discount_value = models.DecimalField(
        "قيمة خصم القائمة",
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        **MONEY,
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قائمة أسعار"
        verbose_name_plural = "قوائم الأسعار"
        ordering = ["kind", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "kind"),
                condition=models.Q(is_default=True),
                name="uq_price_list_default_per_company_kind",
            ),
            # القائمة تخصّ عميلًا أو مورّدًا لا الاثنين: قائمة بيع لمورّد
            # (أو العكس) لا تُطبَّق على أي مستند وتُربك شاشة الربط.
            models.CheckConstraint(
                condition=~(Q(customer__isnull=False) & Q(supplier__isnull=False)),
                name="ck_price_list_single_partner",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"

    @property
    def has_list_discount(self) -> bool:
        return bool(self.discount_type) and Decimal(self.discount_value or 0) > 0


class PriceListLine(models.Model):
    price_list = models.ForeignKey(
        PriceList,
        on_delete=models.CASCADE,
        verbose_name="القائمة",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="price_list_lines",
    )
    price = models.DecimalField("السعر", validators=[MinValueValidator(Decimal("0"))], **MONEY)
    min_quantity = models.DecimalField(
        "الحد الأدنى للكمية",
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0.001"))],
        **QUANTITY,
    )
    # خصم على البند: نسبة من قيمة البند أو مبلغ مقطوع عليه.
    discount_type = models.CharField(
        "نوع خصم البند",
        max_length=8,
        choices=DiscountType.choices,
        blank=True,
        default=DiscountType.NONE,
    )
    discount_value = models.DecimalField(
        "قيمة خصم البند",
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        **MONEY,
    )
    valid_from = models.DateField("صالح من", null=True, blank=True)
    valid_to = models.DateField("صالح حتى", null=True, blank=True)

    class Meta:
        verbose_name = "بند قائمة أسعار"
        verbose_name_plural = "بنود قوائم الأسعار"
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=0), name="ck_price_list_line_price_nonnegative"),
            models.CheckConstraint(condition=Q(min_quantity__gt=0), name="ck_price_list_line_min_quantity_positive"),
            models.CheckConstraint(condition=Q(discount_value__gte=0), name="ck_price_list_line_discount_nonnegative"),
            # السعر غير المجدول: بند واحد لكل (قائمة، منتج، حد أدنى).
            models.UniqueConstraint(
                fields=("price_list", "product", "min_quantity"),
                condition=Q(valid_from__isnull=True),
                name="uq_price_line_base",
            ),
            # السعر المجدول: بند لكل تاريخ سريان — فسعر لاحق لنفس المنتج
            # والحد الأدنى كان يرفضه القيد القديم (قائمة، منتج، حد أدنى).
            models.UniqueConstraint(
                fields=("price_list", "product", "min_quantity", "valid_from"),
                name="uq_price_line_scheduled",
            ),
        ]
        ordering = ["product__name", "-min_quantity"]

    def __str__(self):
        return f"{self.price_list.name} — {self.product.name}: {self.price}"

    @property
    def has_discount(self) -> bool:
        return bool(self.discount_type) and Decimal(self.discount_value or 0) > 0


class PriceListTier(models.Model):
    """شريحة كمية على بند قائمة أسعار: خصم لمن اشترى كمية في نطاق.

    النطاق [من، إلى) — «إلى» فارغة تعني بلا حد أعلى. الشرائح مرتبة
    ولا تتداخل: كمية واحدة لا تاخد خصمين متعارضين على نفس البند.
    """

    line = models.ForeignKey(
        PriceListLine,
        on_delete=models.CASCADE,
        verbose_name="بند القائمة",
        related_name="tiers",
    )
    min_quantity = models.DecimalField(
        "من كمية",
        validators=[MinValueValidator(Decimal("0.001"))],
        **QUANTITY,
    )
    # فارغة = بلا حد أعلى (الشريحة الأخيرة).
    max_quantity = models.DecimalField(
        "إلى كمية (أقل من)",
        null=True,
        blank=True,
        **QUANTITY,
    )
    discount_type = models.CharField(
        "نوع خصم الشريحة",
        max_length=8,
        choices=[(DiscountType.PERCENT, "نسبة %"), (DiscountType.AMOUNT, "مبلغ مقطوع")],
        default=DiscountType.PERCENT,
    )
    discount_value = models.DecimalField(
        "قيمة خصم الشريحة",
        validators=[MinValueValidator(Decimal("0"))],
        **MONEY,
    )

    class Meta:
        verbose_name = "شريحة كمية"
        verbose_name_plural = "شرائح الكميات"
        ordering = ["min_quantity"]
        constraints = [
            models.CheckConstraint(condition=Q(min_quantity__gt=0), name="ck_price_tier_min_positive"),
            models.CheckConstraint(condition=Q(discount_value__gte=0), name="ck_price_tier_discount_nonnegative"),
            models.CheckConstraint(
                condition=Q(max_quantity__isnull=True) | Q(max_quantity__gt=F("min_quantity")),
                name="ck_price_tier_max_above_min",
            ),
            models.UniqueConstraint(fields=("line", "min_quantity"), name="uq_price_tier_min_per_line"),
        ]

    def __str__(self):
        upper = self.max_quantity if self.max_quantity is not None else "∞"
        return f"{self.line.product.name}: {self.min_quantity}–{upper}"
