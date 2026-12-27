"""نماذج النواة: الشركة والفرع والمستخدم والسنة المالية والفترات."""

from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower, Trim

from .fields import EncryptedCharField


class Currency(models.Model):
    """عملة (جنيه، دولار، ريال...)."""

    code = models.CharField("الكود", max_length=3, unique=True)
    name_ar = models.CharField("الاسم بالعربية", max_length=64)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=64, blank=True)
    symbol = models.CharField("الرمز", max_length=8, blank=True)

    class Meta:
        verbose_name = "عملة"
        verbose_name_plural = "العملات"
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class Company(models.Model):
    """شركة — الكيان الأعلى في النظام. كل شركة لها أنشطتها وموديولاتها."""

    class CostMethod(models.TextChoices):
        FIFO = "FIFO", "الوارد أولًا يُصرف أولًا (FIFO)"
        AVG = "AVG", "المتوسط المرجح المتحرك"
        STD = "STD", "التكلفة المعيارية"

    class Country(models.TextChoices):
        EGYPT = "EG", "مصر"
        SAUDI_ARABIA = "SA", "السعودية"

    name = models.CharField("اسم الشركة", max_length=255)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=255, blank=True)
    # شعار الشركة: يُطبع في ترويسة كل مستند وتقرير (انظر printing/documents.py).
    # FileField لا ImageField: التحقق من الصورة يجري في مسار الرفع نفسه
    # (core/views.py) بلا إضافة Pillow إلى المتطلبات، والملف يُقرأ ويُرسل
    # base64 داخل ورقة الطباعة فلا يحتاج رابط /media/ عامًا.
    logo = models.FileField("شعار الشركة", upload_to="company-logos/", blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    address = models.TextField("العنوان", blank=True)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, verbose_name="العملة", related_name="companies")
    # بلد الشركة — يحدد حزمة الضرائب والتأمينات التي يستخدمها محرك المرتبات.
    country = models.CharField(
        "البلد",
        max_length=2,
        choices=Country.choices,
        default=Country.EGYPT,
    )
    # رموز الأنشطة المختارة: ["retail", "services", ...]
    activities = models.JSONField("الأنشطة", default=list, blank=True)
    # حساب المالك: الحساب الذي أُنشئت به الشركة (مسار الإعداد الأولي أو الكامل).
    # تفعيل/إيقاف الموديولات والأنشطة مقصور عليه (أو على المشرف العام) —
    # لا على كل من يحمل دور «مدير النظام» داخل الشركة.
    owner = models.ForeignKey(
        "User",
        verbose_name="حساب المالك",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_companies",
    )
    # طريقة تقييم المخزون الافتراضية (جرد مستمر) — يمكن تجاوزها لكل منتج.
    # بند ٨٧ (مراجعة #229): إلزام مركز التكلفة على مستندات المصروف إعداد
    # شركة، مطفّي افتراضيًا — لا إجبار لمجرد وجود مراكز نشطة.
    # شهر بداية السنة المالية للشركة (١ = يناير، ٧ = يوليو). يُستخدم عند
    # إنشاء الشركة لبذر أول سنة مالية وفتراتها، فلا تُزرع سنة ميلادية جاهزة
    # تتعارض مع سنة ١/٧–٣٠/٦ يريدها العميل. لا يدخل في حساب أي رصيد أو
    # تقرير: التقارير والإقفال تقرأ حدود السنة من صف السنة نفسه.
    fiscal_year_start_month = models.PositiveSmallIntegerField(
        "شهر بداية السنة المالية",
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    require_cost_center_on_expense = models.BooleanField("إلزام مركز التكلفة على مستندات المصروف", default=False)
    # M-020: ميزانية المشروع في المقاولات. الافتراضي تحذير فقط — ميزانية
    # غير محدَّثة لا يجوز أن توقف عمل الشركة. والمنع اختياري بمفتاح الشركة،
    # ومن يحمله يمرّ به صلاحية `budgets:override`.
    block_over_budget_expense = models.BooleanField("منع الصرف فوق ميزانية المشروع", default=False)
    # بند 44: الشيك الصادر المؤجل بتاريخ مستقبلي يُرحَّل عند الإصدار
    # (مدين 2000 / دائن 2105 «شيكات صادرة مستحقة») بدل انتظار التحصيل.
    # مطفّي افتراضيًا حتى لا يتغيّر تقرير شركة قائمة من تحت يدها؛
    # والشركات الجديدة تُنشأ به مشغّلًا (create_company).
    post_dated_cheques_enabled = models.BooleanField("ترحيل الشيكات الصادرة المؤجلة عند الإصدار", default=False)
    # حساب أصل عابر للرسوم الجمركية: يُدين وقت البيان ويُصفَّر عند الاستلام
    # بالمبلغ المرحّل فعليًا. مربوط على الشركة (مش كود ثابت ولا حساب مصروف)
    # عشان قائمة الدخل ما تتشوهش بين البيان والاستلام.
    customs_transit_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="حساب الرسوم الجمركية العابر (أصل)",
    )
    # حساب فروق دمج الشركاء (أرباح/خسائر): الطرف اللي بيفضل له رصيد على
    # الشريك بعد نقل مستنداته بيتقفل عليه بقيد فرق على الحساب ده. مربوط على
    # الشركة (مش كود محفور) لأن كل شركة بتسمّي حساب فروقها بنفسها، ولو مش
    # مربوط بيرفض الدمج برسالة بتسمّي الحقل.
    partner_merge_difference_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="حساب فروق دمج الشركاء",
    )
    default_cost_method = models.CharField(
        "طريقة تقييم المخزون الافتراضية",
        max_length=8,
        choices=CostMethod.choices,
        default=CostMethod.FIFO,
    )
    # عدّادات الترقيم التلقائي (تُزاد داخل معاملة ذرية)
    journal_counter = models.PositiveIntegerField("عدّاد القيود", default=0)
    invoice_counter = models.PositiveIntegerField("عدّاد الفواتير", default=0)
    purchase_order_counter = models.PositiveIntegerField("عدّاد أوامر الشراء", default=0)
    purchase_invoice_counter = models.PositiveIntegerField("عدّاد فواتير الشراء", default=0)
    purchase_return_counter = models.PositiveIntegerField("عدّاد مرتجعات الموردين", default=0)
    supplier_payment_counter = models.PositiveIntegerField("عدّاد مدفوعات الموردين", default=0)
    supplier_advance_counter = models.PositiveIntegerField("عدّاد الدفعات المقدمة للموردين", default=0)
    sales_return_counter = models.PositiveIntegerField("عدّاد مرتجعات المبيعات", default=0)
    quotation_counter = models.PositiveIntegerField("عدّاد عروض الأسعار", default=0)
    sales_order_counter = models.PositiveIntegerField("عدّاد أوامر البيع", default=0)
    transfer_counter = models.PositiveIntegerField("عدّاد تحويلات المخزون", default=0)
    adjustment_counter = models.PositiveIntegerField("عدّاد تسويات المخزون", default=0)
    receipt_counter = models.PositiveIntegerField("عدّاد إيصالات العملاء", default=0)
    billing_counter = models.PositiveIntegerField("عدّاد المستخلصات", default=0)
    subcontractor_contract_counter = models.PositiveIntegerField("عدّاد عقود مقاولي الباطن", default=0)
    subcontractor_payment_counter = models.PositiveIntegerField("عدّاد مدفوعات مقاولي الباطن", default=0)
    subcontractor_certificate_counter = models.PositiveIntegerField("عدّاد شهادات أعمال مقاولي الباطن", default=0)
    material_issue_counter = models.PositiveIntegerField("عدّاد صرفيات مواد المشاريع", default=0)
    direct_expense_counter = models.PositiveIntegerField("عدّاد مصروفات المشاريع المباشرة", default=0)
    billing_collection_counter = models.PositiveIntegerField("عدّاد تحصيلات المستخلصات", default=0)
    asset_counter = models.PositiveIntegerField("عدّاد الأصول الثابتة", default=0)
    visit_counter = models.PositiveIntegerField("عدّاد الزيارات الطبية", default=0)
    medical_invoice_counter = models.PositiveIntegerField("عدّاد فواتير الزيارات الطبية", default=0)
    insurance_claim_counter = models.PositiveIntegerField("عدّاد مطالبات التأمين", default=0)
    delivery_counter = models.PositiveIntegerField("عدّاد أذونات التسليم", default=0)
    count_counter = models.PositiveIntegerField("عدّاد جلسات الجرد", default=0)
    rfq_counter = models.PositiveIntegerField("عدّاد طلبات عروض الأسعار", default=0)
    # فصل الأدوار: المنشئ لا يعتمد مستنده (افتراضيًا مفعّل؛ يمكن إيقافه لشركة بمستخدم واحد).
    prevent_self_approval = models.BooleanField("منع اعتماد المنشئ لمستنده", default=True)
    # فاتورة البيع: المسار المبسّط (مسودة ← ترحيل) هو الافتراضي، والشركة
    # التي تريد رقابة داخلية تفتح هذا الإعداد فتعود دورة الإرسال/الاعتماد.
    # الحالات القديمة تبقى كما هي في كل الأحوال.
    sales_invoice_approval_required = models.BooleanField("فاتورة البيع تحتاج اعتمادًا قبل الترحيل", default=False)
    # حد اعتماد القيد اليدوي (M-035): مدين القيد على حسابات المصروفات
    # (ومنها حسابات الخصم) فوق هذا الحد يحتاج اعتمادًا من غير منشئ القيد.
    # إعداد على مستوى الشركة قابل للتغيير — لا رقم ثابت في الكود.
    manual_journal_approval_threshold = models.DecimalField(
        "حد اعتماد القيد اليدوي",
        max_digits=15,
        decimal_places=2,
        default=Decimal("10000"),
    )
    # سياسة أجر التأمين عند تغيّر الراتب الأساسي (قرار أحمد 13/12/2026):
    # «تحذير فقط» افتراضيًا — كثير من الشركات المصرية تؤمّن على أجر أقل من
    # الفعلي، فلا يُغيَّر أجر التأمين تلقائيًا بلا قرار صريح من الشركة.
    insurance_wage_policy = models.CharField(
        "سلوك مراجعة أجر التأمين",
        max_length=8,
        choices=[("warn", "تنبيه فقط"), ("auto", "تحديث تلقائي")],
        default="warn",
    )
    # في مصر يُراجع أجر التأمين مرة واحدة في السنة، لا مع كل زيادة.
    # الشهر يحدده العميل (فارغ = لم يُحدَّد بعد: لا مراجعة تلقائية ولا تنبيه).
    insurance_review_month = models.PositiveSmallIntegerField(
        "شهر مراجعة أجر التأمين (1-12)",
        null=True,
        blank=True,
        # يناير هو الشهر المعتاد لمراجعة أجر التأمين في مصر (مع بداية
        # السنة المالية للتأمينات)، والشركة تقدر تغيّره من الإعدادات.
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "شركة"
        verbose_name_plural = "الشركات"
        constraints = [
            # اسم الشركة فريد بلا حساسية لحالة الأحرف ولا للمسافات الطرفية:
            # فحص الاسم في الخدمة وحده لا يمنع طلبين متزامنين من المرور
            # معًا، فيُنشأ اسمان متطابقان. القيد هو الحكم النهائي.
            models.UniqueConstraint(
                Lower(Trim("name")),
                name="uniq_company_name_normalized",
            ),
        ]
        ordering = ["name"]

    def __str__(self):
        return self.name


class NumberedDocumentMixin:
    """مستند له رقم يُمنح عند الترحيل (core.numbering).

    قبل الترقيم (مسودة) لا يكون للرقم قيمة، والعرض يكون «مسودة #المعرّف»
    بدل حقل فارغ في أي شاشة أو مستند مطبوع أو لقطة تدقيق.
    """

    @property
    def display_number(self) -> str:
        number = (getattr(self, "number", "") or "").strip()
        return number or f"مسودة #{self.pk}"


class Sequence(models.Model):
    """عدّاد ترقيم مستندات لكل (شركة، نوع مستند).

    صف مستقل لكل نوع حتى يقفل الترقيم صف العدّاد وحده عند التزامن،
    لا صف الشركة كله فيعطّل ترقيم الأنواع الأخرى وعمليات الشركة.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, verbose_name="الشركة", related_name="sequences")
    doc_type = models.CharField("نوع المستند", max_length=64)
    value = models.PositiveIntegerField("القيمة", default=0)

    class Meta:
        verbose_name = "عدّاد ترقيم"
        verbose_name_plural = "عدّادات الترقيم"
        constraints = [
            models.UniqueConstraint(fields=["company", "doc_type"], name="core_sequence_company_doc_type_uniq")
        ]
        ordering = ["company", "doc_type"]

    def __str__(self):
        return f"{self.company.name} — {self.doc_type}: {self.value}"


class Branch(models.Model):
    """فرع تابع لشركة."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, verbose_name="الشركة", related_name="branches")
    name = models.CharField("اسم الفرع", max_length=255)
    address = models.TextField("العنوان", blank=True)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    is_main = models.BooleanField("فرع رئيسي", default=False)

    class Meta:
        verbose_name = "فرع"
        verbose_name_plural = "الفروع"
        ordering = ["company", "name"]
        constraints = [
            # فرع رئيسي واحد لكل شركة: مسارات احتياطية تقرأ «أول فرع رئيسي»
            # (قيد شيك قديم بلا فرع، فرع الإعداد الأولي)، فوجود فرعين
            # رئيسيين يجعل القيد يُسجَّل على فرع غير متوقع بصمت.
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(is_main=True),
                name="uq_branch_main_per_company",
            ),
        ]

    def __str__(self):
        return f"{self.company.name} — {self.name}"

    def delete(self, *args, **kwargs):
        """حارس المصدر: لا يُحذف فرع له إسنادات أدوار.

        إسناد الدور بلا فرع إسناد عام على الشركة كلها، فحذف الفرع كان
        يحوّل أدوار من فيه إلى أدوار على كل الفروع بصمت. الحارس هنا يغلق
        بقية المسارات (لوحة الإدارة، أي استدعاء مباشر)؛ والـAPI يترجمه
        إلى 403 برسالة واضحة، وقيد RESTRICT على UserRole.branch يمنع
        حتى الحذف الجماعي (queryset.delete).
        """
        from permissions.services import assert_branch_unassigned

        assert_branch_unassigned(self)
        return super().delete(*args, **kwargs)


