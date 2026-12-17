"""نماذج جاهزية الربط — مرحلة ما قبل الربط الفعلي.

المبدأ الحاكم: كل الربط اختياري. الإعدادات معطّلة افتراضيًا، وغياب
بيانات الاعتماد أو جهاز البصمة لا يمنع ترحيل فاتورة ولا تسجيل حضور
يدوي ولا صرف مرتبات. هذه النماذج تجهّز الأساس فقط: إعدادات لكل شركة،
بيانات رسمية على الفاتورة، صندوق صادر للإرسال، إقرار زكاة، وبصمات خام.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.fields import EncryptedCharField

MONEY = {"max_digits": 15, "decimal_places": 2}


class IntegrationSettings(models.Model):
    """إعدادات ربط الفاتورة الإلكترونية لشركة — معطّلة افتراضيًا."""

    class Authority(models.TextChoices):
        NONE = "none", "بدون ربط"
        ETA = "eta", "مصر — مصلحة الضرائب (ETA)"
        ZATCA = "zatca", "السعودية — هيئة الزكاة والضريبة والجمارك (ZATCA)"

    class Environment(models.TextChoices):
        SANDBOX = "sandbox", "بيئة اختبار"
        PRODUCTION = "production", "بيئة حقيقية"

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="integration_settings",
    )
    authority = models.CharField("جهة الربط", max_length=16, choices=Authority.choices, default=Authority.NONE)
    # مفتاح التشغيل الرئيسي — إيقافه يعيد البرنامج لوضعه الطبيعي فورًا.
    enabled = models.BooleanField("الربط مفعّل", default=False)
    environment = models.CharField("البيئة", max_length=16, choices=Environment.choices, default=Environment.SANDBOX)
    tax_registration_number = models.CharField("رقم التسجيل الضريبي", max_length=64, blank=True)
    client_id = models.CharField("معرّف العميل (Client ID)", max_length=255, blank=True)
    # أسرار: مشفّرة عند التخزين ولا تُعاد في أي رد API أبدًا.
    client_secret = EncryptedCharField("سر العميل (Client Secret)", max_length=1024, blank=True)
    certificate = EncryptedCharField("الشهادة الرقمية", max_length=8192, blank=True)
    private_key = EncryptedCharField("المفتاح الخاص", max_length=8192, blank=True)
    api_base_url = models.URLField("عنوان خدمة الربط", blank=True)
    # عنوان المنشأة لمستند ZATCA: رقم المبنى أربعة أرقام شرط في قواعد
    # ZATCA (BR-KSA-37) والمدينة والحي والرمز البريدي حقول إلزامية في
    # عنوان المورّد. العنوان النصي الحر في Company لا يكفي للمستند.
    seller_building_number = models.CharField("رقم المبنى (٤ أرقام)", max_length=4, blank=True)
    seller_street = models.CharField("الشارع", max_length=255, blank=True)
    seller_district = models.CharField("الحي", max_length=255, blank=True)
    seller_city = models.CharField("المدينة", max_length=255, blank=True)
    seller_postal_code = models.CharField("الرمز البريدي", max_length=16, blank=True)
    # توكن ETA المؤقت: يُخزَّن مشفّرًا مع وقت انتهائه، ويُعاد استخدامه حتى
    # قرب انتهائه بدل طلب توكن جديد مع كل إرسال (توثيق ETA يعدّ ذلك نمطًا
    # خاطئًا صريحًا). لا يُعاد في أي رد API.
    eta_access_token = EncryptedCharField("توكن ETA المؤقت", max_length=4096, blank=True)
    eta_token_expires_at = models.DateTimeField("انتهاء توكن ETA", null=True, blank=True)
    # معرّف جهاز/وحدة الفوترة عند ZATCA (EGS) عند توفره.
    device_id = models.CharField("معرّف الجهاز", max_length=128, blank=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "إعدادات الربط"
        verbose_name_plural = "إعدادات الربط"

    def __str__(self):
        return f"{self.company.name} — {self.get_authority_display()}"

    @property
    def has_credentials(self) -> bool:
        return bool(self.client_id and (self.client_secret or self.certificate))

    @property
    def ready_to_submit(self) -> bool:
        return bool(self.enabled and self.authority != self.Authority.NONE and self.has_credentials)


class EInvoiceRecord(models.Model):
    """البيانات الرسمية لفاتورة بيع واحدة عند جهة الربط."""

    class Status(models.TextChoices):
        NOT_SUBMITTED = "not_submitted", "لم تُرسل"
        PENDING = "pending", "بانتظار الإرسال"
        ACCEPTED = "accepted", "مقبولة"
        REJECTED = "rejected", "مرفوضة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="einvoice_records"
    )
    sales_invoice = models.OneToOneField(
        "retail.SalesInvoice",
        on_delete=models.CASCADE,
        verbose_name="فاتورة البيع",
        related_name="einvoice_record",
    )
    authority = models.CharField("الجهة", max_length=16, choices=IntegrationSettings.Authority.choices)
    uuid = models.UUIDField("المعرّف الفريد (UUID)", default=uuid.uuid4, unique=True, editable=False)
    seller_tax_number = models.CharField("الرقم الضريبي للبائع", max_length=64, blank=True)
    buyer_tax_number = models.CharField("الرقم الضريبي للمشتري", max_length=64, blank=True)
    status = models.CharField("حالة الإرسال", max_length=16, choices=Status.choices, default=Status.NOT_SUBMITTED)
    authority_reference = models.CharField("مرجع الجهة", max_length=255, blank=True)
    qr_payload = models.TextField("حمولة رمز QR", blank=True)
    payload_hash = models.CharField("بصمة الحمولة", max_length=64, blank=True)
    # ZATCA: العدّاد التسلسلي للفاتورة (ICV، KSA-16) وبصمة الفاتورة
    # (invoice hash) التي تصير «بصمة الفاتورة السابقة» (PIH) للتالية.
    icv = models.PositiveIntegerField("العدّاد التسلسلي (ICV)", null=True, blank=True)
    invoice_hash = models.CharField("بصمة الفاتورة (ZATCA)", max_length=128, blank=True)
    last_error = models.TextField("آخر خطأ", blank=True)
    submitted_at = models.DateTimeField("وقت الإرسال", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "سجل فاتورة إلكترونية"
        verbose_name_plural = "سجلات الفواتير الإلكترونية"
        ordering = ["-created_at"]
        constraints = [
            # عدّاد تسلسلي واحد لكل شركة: تكراره يجعل سلسلة ZATCA غير
            # متصلة ويرفض المستند. السجلات القديمة (icv فارغ) مستثناة.
            models.UniqueConstraint(
                fields=("company", "icv"),
                condition=models.Q(icv__isnull=False),
                name="uq_einvoice_icv_per_company",
            )
        ]


class EInvoiceSubmission(models.Model):
    """صندوق صادر: محاولة إرسال واحدة مع حالة إعادة المحاولة وسجل الخطأ."""

    class Status(models.TextChoices):
        QUEUED = "queued", "في الانتظار"
        SENDING = "sending", "جارٍ الإرسال"
        ACCEPTED = "accepted", "مقبولة"
        REJECTED = "rejected", "مرفوضة"
        FAILED = "failed", "فشلت — قابلة لإعادة المحاولة"

    record = models.ForeignKey(
        EInvoiceRecord, on_delete=models.CASCADE, verbose_name="سجل الفاتورة", related_name="submissions"
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveIntegerField("عدد المحاولات", default=0)
    next_retry_at = models.DateTimeField("إعادة المحاولة التالية", null=True, blank=True)
    request_payload = models.TextField("حمولة الطلب", blank=True)
    response_payload = models.JSONField("رد الجهة", default=dict, blank=True)
    error = models.TextField("الخطأ", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "محاولة إرسال فاتورة"
        verbose_name_plural = "محاولات إرسال الفواتير"
        ordering = ["-created_at"]
        constraints = [
            # طلب إرسال نشط واحد فقط لكل فاتورة (السجل مرتبط 1:1
            # بالفاتورة): في الانتظار/جارٍ/مقبول يمنع إنشاء طلب آخر،
            # أما الفاشل/المرفوض فيسمح بإعادة المحاولة بطلب جديد.
            models.UniqueConstraint(
                fields=("record",),
                condition=models.Q(status__in=("queued", "sending", "accepted")),
                name="uq_einvoice_one_active_submission",
            )
        ]


class ZakatReturn(models.Model):
    """إقرار زكاة سعودي عن فترة — الوعاء مكوّنات قابلة للتعديل."""

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        APPROVED = "approved", "معتمد"
        PAID = "paid", "مسدد"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="zakat_returns"
    )
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    # مكوّنات الوعاء الزكوي (طريقة حقوق الملكية السعودية).
    equity = models.DecimalField("حقوق الملكية", default=Decimal("0"), **MONEY)
    long_term_liabilities = models.DecimalField("التزامات طويلة الأجل", default=Decimal("0"), **MONEY)
    provisions = models.DecimalField("المخصصات", default=Decimal("0"), **MONEY)
    fixed_assets = models.DecimalField("الأصول الثابتة (تُخصم)", default=Decimal("0"), **MONEY)
    long_term_investments = models.DecimalField("استثمارات طويلة الأجل (تُخصم)", default=Decimal("0"), **MONEY)
    adjustments = models.DecimalField("تسويات أخرى (+/-)", default=Decimal("0"), **MONEY)
    base = models.DecimalField("الوعاء الزكوي", default=Decimal("0"), **MONEY)
    # النسبة مقيدة: سالبة كانت تُنتج زكاة سالبة تُعتمد وتُسدَّد بلا قيد،
    # وفوق 100% ليست نسبة زكاة. النسب الشائعة 2.5% (ومالها 2.577%).
    rate = models.DecimalField(
        "النسبة %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("2.5"),
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("100"))],
    )
    amount = models.DecimalField("الزكاة المستحقة", default=Decimal("0"), **MONEY)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الاستحقاق",
        related_name="zakat_return_accrual",
    )
    payment_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد السداد",
        related_name="zakat_return_payment",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأه"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقرار زكاة"
        verbose_name_plural = "إقرارات الزكاة"
        ordering = ["-period_end"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(period_end__gte=models.F("period_start")), name="ck_zakat_period_range"
            ),
            # إقرار واحد لكل فترة لكل شركة: إقراران لنفس الفترة يُعتمدان
            # الاثنان، وكل واحد يرحّل قيد استحقاق 6220/2220 — استحقاق زكاة
            # مضاعف بلا أي تحذير.
            models.UniqueConstraint(
                fields=["company", "period_start", "period_end"], name="uq_zakat_return_period_per_company"
            ),
        ]


class AttendanceSettings(models.Model):
    """قواعد الحضور لربط البصمة — بلا جهاز تبقى الحقول بلا أثر."""

    company = models.OneToOneField(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="attendance_settings"
    )
    shift_start = models.TimeField("بداية الوردية", default="09:00")
    shift_end = models.TimeField("نهاية الوردية", default="17:00")
    grace_minutes = models.PositiveIntegerField("سماح التأخير (دقائق)", default=0)
    early_grace_minutes = models.PositiveIntegerField("سماح الانصراف المبكر (دقائق)", default=0)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "إعدادات الحضور"
        verbose_name_plural = "إعدادات الحضور"


class RawPunch(models.Model):
    """بصمة خام كما وصلت — غير المطابقة تُحفظ وتُبلَّغ، لا تُحذف بصمت."""

    class PunchType(models.TextChoices):
        IN = "in", "دخول"
        OUT = "out", "خروج"
        UNKNOWN = "unknown", "غير محدد"

    class Source(models.TextChoices):
        IMPORT = "import", "استيراد ملف"
        DEVICE = "device", "جهاز بصمة"
        API = "api", "واجهة برمجية"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="raw_punches"
    )
    employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الموظف",
        related_name="raw_punches",
    )
    # فرع البصمة: فرع الموظف المطابَق، أو فرع الاستيراد للبصمة غير
    # المطابقة (بلا موظف). بدونه لا نطاق فرع للبصمات: محاسب فرع كان
    # يرى بصمات كل الفروع ويجمّع حضورها. يُملأ تلقائيًا عند الاستيراد،
    # والصفوف القديمة تُملأ في الترحيل 0003 من فرع الموظف.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="raw_punches",
    )
    device_code = models.CharField("كود الموظف على الجهاز", max_length=64)
    punched_at = models.DateTimeField("وقت البصمة")
    punch_type = models.CharField("النوع", max_length=16, choices=PunchType.choices, default=PunchType.UNKNOWN)
    source = models.CharField("المصدر", max_length=16, choices=Source.choices, default=Source.IMPORT)
    external_id = models.CharField("معرّف خارجي", max_length=128, blank=True)
    created_at = models.DateTimeField("تاريخ الاستلام", auto_now_add=True)

    class Meta:
        verbose_name = "بصمة خام"
        verbose_name_plural = "البصمات الخام"
        ordering = ["punched_at"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "device_code", "punched_at", "punch_type"), name="uq_raw_punch_once"
            )
        ]

    @property
    def matched(self) -> bool:
        return self.employee_id is not None


class DeviceToken(models.Model):
    """توكن جهاز بصمة لشركة واحدة — يُعرض مرة واحدة ويُحفظ كبصمة فقط.

    كل شركة توكنها الخاص: التوكن يحدد الشركة قبل أي كتابة، فلا تدخل بصمة
    جهاز شركة في بيانات شركة أخرى مهما أرسل الجهاز.
    """

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="device_tokens"
    )
    label = models.CharField("اسم الجهاز", max_length=100)
    serial_number = models.CharField("الرقم التسلسلي (SN)", max_length=64, blank=True)
    # نطاق الفرع اختياري: توكن لفرع واحد يقيّد البصمات غير المطابقة بفرعه.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="device_tokens",
    )
    token_hash = models.CharField("بصمة التوكن", max_length=64, unique=True)
    prefix = models.CharField("بداية التوكن", max_length=12)
    active = models.BooleanField("مفعّل", default=True)
    last_used_at = models.DateTimeField("آخر استخدام", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "توكن جهاز بصمة"
        verbose_name_plural = "توكنات أجهزة البصمة"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.company.name} — {self.label}"

    def matches(self, raw_token: str) -> bool:
        import hmac

        from .services import hash_device_token

        return hmac.compare_digest(self.token_hash, hash_device_token(raw_token or ""))
