"""نماذج المطعم — موديول مثال: صنف قائمة + طلب طاولة (بيانات أساسية فقط)."""

from decimal import Decimal

from django.db import models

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
    """طلب طاولة — موديول مثال: بيانات أساسية فقط، بلا محاسبة.

    `total_amount` رقم يكتبه المستخدم بيده: لا بنود للطلب ولا حساب لها،
    فلا يمكن التحقق منه من أصناف القائمة. وحالة PAID مجرد حالة للطلب:
    لا تُنشئ قيد يومية ولا تمسّ دفتر الأستاذ ولا الخزينة. أي محاسبة
    حقيقية للمطعم تحتاج تصميمًا (بنود الطلب + ربط بأصناف القائمة +
    قيد إيراد/ضريبة/تكلفة) وقرارًا من صاحب النظام — لم يُبنَ هنا.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        PREPARING = "PREPARING", "قيد التحضير"
        SERVED = "SERVED", "تم التقديم"
        PAID = "PAID", "مدفوع"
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
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    total_amount = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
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
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طلب طاولة"
        verbose_name_plural = "طلبات الطاولات"
        ordering = ["-id"]

    def __str__(self):
        return f"طاولة {self.table_number} — {self.get_status_display()}"