class User(AbstractUser):
    """مستخدم النظام — بدور وشركة وفرع."""

    class Role(models.TextChoices):
        ADMIN = "admin", "مدير النظام"
        ACCOUNTANT = "accountant", "محاسب"
        HR = "hr", "موارد بشرية"
        SALES = "sales", "مبيعات"
        VIEWER = "viewer", "مشاهدة فقط"

    class Theme(models.TextChoices):
        LIGHT = "light", "فاتح"
        DARK = "dark", "داكن"
        EMERALD = "emerald", "زمردي"
        EMERALD_DARK = "emerald-dark", "زمردي داكن"
        OCEAN = "ocean", "محيطي"

    role = models.CharField("الدور", max_length=20, choices=Role.choices, default=Role.VIEWER)
    company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الشركة",
        related_name="users",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="users",
    )
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    theme = models.CharField("الثيم", max_length=20, choices=Theme.choices, default=Theme.LIGHT)
    # كلمة مرور مؤقتة وضعها المدير: كل الطلبات مرفوضة (عدا تغيير كلمة المرور
    # والخروج و/auth/me/) حتى يغيّرها المستخدم بنفسه.
    must_change_password = models.BooleanField("يجب تغيير كلمة المرور", default=False)

    # البريد الفعّال لا يتغيّر إلا بتأكيد صاحبه: البريد الجديد يُحفظ معلّقًا
    # في pending_email، ويبقى email القديم هو الفعّال — وهو وحده الذي تصله
    # روابط إعادة تعيين كلمة المرور — حتى يُفتح رابط التحقق.
    # email_verified يعني: البريد الفعّال جاء من مسار موثوق (إنشاء الحساب
    # أو تأكيد رابط)، لا من تغيير لم يُؤكَّد بعد.
    email_verified = models.BooleanField("البريد مؤكد", default=True)
    pending_email = models.EmailField("البريد المعلّق", blank=True, default="")
    pending_email_token_hash = models.CharField("بصمة توكن تأكيد البريد", max_length=64, blank=True, default="")
    pending_email_requested_at = models.DateTimeField("طُلب تغيير البريد في", null=True, blank=True)

    class Meta:
        verbose_name = "مستخدم"
        verbose_name_plural = "المستخدمون"

    def __str__(self):
        return self.username

    @property
    def has_pending_email(self) -> bool:
        """هل هناك تغيير بريد ينتظر التأكيد؟"""
        return bool(self.pending_email)


