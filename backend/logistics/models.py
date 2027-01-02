"""نماذج نقل البضائع كوسيط: بوالص، أسعار خطوط، تسويات أصحاب عربيات."""

from core.models import Company, NumberedDocumentMixin

import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from .normalization import clean_city_name, normalize_city_name

MONEY = {"max_digits": 14, "decimal_places": 2}


ZERO = Decimal("0")


class City(models.Model):
    """بلد/وجهة في قائمة الشركة — مصدر «من/إلى» في كل شاشات النقل.

    البلد الواحد مرة واحدة لكل شركة: يُطبَّع الاسم قبل التخزين (مسافات،
    حالة أحرف، همزات أ/إ/آ، تاء مربوطة/هاء، تشكيل) ويُقيَّد تفرّده على
    (الشركة، الاسم المطبَّع) — فلا تدخل قائمتان لبلد واحد بكتابتين.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cities",
    )
    # المركز الأب في شجرة المواقع. يبقى NULL للبلاد القديمة التي أُنشئت قبل
    # الشجرة — فلا تُفقد بيانات قائمة ولا يُنسب بلد إلى مركز بالتخمين.
    center = models.ForeignKey(
        "logistics.Center",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المركز",
        related_name="cities",
    )
    name = models.CharField("اسم البلد", max_length=128)
    normalized_name = models.CharField("الاسم المطبَّع", max_length=128, editable=False)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "بلد"
        verbose_name_plural = "أسماء البلاد"
        ordering = ["name"]
        # التفرّد داخل المركز لا على مستوى الشركة (قرار أحمد ٢ يناير): «كفر»
        # أو «المنصورة» قد يتكرر في محافظتين، والقائمة تعرض محافظة ← مركز ← بلد
        # فالمستخدم يميّز بينهم. البلدان بلا مركز تبقى فريدة على مستوى الشركة
        # (nulls_distinct=False) فلا تدخل قائمتان لنفس الاسم بلا مركز.
        constraints = [
            models.UniqueConstraint(
                fields=["company", "center", "normalized_name"],
                name="uniq_city_center_normalized",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = clean_city_name(self.name)
        self.normalized_name = normalize_city_name(self.name)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"name", "normalized_name"}
        super().save(*args, **kwargs)


class Governorate(models.Model):
    """محافظة في قائمة الشركة — المستوى الأول في شجرة المواقع.

    الاسم يُطبَّع بنفس قواعد البلد (مسافات، همزات أ/إ/آ، تاء مربوطة/هاء،
    تشكيل، حالة أحرف) ويُقيَّد تفرّده على (الشركة، الاسم المطبَّع): لا تدخل
    محافظتان بكتابتين.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="governorates",
    )
    name = models.CharField("اسم المحافظة", max_length=128)
    normalized_name = models.CharField("الاسم المطبَّع", max_length=128, editable=False)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "محافظة"
        verbose_name_plural = "المحافظات"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "normalized_name"],
                name="uniq_governorate_company_normalized",
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = clean_city_name(self.name)
        self.normalized_name = normalize_city_name(self.name)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"name", "normalized_name"}
        super().save(*args, **kwargs)


