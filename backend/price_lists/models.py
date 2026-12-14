"""نماذج قوائم الأسعار — قائمة مسماة + بنود لكل منتج.

قائمة واحدة افتراضية لكل شركة ونوع (بيع/شراء). القائمة تُربط بشريك
(عميل/مورّد) أو تُختار صراحةً على المستند؛ والسعر الصريح في البند
يلغيها دائمًا. البند قد يحدّد حدًا أدنى للكمية وفترة صلاحية.
"""

from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

MONEY = {"max_digits": 14, "decimal_places": 2}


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
    is_default = models.BooleanField("الافتراضية", default=False)
    valid_from = models.DateField("صالحة من", null=True, blank=True)
    valid_to = models.DateField("صالحة حتى", null=True, blank=True)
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
        ]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"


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
        max_digits=14,
        decimal_places=3,
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    valid_from = models.DateField("صالح من", null=True, blank=True)
    valid_to = models.DateField("صالح حتى", null=True, blank=True)

    class Meta:
        verbose_name = "بند قائمة أسعار"
        verbose_name_plural = "بنود قوائم الأسعار"
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=0), name="ck_price_list_line_price_nonnegative"),
            models.CheckConstraint(condition=Q(min_quantity__gt=0), name="ck_price_list_line_min_quantity_positive"),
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