class FiscalYear(models.Model):
    """سنة مالية لشركة."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, verbose_name="الشركة", related_name="fiscal_years")
    name = models.CharField("اسم السنة", max_length=32)
    start_date = models.DateField("تاريخ البداية")
    end_date = models.DateField("تاريخ النهاية")
    is_closed = models.BooleanField("مقفلة", default=False)
    # قيد الإقفال السنوي (يُرحَّل عند الإقفال؛ بلا قيد إن أُغلقت بلا نشاط).
    closing_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الإقفال",
        related_name="closes_fiscal_year",
    )

    class Meta:
        verbose_name = "سنة مالية"
        verbose_name_plural = "السنوات المالية"
        unique_together = [("company", "name")]
        ordering = ["company", "start_date"]

    def clean(self):
        # سنة مقفلة: الاسم والحدود ثابتة — قيد الإقفال مؤرخ بنهايتها
        # الأصلية، وتغييرها يجعل إعادة الفتح والفترات غير متوافقة معه.
        # إعادة الفتح أولًا هي الطريق الوحيد للتعديل.
        if self.pk:
            original = FiscalYear.objects.filter(pk=self.pk).only("name", "start_date", "end_date", "is_closed").first()
            if (
                original is not None
                and original.is_closed
                and (
                    self.name != original.name
                    or self.start_date != original.start_date
                    or self.end_date != original.end_date
                )
            ):
                raise ValidationError("لا يمكن تعديل اسم أو حدود سنة مالية مقفلة؛ أعد فتحها أولًا.")
        # N-02: لا تداخل بين سنوات الشركة المالية، ولا نهاية قبل البداية.
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("تاريخ نهاية السنة المالية قبل تاريخ بدايتها.")
        if self.company_id and self.start_date and self.end_date:
            overlap = FiscalYear.objects.filter(
                company_id=self.company_id,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            )
            if self.pk:
                overlap = overlap.exclude(pk=self.pk)
            if overlap.exists():
                raise ValidationError("السنة المالية تتداخل مع سنة مالية أخرى للشركة.")

    def __str__(self):
        return f"{self.company.name} — {self.name}"


class Period(models.Model):
    """فترة محاسبية (شهر) داخل سنة مالية."""

    fiscal_year = models.ForeignKey(
        FiscalYear, on_delete=models.CASCADE, verbose_name="السنة المالية", related_name="periods"
    )
    name = models.CharField("اسم الفترة", max_length=32)
    start_date = models.DateField("تاريخ البداية")
    end_date = models.DateField("تاريخ النهاية")
    is_closed = models.BooleanField("مقفلة", default=False)
    # A4: الفترة أُغلقت بقيد إقفال السنة نفسه (لا قبلها يدويًا) —
    # إعادة فتح السنة تعيد فتح هذه فقط، فلا تُلغي إقفالًا شهريًا سابقًا.
    closed_by_year_close = models.BooleanField("أُغلقت بإقفال السنة", default=False)

    class Meta:
        verbose_name = "فترة محاسبية"
        verbose_name_plural = "الفترات المحاسبية"
        unique_together = [("fiscal_year", "name")]
        ordering = ["fiscal_year", "start_date"]

    def clean(self):
        # فترة مقفلة: تواريخها وسنتها ثابتة — القيود المرحّلة فيها
        # وتقاريرها التاريخية مبنية على حدودها الأصلية.
        if self.pk:
            original = (
                Period.objects.filter(pk=self.pk).only("fiscal_year", "start_date", "end_date", "is_closed").first()
            )
            if (
                original is not None
                and original.is_closed
                and (
                    self.fiscal_year_id != original.fiscal_year_id
                    or self.start_date != original.start_date
                    or self.end_date != original.end_date
                )
            ):
                raise ValidationError("لا يمكن تعديل تواريخ فترة محاسبية مقفلة؛ أعد فتحها أولًا.")
        # N-02: الفترة داخل سنتها، ولا تداخل مع فترات الشركة الأخرى.
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("تاريخ نهاية الفترة قبل تاريخ بدايتها.")
        if self.fiscal_year_id and self.start_date and self.end_date:
            fiscal_year = self.fiscal_year
            if self.start_date < fiscal_year.start_date or self.end_date > fiscal_year.end_date:
                raise ValidationError("الفترة المحاسبية خارج حدود سنتها المالية.")
            overlap = Period.objects.filter(
                fiscal_year__company_id=fiscal_year.company_id,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            )
            if self.pk:
                overlap = overlap.exclude(pk=self.pk)
            if overlap.exists():
                raise ValidationError("الفترة المحاسبية تتداخل مع فترة أخرى للشركة.")

    def __str__(self):
        return f"{self.fiscal_year.name} — {self.name}"


class PasswordResetToken(models.Model):
    """رمز إعادة تعيين كلمة المرور — يُحفظ مجزّأً فقط، أحادي الاستخدام."""

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, verbose_name="المستخدم", related_name="password_reset_tokens"
    )
    token_hash = models.CharField("بصمة الرمز", max_length=64, unique=True)
    expires_at = models.DateTimeField("ينتهي في")
    used_at = models.DateTimeField("استُخدم في", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "رمز إعادة تعيين كلمة المرور"
        verbose_name_plural = "رموز إعادة تعيين كلمة المرور"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} — {self.created_at:%Y-%m-%d %H:%M}"


class PasswordResetSession(models.Model):
    """جلسة استعادة قصيرة تُصرف مقابل رمز الرابط، وتحل محله في الطلبات.

    الرمز نفسه لا يُرسل في كل طلب (فيقل ظهوره في السجلات والذاكرة)،
    والجلسة محفوظة على السيرفر فهي المرجع: تنتهي بعد دقائق، وأول استخدام
    ناجح يُبطلها ويُبطل كل جلسات المستخدم الأخرى.
    """

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, verbose_name="المستخدم", related_name="password_reset_sessions"
    )
    session_hash = models.CharField("بصمة الجلسة", max_length=64, unique=True)
    expires_at = models.DateTimeField("تنتهي في")
    used_at = models.DateTimeField("استُخدمت في", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جلسة استعادة كلمة المرور"
        verbose_name_plural = "جلسات استعادة كلمة المرور"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} — {self.created_at:%Y-%m-%d %H:%M}"


class RateLimitCounter(models.Model):
    """عدّاد حد معدل عام (إعداد أولي، نسيت كلمة المرور) في قاعدة البيانات.

    مشترك بين كل عمليات gunicorn (بخلاف LocMemCache لكل عملية) ولا يعتمد
    على خدمة خارجية. المفتاح SHA-256 للقيمة فلا تُخزَّن معرّفات خام.
    """

    key = models.CharField("المفتاح (SHA-256)", max_length=64, unique=True)
    count = models.PositiveIntegerField("العدد", default=0)
    window_started_at = models.DateTimeField("بداية النافذة")

    class Meta:
        verbose_name = "عدّاد حد معدل"
        verbose_name_plural = "عدّادات حد المعدل"

    def __str__(self):
        return f"{self.key[:8]}:{self.count}"


class LoginThrottle(models.Model):
    """عدّاد محاولات دخول فاشلة لحساب أو IP — يدعم حظرًا مؤقتًا متصاعدًا.

    مخزَّن في قاعدة البيانات (لا في الذاكرة المحلية) لأن gunicorn يشغّل
    عدة عمليات؛ عدّاد لكل عملية كان سيضاعف الحد الفعلي بعددها. المفتاح
    هو SHA-256 لقيمة مطبَّعة (اسم المستخدم أو IP) فلا تُخزَّن أسماء
    مستخدمين مخمَّنة ولا عناوين خام في هذا الجدول.
    """

    class Scope(models.TextChoices):
        ACCOUNT = "account", "حساب"
        IP = "ip", "عنوان IP"

    scope = models.CharField("النطاق", max_length=16, choices=Scope.choices)
    key = models.CharField("المفتاح (SHA-256)", max_length=64)
    failures = models.PositiveIntegerField("محاولات فاشلة في النافذة", default=0)
    lock_level = models.PositiveIntegerField("مستوى الحظر", default=0)
    last_failure_at = models.DateTimeField("آخر محاولة فاشلة", null=True, blank=True)
    locked_until = models.DateTimeField("محظور حتى", null=True, blank=True)

    class Meta:
        verbose_name = "عدّاد محاولات الدخول"
        verbose_name_plural = "عدّادات محاولات الدخول"
        constraints = [
            models.UniqueConstraint(fields=["scope", "key"], name="uniq_login_throttle_scope_key"),
        ]

    def __str__(self):
        return f"{self.scope}:{self.key[:8]}"


class CspReport(models.Model):
    """تقرير مخالفة CSP يرسله المتصفح — الوضع Report-Only: تسجيل بلا حجب."""

    created_at = models.DateTimeField("وقت الاستلام", auto_now_add=True)
    document_uri = models.CharField("الصفحة", max_length=512, blank=True)
    blocked_uri = models.CharField("المورد المخالف", max_length=512, blank=True)
    violated_directive = models.CharField("التوجيه المخالف", max_length=255, blank=True)
    effective_directive = models.CharField("التوجيه الفعّال", max_length=255, blank=True)
    disposition = models.CharField("الوضع", max_length=32, blank=True)
    source_file = models.CharField("الملف المصدر", max_length=512, blank=True)
    line_number = models.IntegerField("السطر", null=True, blank=True)
    user_agent = models.CharField("المتصفح", max_length=255, blank=True)
    raw = models.JSONField("التقرير الخام", default=dict, blank=True)

    class Meta:
        verbose_name = "تقرير مخالفة CSP"
        verbose_name_plural = "تقارير مخالفات CSP"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.effective_directive or self.violated_directive} @ {self.document_uri}"


class MfaDevice(models.Model):
    """جهاز مصادقة ثنائية (TOTP) لمستخدم — سر واحد مشفَّر عند التخزين.

    السر مشفَّر (Fernet عبر EncryptedCharField) لا مخزَّنًا كنص: من قرأ
    قاعدة البيانات لا يستطيع توليد أكواد صالحة. الجهاز «مؤكد» فقط بعد أن
    يدخل صاحبه كودًا صحيحًا من تطبيقه؛ الجهاز المعلَّق لا يفرض مصادقة ثانية،
    فمن بدأ التسجيل ثم أغلق الصفحة لا يُقفل حسابه.

    last_counter يحفظ آخر عدّاد زمني استُهلك: الكود نفسه لا يُقبل مرتين،
    فلا يصلح كود شاهده أحد على الشاشة لاحقًا.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="mfa_devices",
    )
    name = models.CharField("اسم الجهاز", max_length=64, blank=True, default="")
    secret = EncryptedCharField("سر TOTP (مشفَّر)", max_length=64)
    confirmed_at = models.DateTimeField("تاريخ التأكيد", null=True, blank=True)
    last_counter = models.BigIntegerField("آخر عدّاد مستهلك", null=True, blank=True)
    last_used_at = models.DateTimeField("آخر استخدام", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "جهاز مصادقة ثنائية"
        verbose_name_plural = "أجهزة المصادقة الثنائية"
        ordering = ["user", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(confirmed_at__isnull=False),
                name="uniq_confirmed_mfa_device_per_user",
            ),
        ]

    def __str__(self):
        return f"{self.user.username} — {self.name or 'جهاز'}"