class Center(models.Model):
    """مركز تابع لمحافظة — المستوى الثاني في شجرة المواقع.

    التفرّد على (الشركة، المحافظة، الاسم المطبَّع): مركزان بنفس الاسم في
    محافظتين مختلفتين مسموحان، ومركز واحد بنفس الاسم في المحافظة نفسها مرفوض.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="centers",
    )
    governorate = models.ForeignKey(
        "logistics.Governorate",
        on_delete=models.CASCADE,
        verbose_name="المحافظة",
        related_name="centers",
    )
    name = models.CharField("اسم المركز", max_length=128)
    normalized_name = models.CharField("الاسم المطبَّع", max_length=128, editable=False)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مركز"
        verbose_name_plural = "المراكز"
        ordering = ["governorate__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "governorate", "normalized_name"],
                name="uniq_center_governorate_normalized",
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = clean_city_name(self.name)
        self.normalized_name = normalize_city_name(self.name)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"name", "normalized_name"}
        super().save(*args, **kwargs)


class Vehicle(NumberedDocumentMixin, models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشطة"
        MAINTENANCE = "MAINTENANCE", "في الصيانة"
        INACTIVE = "INACTIVE", "متوقفة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vehicles",
    )
    owner = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="صاحب العربية",
        related_name="vehicles",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="logistics_vehicles",
    )
    plate_number = models.CharField("رقم اللوحة", max_length=32)
    model = models.CharField("الموديل", max_length=128, blank=True)
    driver_name = models.CharField("اسم السائق", max_length=128, blank=True)
    vehicle_type = models.CharField("النوع", max_length=64, blank=True)
    capacity_kg = models.DecimalField("الحمولة (كجم)", max_digits=10, decimal_places=2, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    # متابعة مستندات العربية: رخصة وتأمين وصيانة دورية. لا تُرحَّل قيودًا،
    # تنبيهات قراءة فقط (alerts.services) — المصروف نفسه يُسجَّل في
    # TripExpense بحسابه وقيوده.
    license_expiry = models.DateField("انتهاء رخصة المركبة", null=True, blank=True)
    insurance_policy_no = models.CharField("رقم بوليصة التأمين", max_length=128, blank=True)
    insurance_expiry = models.DateField("انتهاء التأمين", null=True, blank=True)
    odometer_km = models.DecimalField("قراءة العداد (كم)", max_digits=12, decimal_places=1, default=Decimal("0"))
    maintenance_interval_km = models.DecimalField(
        "دورية الصيانة (كم)", max_digits=12, decimal_places=1, default=Decimal("0")
    )
    last_maintenance_km = models.DecimalField(
        "قراءة العداد عند آخر صيانة (كم)", max_digits=12, decimal_places=1, default=Decimal("0")
    )

    class Meta:
        verbose_name = "مركبة"
        verbose_name_plural = "المركبات"
        unique_together = [("company", "plate_number")]
        ordering = ["plate_number"]
        constraints = [
            models.CheckConstraint(condition=models.Q(odometer_km__gte=0), name="ck_vehicle_odometer_nonneg"),
            models.CheckConstraint(
                condition=models.Q(maintenance_interval_km__gte=0) & models.Q(last_maintenance_km__gte=0),
                name="ck_vehicle_maintenance_nonneg",
            ),
        ]

    def __str__(self):
        return self.plate_number

    # الحركات التي تُثبت أن العربية اشتغلت فعلًا: رحلات، مصروفات رحلات،
    # بوالص. العربية التي عليها واحدة منها لا تُحذف من جدول صاحبها —
    # تُعلَّم «غير مفعّلة» فقط، حتى يبقى المستند القديم قارئًا لعربيته.
    MOVEMENT_RELATIONS = ("trips", "trip_expenses", "waybills")

    def movement_counts(self):
        return {name: getattr(self, name).count() for name in self.MOVEMENT_RELATIONS}

    @property
    def has_movements(self):
        return any(getattr(self, name).exists() for name in self.MOVEMENT_RELATIONS)


class Driver(NumberedDocumentMixin, models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="drivers",
    )
    owner = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="صاحب العربية",
        related_name="drivers",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العربية",
        related_name="drivers",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="logistics_drivers",
    )
    name = models.CharField("الاسم", max_length=128)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    license_number = models.CharField("رقم الرخصة", max_length=64, blank=True)
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "سائق"
        verbose_name_plural = "السائقون"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Shipment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        IN_TRANSIT = "IN_TRANSIT", "في الطريق"
        DELIVERED = "DELIVERED", "تم التسليم"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="shipments",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="shipments",
    )
    # البلد من قائمة الشركة (City) لا نصًا حرًا: «من/إلى» مصدرهما قائمة
    # أسماء البلاد، فالاسم الواحد بكتابة واحدة في كل الشحنات.
    from_city = models.ForeignKey(
        City,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="من (بلد)",
        related_name="shipments_from",
    )
    to_city = models.ForeignKey(
        City,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="إلى (بلد)",
        related_name="shipments_to",
    )
    # المنتج: صنف من منتجات الشركة (وبيجيب كود ضريبة الصنف)، أو اسم نصي
    # حر لمنتج غير مسجل — وبلا كود ضريبة يُعدّ معفوًّا في الشاشة.
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المنتج",
        related_name="shipments",
    )
    product_name = models.CharField("اسم المنتج", max_length=200, blank=True)
    # نص «من/إلى» يبقى للتوافق مع شاشة الشحنات القديمة والمسلسلات القائمة:
    # يُملأ تلقائيًا من اسم البلد المختار، ولا يُكتب يدويًا مع وجود بلد.
    origin = models.CharField("من", max_length=128, blank=True)
    destination = models.CharField("إلى", max_length=128, blank=True)
    weight = models.DecimalField("الوزن (كجم)", max_digits=10, decimal_places=2, default=Decimal("0"))
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    shipment_date = models.DateField("تاريخ الشحنة", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "شحنة"
        verbose_name_plural = "الشحنات"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="ck_shipment_price_nonneg"),
            models.CheckConstraint(condition=models.Q(weight__gte=0), name="ck_shipment_weight_nonneg"),
        ]

    def save(self, *args, **kwargs):
        # نص من/إلى مرآة لاسم البلد المختار: مصدر واحد للاسم هو City.
        if self.from_city_id:
            self.origin = self.from_city.name
        if self.to_city_id:
            self.destination = self.to_city.name
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"origin", "destination"}
        super().save(*args, **kwargs)

    @property
    def tax_code(self):
        """كود ضريبة المنتج — بلا منتج أو بلا كود يعني معفوًّا."""
        return getattr(self.product, "tax_code", None) if self.product_id else None

    @property
    def is_tax_exempt(self) -> bool:
        return self.tax_code is None

    def __str__(self):
        return f"{self.origin} → {self.destination}"


class Trip(models.Model):
    class Status(models.TextChoices):
        PLANNED = "PLANNED", "مخططة"
        IN_PROGRESS = "IN_PROGRESS", "جارية"
        COMPLETED = "COMPLETED", "مكتملة"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="trips",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="trips",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        verbose_name="المركبة",
        related_name="trips",
    )
    driver = models.ForeignKey(
        Driver,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="السائق",
        related_name="trips",
    )
    driver_name = models.CharField("اسم السائق", max_length=128, blank=True)
    origin = models.CharField("من", max_length=128)
    destination = models.CharField("إلى", max_length=128)
    trip_date = models.DateField("تاريخ الرحلة", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PLANNED)
    # الإيراد المتفق عليه على الرحلة والمسافة المقطوعة: أساس ربحية الرحلة
    # وتكلفة الكيلومتر. الإيراد رقم إداري على مستند الرحلة (الفاتورة الضريبية
    # تُصدر من المبيعات ولا تُكرَّر هنا)، والمصروفات وحدها هي التي تُرحَّل قيودًا.
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="trips",
    )
    revenue = models.DecimalField("إيراد الرحلة", **MONEY, default=Decimal("0"))
    distance_km = models.DecimalField("مسافة الرحلة (كم)", max_digits=10, decimal_places=1, default=Decimal("0"))
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "رحلة"
        verbose_name_plural = "الرحلات"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(revenue__gte=0), name="ck_trip_revenue_nonneg"),
            models.CheckConstraint(condition=models.Q(distance_km__gte=0), name="ck_trip_distance_nonneg"),
        ]

    def __str__(self):
        return f"{self.origin} → {self.destination} ({self.vehicle})"


class TripExpense(models.Model):
    """مصروف رحلة (وقود/صيانة/إطارات/رسوم طريق/سائق/أخرى) بقيوده.

    المصروف مصروف نقل حقيقي يُرحَّل على حساب المصروف الذي يختاره المستخدم
    (يفترض أن يكون الحساب المربوط «مصروفات الرحلات»):
    - من الخزينة: حركة صرف خزينة (مدين المصروف / دائن الخزينة) فتظهر في
      كشف الخزينة وفي المصروفات التحليلية معًا.
    - مستحق دفعه السائق/صاحب العربية: مدين المصروف / دائن «المصروفات
      المستحقة» المربوط للشركة، ثم يُسدد من مسار التسوية أو الخزينة.
    العكس يردّ القيد وحركة الخزينة معًا ويترك المصروف معكوسًا ظاهرًا.
    """

    class Kind(models.TextChoices):
        FUEL = "FUEL", "وقود"
        MAINTENANCE = "MAINTENANCE", "صيانة"
        TIRES = "TIRES", "إطارات"
        TOLLS = "TOLLS", "رسوم طريق"
        DRIVER = "DRIVER", "سائق"
        OTHER = "OTHER", "أخرى"

    class PaymentSource(models.TextChoices):
        TREASURY = "TREASURY", "من الخزينة"
        ACCRUED = "ACCRUED", "مستحق (دفعه السائق/صاحب العربية)"

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="trip_expenses")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="trip_expenses",
    )
    trip = models.ForeignKey(Trip, on_delete=models.PROTECT, verbose_name="الرحلة", related_name="expenses")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, verbose_name="المركبة", related_name="trip_expenses")
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices, default=Kind.FUEL)
    description = models.CharField("البيان", max_length=255, blank=True)
    amount = models.DecimalField("المبلغ", **MONEY)
    expense_date = models.DateField("التاريخ")
    odometer_km = models.DecimalField("قراءة العداد (كم)", max_digits=12, decimal_places=1, null=True, blank=True)
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب المصروف",
        related_name="trip_expenses",
    )
    payment_source = models.CharField(
        "طريقة الدفع", max_length=12, choices=PaymentSource.choices, default=PaymentSource.TREASURY
    )
    # من دفع المصروف فعلًا حين يكون مستحقًا (السائق/صاحب العربية): بلا رابط
    # صريح يبقى الالتزام في «مصروفات مستحقة» بلا صاحب، فلا يُسوّى ولا يُعرف
    # لمن يُرد. يُملأ افتراضيًا من صاحب عربية المركبة.
    owner = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="دفعه (صاحب العربية/السائق)",
        help_text="للربط والتقارير فقط — لا يُخصم في تسوية المالك.",
        related_name="trip_expenses",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="trip_expenses",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trip_expense",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد المحاسبي",
        related_name="trip_expenses",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_expenses"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("تاريخ التحديث", auto_now=True)

    class Meta:
        verbose_name = "مصروف رحلة"
        verbose_name_plural = "مصروفات الرحلات"
        ordering = ["-expense_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="ck_trip_expense_amount_positive"),
            models.CheckConstraint(
                condition=models.Q(odometer_km__isnull=True) | models.Q(odometer_km__gte=0),
                name="ck_trip_expense_odometer_nonneg",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.amount} — {self.trip}"


class ShipperProfile(models.Model):
    """إعداد شركة مشحون لها: مندوب من طرفنا مسؤول عنها."""

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="shipper_profiles")
    customer = models.OneToOneField(
        "partners.Customer",
        on_delete=models.CASCADE,
        verbose_name="الشركة المشحون لها",
        related_name="shipper_profile",
    )
    delegate = models.ForeignKey(
        "hr.Employee",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المندوب من طرفنا",
        related_name="shipper_companies",
    )
    notes = models.TextField("ملاحظات", blank=True)
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "شركة مشحون لها"
        verbose_name_plural = "الشركات المشحون لها"
        ordering = ["customer__name"]


class OwnerProfile(models.Model):
    """ملف تعريف صاحب عربية: ما يخصّه هو، لا ما يخصّ كل عربية من عربياته.

    البلد هنا مرة واحدة لكل صاحب عربية — لا حقلًا مكررًا على كل مركبة ولا
    على المورّد العام (المورّد قد يكون مورّد قطع غيار لا صاحب عربية).
    العربية نفسها تبقى في Vehicle بمالكها (Vehicle.owner)، وشاشة صاحب
    العربية تقرأ عربياته من هناك فلا تُخزَّن القائمة مرتين.

    البلد يُقرأ من مصدر البلاد الوحيد في النظام اليوم (Company.Country).
    عند وصول موديل قائمة البلاد يصبح هذا الحقل FK عليه في هجرة واحدة
    (وواجهة الخيارات في OwnerProfileViewSet.countries تُقرأ منه كذلك).
    """

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_profiles")
    owner = models.OneToOneField(
        "partners.Supplier",
        on_delete=models.CASCADE,
        verbose_name="صاحب العربية",
        related_name="logistics_profile",
    )
    country = models.CharField("البلد", max_length=2, choices=Company.Country.choices, blank=True)
    # موقع الناقل في شجرة المواقع: مركز أو بلد (واحد منهما فقط، لا الاثنان).
    # البلد يُخزَّن كـFK على City حين يُختار بلد بعينه، والمركز حين يُختار
    # مركز — فلا يُعاد كتابة اسم الموقع نصًا حرًا في ملف الناقل.
    center = models.ForeignKey(
        "logistics.Center",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المركز",
        related_name="owner_profiles",
    )
    city = models.ForeignKey(
        City,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="البلد",
        related_name="owner_profiles",
    )

    class Membership(models.TextChoices):
        MEMBER = "MEMBER", "عضو"
        NON_MEMBER = "NON_MEMBER", "غير عضو"
        CONTRACTOR = "CONTRACTOR", "مقاول"
        ASSOCIATION = "ASSOCIATION", "جمعية"

    # العضوية وصف ثابت على الطرف لا على البوليصة: البوليصة تقرأ النسبة منه
    # وتنسخها على نفسها وقت الحفظ، فلا يغيّر تعديل النسبة لاحقًا مستندًا صادرًا.
    membership_type = models.CharField(
        "نوع العضوية", max_length=16, choices=Membership.choices, default=Membership.NON_MEMBER
    )
    membership_number = models.CharField("رقم العضوية", max_length=50, blank=True)
    membership_date = models.DateField("تاريخ العضوية", null=True, blank=True)
    # تاريخ التجميد سقف لا مفتاح: لا بوليصة ولا استمارة صرف بتاريخ لاحق له،
    # وما قبله يبقى مستحقًا يُصفّى بالعضوية العادية. تاريخ لا Boolean لأن
    # المستندات المؤرخة قبل التجميد تظل صحيحة.
    freeze_date = models.DateField("تاريخ التجميد", null=True, blank=True)
    member_commission_rate = models.DecimalField(
        "نسبة عمولة العضو %", max_digits=5, decimal_places=2, default=Decimal("0")
    )
    non_member_commission_rate = models.DecimalField(
        "نسبة عمولة غير العضو %", max_digits=5, decimal_places=2, default=Decimal("0")
    )

    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "صاحب عربية"
        verbose_name_plural = "أصحاب العربيات"
        ordering = ["owner__name"]

    @property
    def effective_commission_rate(self):
        """نسبة عمولة الطرف حسب نوع عضويته — تُنسخ على البوليصة وقت الحفظ."""
        if self.membership_type == OwnerProfile.Membership.MEMBER:
            return self.member_commission_rate
        return self.non_member_commission_rate

    def is_frozen_on(self, day):
        """تاريخ التجميد سقف: أي مستند بتاريخ لاحق له مرفوض."""
        return bool(self.freeze_date and day and day > self.freeze_date)

    @property
    def location_label(self):
        """موقع الناقل كما يظهر في الشاشة: البلد ثم المركز ثم المحافظة."""
        if self.city_id:
            parts = [self.city.name]
            center = self.city.center
            if center is not None:
                parts.append(center.name)
                parts.append(center.governorate.name)
            return " — ".join(parts)
        if self.center_id:
            return f"{self.center.name} — {self.center.governorate.name}"
        return ""

    def __str__(self):
        return str(self.owner)


class OwnerAgreement(models.Model):
    """اتفاق صاحب عربية: تأمين/ادخار محتجَز يُرد لاحقًا (التزام لا إيراد).

    الاتفاق مؤرخ بفترة سريان: صاحب العربية قد يغيّر نوع الاحتجاز أو نسبته
    بعد سنة، والاتفاق القديم يبقى تاريخًا يُقرأ منه احتجاز بوالصه. لذلك
    أكثر من اتفاق مسموح على مر الزمن، وممنوع اتفاقان نشطان لفترتين
    متداخلتين — بوليصة واحدة كان يمكن أن تُحتجز بنسبتين مختلفتين.
    الفترة الفارغة الطرف مفتوحة: بلا valid_from = ساري من البداية، وبلا
    valid_to = ساري حتى إشعار آخر.
    """

    class WithholdingType(models.TextChoices):
        NONE = "NONE", "بدون احتجاز"
        INSURANCE = "INSURANCE", "تأمين"
        SAVINGS = "SAVINGS", "ادخار"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_agreements")
    owner = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.CASCADE,
        verbose_name="صاحب العربية",
        related_name="logistics_agreements",
    )
    valid_from = models.DateField("ساري من", null=True, blank=True)
    valid_to = models.DateField("ساري حتى", null=True, blank=True)
    withholding_type = models.CharField(
        "نوع الاحتجاز", max_length=16, choices=WithholdingType.choices, default=WithholdingType.NONE
    )
    withholding_rate = models.DecimalField("نسبة الاحتجاز %", max_digits=5, decimal_places=2, default=Decimal("0"))
    withholding_fixed = models.DecimalField("احتجاز ثابت للبوليصة", **MONEY, default=Decimal("0"))
    release_month = models.PositiveSmallIntegerField("شهر الصرف", default=12)
    release_day = models.PositiveSmallIntegerField("يوم الصرف", default=31)
    # موعد الصرف كان حقلًا ميتًا لا يفحصه أحد (T-07). بتفعيله يصبح ملزمًا:
    # لا يُصرف تأمين/ادخار قبل موعده المتفق عليه في سنة الاحتجاز. الافتراضي
    # معطّل حتى لا تُمنع صرفيات قائمة على اتفاقات قديمة بلا اتفاق صريح.
    enforce_release_date = models.BooleanField("إلزام موعد الصرف", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "اتفاق صاحب عربية"
        verbose_name_plural = "اتفاقات أصحاب العربيات"
        ordering = ["owner__name", "valid_from"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(withholding_rate__gte=0) & models.Q(withholding_rate__lte=100),
                name="ck_owner_withholding_rate",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True)
                | models.Q(valid_from__isnull=True)
                | models.Q(valid_to__gte=models.F("valid_from")),
                name="ck_owner_agreement_valid_range",
            ),
        ]

    def is_effective_on(self, day):
        """هل الاتفاق ساري في يوم معين (الطرف الفارغ مفتوح)؟"""
        if not self.is_active:
            return False
        if self.valid_from is not None and day < self.valid_from:
            return False
        if self.valid_to is not None and day > self.valid_to:
            return False
        return True

    def periods_overlap(self, other):
        """هل فترتا اتفاقين متداخلتان (الطرف الفارغ = مفتوح)؟"""
        start_a, end_a = self.valid_from, self.valid_to
        start_b, end_b = other.valid_from, other.valid_to
        if end_a is not None and start_b is not None and end_a < start_b:
            return False
        if end_b is not None and start_a is not None and end_b < start_a:
            return False
        return True


class RoutePrice(models.Model):
    """سعر خط سير لشركة مشحون لها بعينها — نفس الخط يختلف سعره بين الشركات."""

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="route_prices")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="route_prices",
    )
    shipper = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        verbose_name="الشركة المشحون لها",
        related_name="route_prices",
    )
    from_city = models.ForeignKey(
        City,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="من (بلد)",
        related_name="route_prices_from",
    )
    to_city = models.ForeignKey(
        City,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="إلى (بلد)",
        related_name="route_prices_to",
    )
    origin = models.CharField("من", max_length=128, blank=True)
    destination = models.CharField("إلى", max_length=128, blank=True)
    vehicle_type = models.CharField("نوع العربية", max_length=64, blank=True)
    # الحارس على الموديل لا السيريالايزر فقط: أدمن Django يحفظ عبر
    # ModelForm فيتجاوز تحقق السيريالايزر، وأي كاتب جديد يلزمه نفس الحارس.
    price = models.DecimalField("السعر", validators=[MinValueValidator(Decimal("0.01"))], **MONEY)
    effective_from = models.DateField("ساري من")
    effective_to = models.DateField("ساري إلى", null=True, blank=True)
    is_active = models.BooleanField("نشط", default=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "سعر خط سير"
        verbose_name_plural = "أسعار خطوط السير"
        ordering = ["shipper__name", "origin", "destination", "-effective_from"]

    # حقول هوية السعر وفترته: تداخلها مع صف آخر يمنع تسعير بوليصة بسعرين.
    PRICING_KEY_FIELDS = (
        "shipper",
        "branch",
        "origin",
        "destination",
        "vehicle_type",
        "effective_from",
        "effective_to",
        "is_active",
    )

    def clean(self):
        """سعران ساريان لنفس الخط في نفس الفترة مرفوضان — على الموديل لا السيريالايزر وحده.

        حارس التداخل كان في السيريالايزر فقط، وأدمن Django يحفظ عبر ModelForm
        فيتجاوز السيريالايزر: صفّان متداخلان من الأدمن يتركان `lookup_route_price`
        يختار أحدهما بـ`-effective_from, -id`، فتُسعَّر البوليصة بسعر غير الذي
        يراه من أدخل السعر. نفس مبدأ `price` (MinValueValidator على الموديل).
        تعديل صف قديم متداخل في حقل غير السعر/الفترة يبقى مسموحًا: البيانات
        القديمة ما تتحبسش.
        """
        super().clean()
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            raise ValidationError({"effective_to": "تاريخ انتهاء السعر قبل بدايته."})
        if not self.is_active or self.company_id is None or self.shipper_id is None:
            return
        if self.pk and not self._pricing_key_changed():
            return
        rows = type(self).objects.filter(company_id=self.company_id, shipper_id=self.shipper_id, is_active=True)
        rows = rows.filter(branch_id=self.branch_id) if self.branch_id else rows.filter(branch__isnull=True)
        if self.vehicle_type:
            rows = rows.filter(vehicle_type=self.vehicle_type)
        if self.pk:
            rows = rows.exclude(pk=self.pk)
        origin_text = normalize_city_name(self.origin)
        destination_text = normalize_city_name(self.destination)
        new_start = self.effective_from or datetime.date.min
        new_end = self.effective_to or datetime.date.max
        for row in rows:
            same_origin = (row.from_city_id is not None and row.from_city_id == self.from_city_id) or (
                normalize_city_name(row.origin) == origin_text
            )
            same_destination = (row.to_city_id is not None and row.to_city_id == self.to_city_id) or (
                normalize_city_name(row.destination) == destination_text
            )
            if not (same_origin and same_destination):
                continue
            row_start = row.effective_from or datetime.date.min
            row_end = row.effective_to or datetime.date.max
            if new_start <= row_end and row_start <= new_end:
                raise ValidationError(
                    {
                        "effective_from": (
                            f"يوجد سعر سارٍ لنفس الخط في هذه الفترة ({row.origin} → {row.destination}) — "
                            "عدّل السعر القائم أو أنشئ فترة لا تتداخل معه."
                        )
                    }
                )

    def _pricing_key_changed(self) -> bool:
        """هل تغيّر مفتاح السعر/فترته عن المحفوظ؟ تعديل الملاحظات وحده لا يُعاد فحصه."""
        stored = type(self).objects.filter(pk=self.pk).values(*self.PRICING_KEY_FIELDS).first()
        if stored is None:
            return True
        for field in self.PRICING_KEY_FIELDS:
            value = getattr(self, f"{field}_id") if field in ("shipper", "branch") else getattr(self, field)
            if stored[field] != value:
                return True
        return False

    def save(self, *args, **kwargs):
        if self.from_city_id:
            self.origin = self.from_city.name
        if self.to_city_id:
            self.destination = self.to_city.name
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"origin", "destination"}
        super().save(*args, **kwargs)


class Waybill(NumberedDocumentMixin, models.Model):
    """بوليصة نقل — المستند المركزي لعمل الوسيط.

    الحساب (بلا ازدواج):
    - SPREAD: ربحنا = سعر الشركة − سعر صاحب العربية.
    - COMMISSION: العمولة % من سعر صاحب العربية الإجمالي، وسعر الشركة
      الأساسي يساوي سعر صاحب العربية الإجمالي؛ مستحق صاحب العربية
      الأساسي = سعر صاحب العربية − العمولة، وربحنا = العمولة.
    - مصروفات على الشركة: تُفوتر للشركة وتُمرر لصاحب العربية.
    - مصروفات علينا: تُدفع لصاحب العربية وتنقص الربح.
    - مصروفات على صاحب العربية: خصم موثق عند التسوية، لا تدخل الربح.
    إذن: إجمالي الشركة = مستحق صاحب العربية قبل الخصومات + الربح.
    """

    class PricingMode(models.TextChoices):
        SPREAD = "SPREAD", "فرق سعر"
        COMMISSION = "COMMISSION", "عمولة"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        CONFIRMED = "CONFIRMED", "مؤكدة"
        IN_TRANSIT = "IN_TRANSIT", "في الطريق"
        DELIVERED = "DELIVERED", "تم التسليم"
        INVOICED = "INVOICED", "مفوترة"
        SETTLED = "SETTLED", "مسوّاة"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="waybills")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="waybills",
    )
    number = models.CharField("رقم البوليصة", max_length=32, blank=True)
    # الشحنة التي جاءت منها البوليصة: شحنة واحدة ← بوليصة واحدة لمكان واحد.
    # OneToOne = قيد unique على الخادم (بلا تكرار)، وnull للبوالص القديمة
    # التي أُنشئت قبل وجود الشحنة أو بلا شحنة أصلًا.
    shipment = models.OneToOneField(
        "Shipment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الشحنة",
        related_name="waybill",
    )
    shipper = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        verbose_name="الشركة المشحون لها",
        related_name="waybills",
    )
    delegate = models.ForeignKey(
        "hr.Employee",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المندوب",
        related_name="waybills",
    )
    delegate_name = models.CharField("اسم المندوب", max_length=180, blank=True)
    owner = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="صاحب العربية",
        related_name="waybills",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العربية",
        related_name="waybills",
    )
    driver = models.ForeignKey(
        Driver,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="السائق",
        related_name="waybills",
    )
    origin = models.CharField("من", max_length=128)
    destination = models.CharField("إلى", max_length=128)
    pickup_date = models.DateField("تاريخ الاستلام", null=True, blank=True)
    delivery_date = models.DateField("تاريخ التسليم", null=True, blank=True)
    cargo_description = models.TextField("وصف الحمولة", blank=True)
    pieces = models.DecimalField("عدد القطع", max_digits=12, decimal_places=2, default=Decimal("0"))
    weight = models.DecimalField("الوزن (كجم)", max_digits=12, decimal_places=2, default=Decimal("0"))
    volume = models.DecimalField("الحجم", max_digits=12, decimal_places=3, default=Decimal("0"))
    route_price = models.ForeignKey(
        RoutePrice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سعر الخط المستخدم",
        related_name="waybills",
    )
    client_price = models.DecimalField("سعر الشركة المشحون لها", **MONEY, default=Decimal("0"))
    price_overridden = models.BooleanField("السعر معدّل يدويًا", default=False)
    owner_price = models.DecimalField("سعر صاحب العربية", **MONEY, default=Decimal("0"))
    pricing_mode = models.CharField(
        "طريقة الربح", max_length=16, choices=PricingMode.choices, default=PricingMode.SPREAD
    )
    commission_rate = models.DecimalField("نسبة العمولة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    commission_amount = models.DecimalField("مبلغ العمولة", **MONEY, default=Decimal("0"))
    profit_amount = models.DecimalField("الربح", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    withholding_type = models.CharField(
        "نوع الاحتجاز",
        max_length=16,
        choices=OwnerAgreement.WithholdingType.choices,
        default=OwnerAgreement.WithholdingType.NONE,
    )
    withholding_rate = models.DecimalField("نسبة الاحتجاز %", max_digits=5, decimal_places=2, default=Decimal("0"))
    withholding_amount = models.DecimalField("مبلغ التأمين/الادخار", **MONEY, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    sales_invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة الشركة",
        related_name="waybills",
    )
    invoiced_at = models.DateTimeField(null=True, blank=True)
    settlement = models.ForeignKey(
        "OwnerSettlement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="تسوية صاحب العربية",
        related_name="waybill_rows",
    )
    settled_at = models.DateTimeField(null=True, blank=True)
    owner_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد مستحق صاحب العربية",
        related_name="waybills",
    )
    cost_recognition_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد إثبات تكلفة النقل عند الفوترة",
        related_name="waybill_cost_recognitions",
    )
    unbilled_revenue_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الإيراد غير المفوتر عند التسليم",
        related_name="waybill_unbilled_revenues",
    )
    unbilled_revenue_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الإيراد غير المفوتر عند الفوترة",
        related_name="waybill_unbilled_revenue_reversals",
    )
    # بند ١٠ (مسح الموديولات — ٣٠/١٢/٢٠٢٦): عكس التسليم كان يصفّر
    # `owner_journal` و`unbilled_revenue_journal` بعد عكسهما، فتفقد البوليصة
    # الربط بالقيود المعكوسة (مسار الفاتورة عنده حقل عكس خاص، والبوليصة لأ).
    # الحقلان يحفظان قيد العكس نفسه، فتبقى الحكاية مقروءة: الأصل ← العكس.
    owner_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس مستحق صاحب العربية",
        related_name="waybill_owner_reversals",
    )
    delivery_reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس إيراد التسليم غير المفوتر",
        related_name="waybill_delivery_reversals",
    )
    delivered_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="waybills"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "بوليصة"
        verbose_name_plural = "البوالص"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"), condition=~models.Q(number=""), name="uq_waybill_number"
            ),
            models.CheckConstraint(
                condition=models.Q(commission_rate__gte=0) & models.Q(commission_rate__lte=100),
                name="ck_waybill_commission_rate",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.shipper} — {self.origin} → {self.destination}"


class WaybillExtraCharge(models.Model):
    class Kind(models.TextChoices):
        ROAD_SCALE = "ROAD_SCALE", "ميزان طريق"
        OVERNIGHT = "OVERNIGHT", "مبيت"
        WAITING = "WAITING", "انتظار"
        LOADING = "LOADING", "تحميل/تنزيل"
        TOLLS = "TOLLS", "كارتات/رسوم طرق"
        EMPTY_RETURN = "EMPTY_RETURN", "عودة فاضية"
        OTHER = "OTHER", "أخرى"

    class Bearer(models.TextChoices):
        CLIENT = "CLIENT", "على الشركة المشحون لها"
        OWNER = "OWNER", "على صاحب العربية"
        USER = "USER", "علينا"

    waybill = models.ForeignKey(Waybill, on_delete=models.CASCADE, related_name="extra_charges")
    kind = models.CharField("النوع", max_length=20, choices=Kind.choices, default=Kind.OTHER)
    description = models.CharField("البيان", max_length=255, blank=True)
    amount = models.DecimalField("المبلغ", **MONEY)
    bearer = models.CharField("يتحمله", max_length=12, choices=Bearer.choices, default=Bearer.CLIENT)
    charge_date = models.DateField("تاريخ الإضافة", null=True, blank=True)
    paid_by = models.CharField(
        "دفعها",
        max_length=12,
        choices=[("DRIVER", "السائق"), ("OWNER", "صاحب العربية"), ("USER", "نحن"), ("CLIENT", "الشركة")],
        default="DRIVER",
    )
    reimburse_to = models.CharField(
        "التعويض لصالح",
        max_length=16,
        choices=[("OWNER_DRIVER", "صاحب العربية/السائق في التسوية"), ("NONE", "بدون تعويض")],
        default="OWNER_DRIVER",
    )
    receipt = models.FileField("إيصال/مرفق", upload_to="logistics/additions/", null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إضافة على بوليصة"
        verbose_name_plural = "إضافات البوالص"
        ordering = ["id"]


class OwnerClaim(models.Model):
    """مطالبة/خصم موثق على صاحب العربية — لا شطب صامت أبدًا."""

    class Kind(models.TextChoices):
        SHORTAGE = "SHORTAGE", "عجز حمولة"
        ACCIDENT = "ACCIDENT", "حادث"
        DAMAGE = "DAMAGE", "تلفيات"
        DELAY = "DELAY", "تأخير"
        SHIPPER_DEDUCTION = "SHIPPER_DEDUCTION", "خصم من الشركة"
        OTHER = "OTHER", "أخرى"

    class Source(models.TextChoices):
        SETTLEMENT = "SETTLEMENT", "من التسوية"
        INSURANCE = "INSURANCE", "من التأمين/الادخار"

    class Destination(models.TextChoices):
        SHIPPER = "SHIPPER", "مستحق للشركة المشحون لها"
        USER = "USER", "تعويض لنا"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        APPROVED = "APPROVED", "معتمدة"
        PARTIAL = "PARTIAL", "مخصومة جزئيًا"
        SETTLED = "SETTLED", "مخصومة بالكامل"
        REJECTED = "REJECTED", "مرفوضة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_claims")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="owner_claims",
    )
    waybill = models.ForeignKey(
        Waybill,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="البوليصة",
        related_name="claims",
    )
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="claims"
    )
    kind = models.CharField("النوع", max_length=24, choices=Kind.choices, default=Kind.OTHER)
    amount = models.DecimalField("المبلغ", **MONEY)
    amount_applied = models.DecimalField("المخصوم فعلًا", **MONEY, default=Decimal("0"))
    reason = models.TextField("السبب")
    deduction_source = models.CharField("مصدر الخصم", max_length=16, choices=Source.choices, default=Source.SETTLEMENT)
    destination = models.CharField(
        "المبلغ لصالح", max_length=12, choices=Destination.choices, default=Destination.SHIPPER
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    claim_date = models.DateField("تاريخ المطالبة")
    # مطالبة الباقي بعد خصم جزء من التأمين: رابط صريح للأصل حتى يسير
    # العكس معها ولا يبقى صاحب العربية مدينًا لمطالبة أُلغيت.
    remainder_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="باقي المطالبة",
        related_name="remainder_claims",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="owner_claims"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_owner_claims"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="owner_claims"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "مطالبة على صاحب عربية"
        verbose_name_plural = "مطالبات أصحاب العربيات"
        ordering = ["-claim_date", "-id"]

    @property
    def remaining(self):
        # الباقي انتقل لمطالبة مستقلة (remainder_of): الأصلية لا تُظهر
        # متبقيًا وإلا تكرر المبلغ في أي واجهة تقرأ الخاصية.
        if self.remainder_claims.exclude(status__in=(OwnerClaim.Status.REVERSED, OwnerClaim.Status.REJECTED)).exists():
            return ZERO
        return self.amount - self.amount_applied


class OwnerClaimSettlement(models.Model):
    """مستند تسوية مطالبة مستحقة للشركة المشحون لها (٢١٢٠).

    المطالبة الموجّهة للشركة تُرحَّل دائنة ٢١٢٠ عند اعتمادها/خصمها، وكانت
    تبقى بلا مسار إقفال: لا صرف ولا مقاصة، فتتراكم الالتزامات مفتوحة. هذا
    المستند يقفلها بطريقتين: خصم على فاتورة نقل للشركة (مدين ٢١٢٠ / دائن
    ١١٠٠)، أو صرف من الخزينة (مدين ٢١٢٠ / دائن الخزينة). القيد الفريد على
    التسوية القائمة يمنع الإقفال مرتين، وعكس التسوية يوسمها REVERSED
    فيُعاد السداد من جديد، وأي فرق بين المخصوم والمسدَّد يُرحَّل على حساب
    الفروقات (٤٢٠٠) لا يبقى معلّقًا.
    """

    class Method(models.TextChoices):
        DISCOUNT = "DISCOUNT", "خصم على فاتورة نقل"
        TREASURY = "TREASURY", "صرف من الخزينة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_claim_settlements")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="owner_claim_settlements",
    )

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    claim = models.ForeignKey(OwnerClaim, on_delete=models.PROTECT, verbose_name="المطالبة", related_name="settlements")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversed_owner_claim_settlements",
    )
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="claim_settlements"
    )
    method = models.CharField("طريقة التسوية", max_length=12, choices=Method.choices)
    amount = models.DecimalField("المبلغ المسدَّد/المخصوم", **MONEY)
    write_off = models.DecimalField("فرق مرحّل على الفروقات", **MONEY, default=Decimal("0"))
    settlement_date = models.DateField("تاريخ التسوية")
    sales_invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فاتورة النقل المخصوم عليها",
        related_name="owner_claim_settlements",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="owner_claim_settlements",
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="owner_claim_settlements",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owner_claim_settlements",
    )
    # قيد فرق الشطب (٤٢٠٠) منفصل عن قيد التسوية، ويُربط هنا ليُعكس معها.
    write_off_journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owner_claim_settlement_write_offs",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owner_claim_settlements",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تسوية مطالبة صاحب عربية"
        verbose_name_plural = "تسويات مطالبات أصحاب العربيات"
        ordering = ["-settlement_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_owner_claim_settlement_amount_positive"),
            models.CheckConstraint(condition=Q(write_off__gte=0), name="ck_owner_claim_settlement_write_off_gte_zero"),
        ]

    def __str__(self):
        return f"تسوية مطالبة #{self.claim_id}"


class DriverCustody(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        PARTIAL = "PARTIAL", "مخصومة جزئيًا"
        RECOVERED = "RECOVERED", "مخصومة بالكامل"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="driver_custodies")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="driver_custodies",
    )
    waybill = models.ForeignKey(
        Waybill,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="البوليصة",
        related_name="driver_custodies",
    )
    driver = models.ForeignKey(Driver, on_delete=models.PROTECT, verbose_name="السائق", related_name="custodies")
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="driver_custodies"
    )
    amount = models.DecimalField("مبلغ العهدة", **MONEY)
    amount_recovered = models.DecimalField("المخصوم", **MONEY, default=Decimal("0"))
    custody_date = models.DateField("تاريخ الصرف")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="driver_custodies",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="driver_custody",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.OPEN)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="driver_custodies"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "عهدة سائق"
        verbose_name_plural = "عهد السائقين"
        ordering = ["-custody_date", "-id"]

    @property
    def remaining(self):
        return self.amount - self.amount_recovered


class OwnerAdvance(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        OPEN = "OPEN", "مفتوحة"
        PARTIAL = "PARTIAL", "مخصومة جزئيًا"
        RECOVERED = "RECOVERED", "مخصومة بالكامل"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_advances")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="owner_advances",
    )
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="advances"
    )
    amount = models.DecimalField("مبلغ الدفعة المقدمة", **MONEY)
    amount_recovered = models.DecimalField("المخصوم", **MONEY, default=Decimal("0"))
    advance_date = models.DateField("التاريخ")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="owner_advances",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owner_advance",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.OPEN)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="owner_advances"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "دفعة مقدمة لصاحب عربية"
        verbose_name_plural = "دفعات أصحاب العربيات المقدمة"
        ordering = ["-advance_date", "-id"]

    @property
    def remaining(self):
        return self.amount - self.amount_recovered


class OwnerSettlement(NumberedDocumentMixin, models.Model):
    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="owner_settlements")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="owner_settlements",
    )
    number = models.CharField("رقم التسوية", max_length=32, blank=True)
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="settlements"
    )
    settlement_date = models.DateField("تاريخ التسوية")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="owner_settlements",
    )
    gross_entitlement = models.DecimalField("إجمالي مستحق صاحب العربية", **MONEY, default=Decimal("0"))
    commission_total = models.DecimalField("إجمالي العمولة", **MONEY, default=Decimal("0"))
    withholding_total = models.DecimalField("تأمين/ادخار محتجَز", **MONEY, default=Decimal("0"))
    # احتجاز التأمين والادخار مقسومًا على نوعه: إجماليهما = withholding_total،
    # وكل نوع يُقيَّد على حسابه. الحقلات محفوظة على المستند لا محسوبة عند
    # القراءة، فورقة التسوية المطبوعة بعد سنة تُقرأ كما طُبعت.
    insurance_total = models.DecimalField("تأمين محتجَز", **MONEY, default=Decimal("0"))
    savings_total = models.DecimalField("ادخار محتجَز", **MONEY, default=Decimal("0"))
    # خصم المنبع على مستحقات المقاول (١٪): يُحتجز من إجمالي مستحقه
    # ويُقيَّد التزامًا للمصلحة. النسبة والأساس محفوظان مع المبلغ لأن
    # المستند دليل على ما احتُجز فعلًا، وتغيير النسبة لاحقًا لا يغيّره.
    wht_rate = models.DecimalField("نسبة خصم المنبع %", max_digits=5, decimal_places=2, default=Decimal("0"))
    wht_base = models.DecimalField("أساس خصم المنبع", **MONEY, default=Decimal("0"))
    wht_amount = models.DecimalField("خصم المنبع", **MONEY, default=Decimal("0"))
    custody_total = models.DecimalField("عهد سائق مخصومة", **MONEY, default=Decimal("0"))
    claims_total = models.DecimalField("مطالبات مخصومة", **MONEY, default=Decimal("0"))
    advances_total = models.DecimalField("دفعات مقدمة مخصومة", **MONEY, default=Decimal("0"))
    owner_extras_total = models.DecimalField("مصروفات على صاحب العربية", **MONEY, default=Decimal("0"))
    net_paid = models.DecimalField("الصافي المدفوع الآن", **MONEY, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owner_settlements",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owner_settlement",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="owner_settlements"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "تسوية صاحب عربية"
        verbose_name_plural = "تسويات أصحاب العربيات"
        ordering = ["-settlement_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"), condition=~models.Q(number=""), name="uq_owner_settlement_number"
            ),
            models.CheckConstraint(
                condition=models.Q(wht_rate__gte=0) & models.Q(wht_rate__lte=100),
                name="ck_owner_settlement_wht_rate_range",
            ),
        ]


class CustodyAdvanceRefund(models.Model):
    """رد نقدي لعهدة سائق أو دفعة مقدمة لصاحب عربية (BUG-M067).

    العهدة والدفعة المقدمة كانوا بيتقلّوا بالخصم في التسوية بس؛ رد الكاش
    (السائق يرجّع، أو صاحب العربية يرد المقدمة) مكانش له مستند. المستند
    واحد بنوع، والنوع هو اللي يحدد مسار التسوية: العهدة تتسوّى بتقرير
    مصاريف السائق، والدفعة المقدمة تتسوّى بفاتورة/مستند مشتريات — وممنوع
    أي مسار يخلط بينهم.
    """

    class Kind(models.TextChoices):
        CUSTODY = "CUSTODY", "عهدة سائق"
        ADVANCE = "ADVANCE", "دفعة مقدمة لصاحب عربية"

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="custody_advance_refunds")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        verbose_name="الفرع",
        related_name="custody_advance_refunds",
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    custody = models.ForeignKey(
        DriverCustody,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عهدة السائق",
        related_name="refunds",
    )
    advance = models.ForeignKey(
        "logistics.OwnerAdvance",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الدفعة المقدمة",
        related_name="refunds",
    )
    amount = models.DecimalField("المبلغ المردود", **MONEY)
    refund_date = models.DateField("تاريخ الرد")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="custody_advance_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="custody_advance_refund",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="custody_advance_refunds",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="custody_advance_refunds",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind="CUSTODY", custody__isnull=False, advance__isnull=True)
                    | models.Q(kind="ADVANCE", advance__isnull=False, custody__isnull=True)
                ),
                name="ck_custody_advance_refund_kind_document",
            )
        ]


class OwnerSettlementLine(models.Model):
    settlement = models.ForeignKey(OwnerSettlement, on_delete=models.CASCADE, related_name="lines")
    # BUG-M068: OneToOne كان بيجبر العكس على حذف السطر، فتضيع هوية ما في
    # التسوية المعكوسة. FK + قيد تفرّد شرطي (سطر واحد حي لكل بوليصة) يحفظ
    # التاريخ ويمنع بوليصة على تسويتين قائمتين في نفس الوقت.
    waybill = models.ForeignKey(Waybill, on_delete=models.PROTECT, related_name="settlement_lines")
    entitlement = models.DecimalField("مستحق البوليصة", **MONEY)
    withholding = models.DecimalField("الاحتجاز", **MONEY, default=Decimal("0"))
    owner_extras = models.DecimalField("مصروفات على صاحب العربية", **MONEY, default=Decimal("0"))
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["waybill"],
                condition=Q(reversed_at__isnull=True),
                name="uq_owner_settlement_line_live_waybill",
            )
        ]


class SettlementDeduction(models.Model):
    class Kind(models.TextChoices):
        CLAIM = "CLAIM", "مطالبة"
        CUSTODY = "CUSTODY", "عهدة سائق"
        ADVANCE = "ADVANCE", "دفعة مقدمة"

    settlement = models.ForeignKey(OwnerSettlement, on_delete=models.CASCADE, related_name="deductions")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)
    claim = models.ForeignKey(OwnerClaim, on_delete=models.PROTECT, null=True, blank=True, related_name="deductions")
    custody = models.ForeignKey(
        DriverCustody, on_delete=models.PROTECT, null=True, blank=True, related_name="deductions"
    )
    advance = models.ForeignKey(
        OwnerAdvance, on_delete=models.PROTECT, null=True, blank=True, related_name="deductions"
    )
    amount = models.DecimalField("المبلغ المخصوم", **MONEY)

    class Meta:
        ordering = ["id"]


class InsuranceRelease(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    class Kind(models.TextChoices):
        INSURANCE = "INSURANCE", "تأمين"
        SAVINGS = "SAVINGS", "ادخار"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="insurance_releases")
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="insurance_releases",
    )
    owner = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="صاحب العربية", related_name="insurance_releases"
    )
    # نوع الصرف: تأمين من 2320 أو ادخار من 2321 — الرصيد والالتزام
    # والحساب المقابل يتبعان النوع (T-07).
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices, default=Kind.INSURANCE)
    amount = models.DecimalField("مبلغ الصرف", **MONEY)
    release_date = models.DateField("تاريخ الصرف")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="insurance_releases",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="insurance_release",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="insurance_releases"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "صرف تأمين/ادخار"
        verbose_name_plural = "صرف التأمين/الادخار"
        ordering = ["-release_date", "-id"]


class TransportInvoiceAdjustmentItem(models.Model):
    """بند إضافة/خصم مرن خاص بشركة مشحون لها على فواتير النقل."""

    class Kind(models.TextChoices):
        ADDITION = "ADDITION", "إضافة"
        DEDUCTION = "DEDUCTION", "خصم"

    class CalcType(models.TextChoices):
        FIXED = "FIXED", "مبلغ ثابت"
        PERCENT = "PERCENT", "نسبة من قيمة النقل"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="transport_adjustment_items")
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.CASCADE,
        verbose_name="الشركة المشحون لها",
        related_name="transport_adjustment_items",
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    calc_type = models.CharField("طريقة الحساب", max_length=12, choices=CalcType.choices, default=CalcType.FIXED)
    value = models.DecimalField("القيمة", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="transport_adjustment_items",
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    apply_by_default = models.BooleanField("يُطبق افتراضيًا", default=False)
    is_active = models.BooleanField("نشط", default=True)
    sort_order = models.PositiveIntegerField("الترتيب", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "بند إضافة/خصم نقل"
        verbose_name_plural = "بنود إضافات وخصومات النقل"
        ordering = ["customer__name", "sort_order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="transport_adj_item_value_nonneg"),
            models.CheckConstraint(condition=models.Q(tax_rate__gte=0), name="transport_adj_item_tax_nonneg"),
        ]


class TransportInvoiceAdjustment(models.Model):
    """لقطة بند مطبق على فاتورة نقل — المبلغ قابل للتعديل قبل الترحيل."""

    invoice = models.ForeignKey("retail.SalesInvoice", on_delete=models.CASCADE, related_name="transport_adjustments")
    item = models.ForeignKey(
        TransportInvoiceAdjustmentItem, on_delete=models.PROTECT, related_name="applied_adjustments"
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=TransportInvoiceAdjustmentItem.Kind.choices)
    amount = models.DecimalField("المبلغ", **MONEY)
    # لقطة تعريف البند وقت التطبيق — نفس مبدأ بند البيع: الورقة تعرض النسبة
    # التي حُسب بها المبلغ فعلًا، لا نسبة التعريف بعد تغييرها.
    calc_type = models.CharField(
        "طريقة الحساب",
        max_length=12,
        choices=TransportInvoiceAdjustmentItem.CalcType.choices,
        default=TransportInvoiceAdjustmentItem.CalcType.FIXED,
    )
    value = models.DecimalField("قيمة التعريف وقت التطبيق", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, related_name="applied_transport_adjustments"
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إضافة/خصم مطبق على فاتورة نقل"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "item"], name="uniq_transport_adj_invoice_item"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="transport_adj_amount_nonneg"),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.kind == TransportInvoiceAdjustmentItem.Kind.ADDITION else -self.amount

    @property
    def signed_tax(self):
        # سقف عند الاستخدام: صف قديم مخزَّن بنسبة > 100% لا يحسب ضريبة
        # أكبر من المبلغ نفسه (والتصحيح عند أول تعديل يمرّ بالحارس).
        rate = min(self.tax_rate or ZERO, Decimal("100"))
        tax = (self.amount * rate / Decimal("100")).quantize(Decimal("0.01"))
        return tax if self.kind == TransportInvoiceAdjustmentItem.Kind.ADDITION else -tax


class CommissionType(models.Model):
    """نوع عمولة على الشحنة: نسبة أو مبلغ مقطوع، ومن يتحملها، وطبيعتها.

    الطبيعة تحدد نوع الحساب المسموح في دليل الحسابات (إيراد ليّا ← حساب
    إيرادات، التزام عليّا ← حساب خصوم أو مصروفات)، والاتجاه يحدد الطرف
    المقابل في القيد (ذمة العميل، أو مستحق صاحب العربية، أو تكلفة على
    المكتب). الحساب إلزامي، ولا ينشئ البرنامج حسابًا بنفسه: غيابه يوقف
    الحفظ والترحيل برسالة تسمّي النوع الناقص.
    """

    class CalcMethod(models.TextChoices):
        PERCENT = "PERCENT", "نسبة من سعر الشحنة"
        FIXED = "FIXED", "مبلغ مقطوع"

    class Direction(models.TextChoices):
        CUSTOMER = "CUSTOMER", "على العميل"
        OWNER = "OWNER", "على صاحب العربية"
        OFFICE = "OFFICE", "على المكتب"

    class Nature(models.TextChoices):
        REVENUE = "REVENUE", "إيراد ليّا"
        LIABILITY = "LIABILITY", "التزام عليّا"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="commission_types",
    )
    name = models.CharField("الاسم", max_length=128)
    calc_method = models.CharField(
        "طريقة الحساب", max_length=12, choices=CalcMethod.choices, default=CalcMethod.PERCENT
    )
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    amount = models.DecimalField("المبلغ المقطوع", **MONEY, default=Decimal("0"))
    direction = models.CharField("الاتجاه", max_length=12, choices=Direction.choices, default=Direction.CUSTOMER)
    nature = models.CharField("الطبيعة", max_length=12, choices=Nature.choices, default=Nature.REVENUE)
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب العمولة",
        related_name="commission_types",
    )
    is_active = models.BooleanField("نشط", default=True)
    notes = models.CharField("ملاحظات", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "نوع عمولة"
        verbose_name_plural = "أنواع العمولات"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="uniq_commission_type_name"),
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100),
                name="ck_commission_type_rate",
            ),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="ck_commission_type_amount"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        # الفحص نفسه المستخدم عند الترحيل، فلا يُحفظ نوع لا يمكن ترحيل قيده.
        from django.core.exceptions import ValidationError

        from .commissions import validate_commission_type

        try:
            validate_commission_type(self)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def save(self, *args, **kwargs):
        # الحفظ نفسه يمر بالفحص: لا نوع بلا حساب أو بحساب شركة أخرى حتى
        # من مسار لا يمر بالواجهة (إدارة، سكربت، أمر إداري).
        self.clean()
        return super().save(*args, **kwargs)