class MfaRecoveryCode(models.Model):
    """رمز استرجاع لمرة واحدة — يُخزَّن كبصمة HMAC لا كنص.

    الرموز تُعرض للمستخدم مرة واحدة عند التسجيل (أو عند إعادة توليدها).
    البصمة بمفتاح مشتق من SECRET_KEY، فلا تكفي نسخة من قاعدة البيانات
    لتوليد رموز صالحة، ولا يمكن استعادة الرموز من الجدول.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="mfa_recovery_codes",
    )
    code_hash = models.CharField("بصمة الرمز (HMAC-SHA256)", max_length=64, unique=True)
    created_at = models.DateTimeField("تاريخ الإصدار", auto_now_add=True)
    used_at = models.DateTimeField("تاريخ الاستخدام", null=True, blank=True)

    class Meta:
        verbose_name = "رمز استرجاع"
        verbose_name_plural = "رموز الاسترجاع"
        ordering = ["user", "created_at"]

    def __str__(self):
        return f"{self.user.username} — {'مستخدم' if self.used_at else 'متاح'}"


class MfaChallenge(models.Model):
    """تحدّي الدخول الثاني: بعد صحة كلمة المرور، قبل إدخال الكود.

    يُخزَّن كبصمة SHA-256 لرمز عشوائي، ويُحرق بعد الاستخدام أو بعد
    MFA_CHALLENGE_MAX_ATTEMPTS محاولة فاشلة أو بانتهاء مدته — فلا يبقى
    تحدٍّ صالحًا بعد أن يغلقه المستخدم أو تنتهي مهلته.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المستخدم",
        related_name="mfa_challenges",
    )
    token_hash = models.CharField("بصمة التحدي (SHA-256)", max_length=64, unique=True)
    attempts = models.PositiveSmallIntegerField("محاولات فاشلة", default=0)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    expires_at = models.DateTimeField("ينتهي في")
    consumed_at = models.DateTimeField("تاريخ الإغلاق", null=True, blank=True)
    ip = models.CharField("عنوان IP", max_length=64, blank=True, default="")

    class Meta:
        verbose_name = "تحدّي مصادقة ثنائية"
        verbose_name_plural = "تحدّيات المصادقة الثنائية"
        ordering = ["user", "-created_at"]

    def __str__(self):
        return f"{self.user.username} — {'مغلق' if self.consumed_at else 'مفتوح'}"
