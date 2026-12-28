"""نماذج القطاع الطبي — التدفقات الكاملة (المرحلة 6).


التصميم المحاسبي:
  - فاتورة الزيارة: عند الترحيل يرحّل قيدًا واحدًا — مدين: العملاء (1100)
    بحصة المريض + ذمم شركات التأمين (1120) بحصة التأمين / دائن: إيرادات
    الخدمات الطبية (4310) بالإجمالي. نسبة التغطية تُلتقط من ملف المريض
    وقت الترحيل وتُحفظ على الفاتورة.
  - صرف دواء من المخزون: عند الصرف يستهلك من المخزون بتكلفة محرك الجرد
    المستمر — مدين: تكلفة البضاعة المباعة (5000) / دائن: المخزون (1200).
    والفاتورة تحاسب المريض بسعر البيع لا بالتكلفة.
  - تحصيل: حركة خزينة قبض — مقابل 1100 (من المريض) أو 1120 (من التأمين).
  - مطالبة تأمين مرفوضة (كليًا أو جزئيًا): الجزء المرفوض يعود ذمة على
    المريض — مدين 1100 / دائن 1120 — ولا يُشطب صامتًا أبدًا.
  - العكس دائمًا بقيد عكسي أو بحركة خزينة عكسية — لا حذف صامت أبدًا.
  - صرف الدواء يرفض الذرة كاملة إن نقص مخزون أي صنف — لا صرف جزئي ولا
    صرف وهمي (قرار تصميمي موثّق: الرفض أسلم من صرف كمية غير موجودة).
"""

from core.models import NumberedDocumentMixin

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

MONEY = {"max_digits": 15, "decimal_places": 2}
QTY = {"max_digits": 12, "decimal_places": 3}


class Patient(NumberedDocumentMixin, models.Model):
    """ملف مريض — ملف واحد للشركة كلها.

    التاريخ الطبي لا يتفرق بين الفروع: حساسية مسجَّلة في فرع لا بد
    أن تراها بقية الفروع، وملفان لنفس المريض يعنيان قرارًا طبيًا على
    نصف التاريخ. لذلك الملف على مستوى الشركة، وcreated_in_branch
    يسجّل الفرع الذي فتح الملف فقط (لا يقيّد ظهوره)، والظهور لفرع
    يأتي من علاقة خدمة: أُنشئ فيه، أو له زيارة فيه، أو موعد مع طبيب منه.
    """

    class Gender(models.TextChoices):
        MALE = "MALE", "ذكر"
        FEMALE = "FEMALE", "أنثى"

    class BloodType(models.TextChoices):
        A_POS = "A+", "A+"
        A_NEG = "A-", "A-"
        B_POS = "B+", "B+"
        B_NEG = "B-", "B-"
        AB_POS = "AB+", "AB+"
        AB_NEG = "AB-", "AB-"
        O_POS = "O+", "O+"
        O_NEG = "O-", "O-"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="patients",
    )
    created_in_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع الذي فُتح فيه الملف",
        related_name="patients_created",
    )
    name = models.CharField("الاسم", max_length=128)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    age = models.PositiveIntegerField("العمر", null=True, blank=True)
    gender = models.CharField("النوع", max_length=6, choices=Gender.choices, default=Gender.MALE)
    address = models.CharField("العنوان", max_length=255, blank=True)
    date_of_birth = models.DateField("تاريخ الميلاد", null=True, blank=True)
    national_id = models.CharField("الرقم القومي", max_length=32, blank=True)
    blood_type = models.CharField("فصيلة الدم", max_length=3, choices=BloodType.choices, blank=True)
    chronic_conditions = models.TextField("أمراض مزمنة", blank=True)
    allergies = models.TextField("حساسية", blank=True)
    insurance_company = models.CharField("شركة التأمين", max_length=128, blank=True)
    insurance_policy_number = models.CharField("رقم وثيقة التأمين", max_length=64, blank=True)
    insurance_coverage_pct = models.DecimalField(
        "نسبة تغطية التأمين %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
    )
    emergency_contact_name = models.CharField("اسم جهة الاتصال للطوارئ", max_length=128, blank=True)
    emergency_contact_phone = models.CharField("هاتف الطوارئ", max_length=32, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مريض"
        verbose_name_plural = "المرضى"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Appointment(models.Model):
    """موعد مع طبيب — الحجز يرفض الازدواج لنفس الطبيب في نفس الفترة."""

    class Status(models.TextChoices):
        BOOKED = "BOOKED", "محجوز"
        CONFIRMED = "CONFIRMED", "مؤكد"
        COMPLETED = "COMPLETED", "تم"
        CANCELLED = "CANCELLED", "ملغي"
        NO_SHOW = "NO_SHOW", "لم يحضر"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="appointments",
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        verbose_name="المريض",
        related_name="appointments",
    )
    doctor = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="الطبيب",
        related_name="medical_appointments",
    )
    department = models.ForeignKey(
        "hr.Department",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العيادة / القسم",
        related_name="medical_appointments",
    )
    appointment_date = models.DateTimeField("تاريخ ووقت الموعد")
    duration_minutes = models.PositiveIntegerField("مدة الموعد (دقيقة)", default=30)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.BOOKED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "موعد"
        verbose_name_plural = "المواعيد"
        ordering = ["appointment_date"]

    def __str__(self):
        return f"{self.patient} — {self.appointment_date}"


class Visit(NumberedDocumentMixin, models.Model):
    """زيارة / كشف — زيارة واحدة لكل موعد؛ زيارة بلا موعد تعني دخول مباشر."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        BILLED = "BILLED", "تمت فوترتها"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="visits",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        verbose_name="الفرع",
        related_name="medical_visits",
    )
    number = models.CharField("رقم الزيارة", max_length=20, blank=True)
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        verbose_name="المريض",
        related_name="visits",
    )
    appointment = models.OneToOneField(
        Appointment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الموعد",
        related_name="visit",
    )
    doctor = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="الطبيب",
        related_name="medical_visits",
    )
    visit_date = models.DateField("تاريخ الزيارة")
    diagnosis_code = models.CharField("كود التشخيص (ICD)", max_length=32, blank=True)
    diagnosis = models.TextField("التشخيص", blank=True)
    temperature = models.DecimalField("درجة الحرارة", max_digits=4, decimal_places=1, null=True, blank=True)
    pulse = models.PositiveIntegerField("النبض", null=True, blank=True)
    blood_pressure = models.CharField("ضغط الدم", max_length=16, blank=True)
    weight_kg = models.DecimalField("الوزن (كجم)", max_digits=6, decimal_places=2, null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "زيارة"
        verbose_name_plural = "الزيارات"
        ordering = ["-visit_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_medical_visit_number",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.patient} — {self.visit_date}"


class Prescription(models.Model):
    """روشتة زيارة — روشتة واحدة لكل زيارة."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        DISPENSED = "DISPENSED", "تم الصرف"
        PARTIAL = "PARTIAL", "صرف جزئي (أصناف خارجية فقط)"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="prescriptions",
    )
    visit = models.OneToOneField(
        Visit,
        on_delete=models.CASCADE,
        verbose_name="الزيارة",
        related_name="prescription",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "روشتة"
        verbose_name_plural = "الروشتات"
        ordering = ["-id"]

    def __str__(self):
        return f"روشتة زيارة {self.visit.number}"


class PrescriptionLine(models.Model):
    """سطر روشتة — دواء من المخزون (منتج) أو دواء خارجي بالاسم فقط."""

    prescription = models.ForeignKey(
        Prescription,
        on_delete=models.CASCADE,
        verbose_name="الروشتة",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الدواء (من المخزون)",
        related_name="prescription_lines",
    )
    medicine_name = models.CharField("اسم الدواء", max_length=255)
    dosage = models.CharField("الجرعة", max_length=128, blank=True)
    duration = models.CharField("المدة", max_length=128, blank=True)
    quantity = models.DecimalField("الكمية", **QTY, default=Decimal("1"))
    unit_cost = models.DecimalField("تكلفة الوحدة عند الصرف", **MONEY, default=Decimal("0"))
    total_cost = models.DecimalField("إجمالي التكلفة عند الصرف", **MONEY, default=Decimal("0"))
    unit_sale_price = models.DecimalField(
        "سعر البيع عند الصرف",
        **MONEY,
        null=True,
        blank=True,
        help_text="سعر بيع الوحدة وقت الصرف — تُفوتر به الروشتة وإن تغيّر سعر المنتج بعدها؛ فارغ للسطور المصروفة قبل إضافة الحقل.",
    )
    dispensed = models.BooleanField("تم الصرف من المخزون", default=False)
    # تشغيلات صُرفت بلا أي طبقة تكلفة (بيانات قديمة أو استلام خارج محرك
    # التكلفة): تُستهلك من طبقات المخزن العامة مع تسجيل التشغيلة هنا، فلا
    # يمرّ الصرف صامتًا. نفس قاعدة المقاولات (batch_layers_missing).
    batch_layers_missing = models.JSONField("تشغيلات بلا طبقات تكلفة", default=list, blank=True)
    # نفس الحالة كعلم بولياني: JSONField مالوش lookup للطول في Django،
    # فالفلاتر والعدّاد محتاجين عمودًا بسيطًا قابلًا للفهرسة.
    has_missing_batch_layers = models.BooleanField("صُرف بتشغيلة بلا طبقات", default=False, db_index=True)
    external = models.BooleanField("دواء خارجي (يشتريه المريض من الخارج)", default=False)

    class Meta:
        verbose_name = "سطر روشتة"
        verbose_name_plural = "سطور الروشتات"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(product__isnull=True) | models.Q(external=False),
                name="prescription_line_external_has_no_product",
            )
        ]

    def clean(self):
        super().clean()
        if self.product_id and self.external:
            raise ValidationError("الدواء الخارجي لا يرتبط بمنتج من المخزون — ألغِ «خارجي» أو احذف المنتج.")
        # L-030: سطر بكمية صفر (أو سالبة) كان يُقبل ويُفوتر «دواء × 0» بسعر
        # صفر، ثم يوقف صرف الروشتة كلها برسالة متأخرة بعد حفظها. الكمية
        # الموجبة شرط السطر نفسه، فيُرفض عند الإدخال لا عند الصرف.
        if self.quantity is not None and self.quantity <= 0:
            raise ValidationError({"quantity": "كمية الدواء يجب أن تكون أكبر من صفر."})

    def __str__(self):
        return f"{self.medicine_name} × {self.quantity}"


class LabOrder(models.Model):
    """طلب تحليل أو أشعة لزيارة."""

    class Kind(models.TextChoices):
        LAB = "LAB", "تحليل"
        RADIOLOGY = "RADIOLOGY", "أشعة"

    class Status(models.TextChoices):
        ORDERED = "ORDERED", "مطلوب"
        RESULT_READY = "RESULT_READY", "النتيجة جاهزة"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="lab_orders",
    )
    visit = models.ForeignKey(
        Visit,
        on_delete=models.CASCADE,
        verbose_name="الزيارة",
        related_name="lab_orders",
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices, default=Kind.LAB)
    test_name = models.CharField("اسم الفحص", max_length=255)
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ORDERED)
    result_text = models.TextField("النتيجة", blank=True)
    attachment_ref = models.CharField("مرجع المرفق (رابط/مسار)", max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طلب فحص"
        verbose_name_plural = "طلبات الفحوصات"
        ordering = ["-id"]

    def save(self, *args, **kwargs):
        # «النتيجة جاهزة» بلا نص نتيجة ولا مرفق حالة كاذبة تُفوتر
        # فحصًا لم تُسجَّل نتيجته فعلًا.
        if (
            self.status == self.Status.RESULT_READY
            and not (self.result_text or "").strip()
            and not (self.attachment_ref or "").strip()
        ):
            raise ValidationError("لا يمكن اعتبار نتيجة الفحص جاهزة بلا نص نتيجة أو مرفق.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_kind_display()} — {self.test_name}"


class VisitInvoice(NumberedDocumentMixin, models.Model):
    """فاتورة زيارة — فاتورة واحدة لكل زيارة."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="visit_invoices",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        verbose_name="الفرع",
        related_name="visit_invoices",
    )
    visit = models.OneToOneField(
        Visit,
        on_delete=models.PROTECT,
        verbose_name="الزيارة",
        related_name="invoice",
    )
    number = models.CharField("رقم الفاتورة", max_length=20, blank=True)
    invoice_date = models.DateField("تاريخ الفاتورة")
    # بند ٥١: الباقة التي تغطي هذه الزيارة (إن وُجدت). الزيارة المغطاة لا
    # تُحاسب المريض على رسوم الكشف — الإيراد يُعترف به من الباقة عند
    # الاستهلاك، فلا إيراد مزدوج لنفس الخدمة.
    package = models.ForeignKey(
        "PatientPackage",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الباقة المغطية",
        related_name="invoices",
    )
    examination_fee = models.DecimalField("رسوم الكشف", **MONEY, default=Decimal("0"))
    insurance_coverage_pct = models.DecimalField(
        "نسبة تغطية التأمين وقت الترحيل %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
    )
    # M-077: شركة التأمين ووثيقتها وقت الفاتورة. المطالبة كانت تلتقطهما من
    # ملف المريض لحظة التقديم، فلو تغيّر تأمين المريض بين الفاتورة والتقديم
    # حملت المطالبة شركة أخرى غير التي حُسبت بها حصة التأمين.
    insurance_company = models.CharField("شركة التأمين وقت الفاتورة", max_length=128, blank=True)
    insurance_policy_number = models.CharField("رقم وثيقة التأمين وقت الفاتورة", max_length=64, blank=True)
    adjustments_total = models.DecimalField("صافي الإضافات والخصومات", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("ضريبة البنود المرنة", **MONEY, default=Decimal("0"))
    total_amount = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    patient_share = models.DecimalField("حصة المريض", **MONEY, default=Decimal("0"))
    insurance_share = models.DecimalField("حصة التأمين", **MONEY, default=Decimal("0"))
    # بند ٤٧: عملة الوثيقة. المبالغ أعلاه بعملة الفاتورة — ما يراه المريض
    # وتُقدَّم به المطالبة — والقيد والذمم (1100/1120) بالأساسي بسعر الصرف
    # المسجَّل، وفق IAS 21.21 (المعاملة بسعر يومها، والبنود النقدية تُترجم
    # بسعر التسوية). فارغة = العملة الأساسية وسعر الصرف 1، فمافيش تغيير في
    # أي فاتورة قائمة ولا في رقم من أرقامها.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="visit_invoices",
    )
    exchange_rate = models.DecimalField("سعر الصرف", max_digits=14, decimal_places=6, default=Decimal("1"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="visit_invoice",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def base_exchange_rate(self) -> Decimal:
        """سعر صرف الوثيقة إلى الأساسي — 1 لكل فاتورة بعملة الشركة."""
        rate = Decimal(str(self.exchange_rate or 1))
        return rate if rate > 0 else Decimal("1")

    def to_base(self, amount) -> Decimal:
        """مبلغ بعملة الفاتورة → الأساسي بسعرها (قرشين، نصف لأعلى)."""
        value = Decimal(str(amount or 0)) * self.base_exchange_rate
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def base_total_amount(self) -> Decimal:
        return self.to_base(self.total_amount)

    @property
    def base_patient_share(self) -> Decimal:
        return self.to_base(self.patient_share)

    @property
    def base_insurance_share(self) -> Decimal:
        # الباقي من الإجمالي الأساسي، لا حاصل ضرب الحصة: قيد الترحيل
        # مدين 1100 + مدين 1120 = دائن الإيراد، فتقريب كل حصة على حدة
        # يفتح فرق قرش لا يُغلق أبدًا.
        return self.base_total_amount - self.base_patient_share

    class Meta:
        verbose_name = "فاتورة زيارة"
        verbose_name_plural = "فواتير الزيارات"
        ordering = ["-id"]
        constraints = [
            # فهرس جزئي: كل المسودات برقم فارغ، والمرحّلة وحدها تتنافس
            # على الرقم داخل الشركة.
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_medical_visit_invoice_number",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.total_amount}"


class VisitInvoiceLine(models.Model):
    """سطر فاتورة زيارة."""

    class Kind(models.TextChoices):
        EXAMINATION = "EXAMINATION", "كشف"
        LAB = "LAB", "تحليل"
        RADIOLOGY = "RADIOLOGY", "أشعة"
        MEDICINE = "MEDICINE", "دواء"

    invoice = models.ForeignKey(
        VisitInvoice,
        on_delete=models.CASCADE,
        verbose_name="الفاتورة",
        related_name="lines",
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    description = models.CharField("البيان", max_length=255)
    amount = models.DecimalField("المبلغ", **MONEY, default=Decimal("0"))
    # M-080: نسبة تغطية التأمين لهذا البند على حدة (كشف 80%، تجميل 0%).
    # فارغة = تُؤخذ من نسبة المريض وقت الترحيل (بند قديم أو بند لم تُحدَّد
    # نسبته)، فلا يتغير سلوك الفواتير القديمة.
    insurance_coverage_pct = models.DecimalField(
        "نسبة تغطية التأمين للبند %",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
    )
    lab_order = models.ForeignKey(
        LabOrder,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="طلب الفحص",
        related_name="invoice_lines",
    )
    prescription_line = models.ForeignKey(
        PrescriptionLine,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="سطر الروشتة",
        related_name="invoice_lines",
    )

    class Meta:
        verbose_name = "سطر فاتورة زيارة"
        verbose_name_plural = "سطور فواتير الزيارات"
        ordering = ["id"]
        constraints = [
            # طلب فحص واحد لا يُفوتر مرتين: سطر فاتورة واحد له على
            # الأكثر (إعادة الإصدار بعد العكس تستبدل السطور).
            models.UniqueConstraint(
                fields=["lab_order"],
                condition=models.Q(lab_order__isnull=False),
                name="uniq_visit_invoice_line_lab_order",
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.description}: {self.amount}"


class InsuranceOpeningReceivable(models.Model):
    """ذمة تأمين افتتاحية مربوطة بمريض — MED-M5.

    القيد الافتتاحي العام لا يُدخل رصيد 1120: حساب رقابي بلا مستند
    فرعي يعطي ذمة يتيمة لا تُحصَّل ولا تُسوَّى (رصيد 3,000 قعد خمس
    سنوات في المراجعة). هذه الوثيقة تُرحّل الرصيد السابق لكل مريض/
    شركة تأمين بقيد مدين 1120 / دائن 3100، فيبقى الرصيد مسمّى وصاحبُه
    معروفًا وقابلًا للتحصيل والتسوية.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        PARTIALLY_COLLECTED = "PARTIALLY_COLLECTED", "محصّل جزئيًا"
        SETTLED = "SETTLED", "مسوّاة بالكامل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="insurance_opening_receivables",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        verbose_name="الفرع",
        related_name="insurance_opening_receivables",
    )
    patient = models.ForeignKey(
        Patient,
        on_delete=models.PROTECT,
        verbose_name="المريض",
        related_name="insurance_opening_receivables",
    )
    insurance_company = models.CharField("شركة التأمين", max_length=180)
    policy_number = models.CharField("رقم الوثيقة", max_length=64, blank=True)
    amount = models.DecimalField("المبلغ", **MONEY)
    # M5 (دفعة ٣): المحصَّل من الذمة الافتتاحية — بلا مسار تحصيل كانت
    # الذمة تبقى مدينة للأبد أو تُسوّى بقيد يدوي بلا ربط بالوثيقة.
    collected_amount = models.DecimalField("المحصَّل", **MONEY, default=Decimal("0"))
    as_of_date = models.DateField("تاريخ الرصيد")
    status = models.CharField("الحالة", max_length=20, choices=Status.choices, default=Status.POSTED)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الرصيد الافتتاحي",
        related_name="insurance_opening_receivables",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="insurance_opening_receivables",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def remaining_amount(self):
        return self.amount - self.collected_amount

    class Meta:
        verbose_name = "ذمة تأمين افتتاحية"
        verbose_name_plural = "ذمم التأمين الافتتاحية"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="medical_ins_opening_amount_pos"),
        ]

    def __str__(self):
        return f"{self.patient} — {self.insurance_company} — {self.amount}"


class VisitPayment(models.Model):
    """تحصيل من فاتورة زيارة — من المريض أو من التأمين."""

    class Kind(models.TextChoices):
        PATIENT = "PATIENT", "من المريض"
        INSURANCE = "INSURANCE", "من التأمين"

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="visit_payments",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        verbose_name="الفرع",
        related_name="visit_payments",
    )
    invoice = models.ForeignKey(
        VisitInvoice,
        on_delete=models.PROTECT,
        verbose_name="الفاتورة",
        related_name="payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="visit_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="visit_payment",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="visit_payment_reversal",
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices, default=Kind.PATIENT)
    payment_date = models.DateField("تاريخ التحصيل")
    amount = models.DecimalField("المبلغ", **MONEY, default=Decimal("0"))
    # بند ٤٧: تحصيل فاتورة أجنبية. المبلغ أعلاه بعملة الفاتورة (هو ما
    # يُقاصّ من حصة المريض/التأمين)، وbase_amount هو ما دخل الخزينة
    # بالأساسي بسعر يوم التحصيل. فارغان = تحصيل بعملة الشركة فالمبلغ
    # نفسه بالأساسي (كل التحصيلات القائمة).
    exchange_rate = models.DecimalField("سعر صرف التحصيل", max_digits=14, decimal_places=6, null=True, blank=True)
    base_amount = models.DecimalField("المبلغ بالأساسي", **MONEY, null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تحصيل زيارة"
        verbose_name_plural = "تحصيلات الزيارات"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} — فاتورة {self.invoice.number}"


class InsuranceClaimQuerySet(models.QuerySet):
    """يمنع إعادة ربط المطالبة بفاتورة أخرى عبر التحديث الجماعي."""

    def update(self, **kwargs):
        if "invoice" in kwargs or "invoice_id" in kwargs:
            raise ValidationError("فاتورة مطالبة التأمين لا يمكن تغييرها بعد إنشاء المطالبة.")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if "invoice" in fields or "invoice_id" in fields:
            raise ValidationError("فاتورة مطالبة التأمين لا يمكن تغييرها بعد إنشاء المطالبة.")
        return super().bulk_update(objs, fields, batch_size=batch_size)


class InsuranceClaim(NumberedDocumentMixin, models.Model):
    """مطالبة تأمين على فاتورة زيارة — مطالبة واحدة لكل فاتورة.

    الفاتورة ثابتة منذ الإنشاء: التقديم والقرار وقيد إعادة التصنيف
    والتحصيلات كلها تخص فاتورة بعينها، فإعادة الربط بفاتورة مريض آخر
    تفصل المطالبة عن قيودها وتحصيلاتها. التصحيح يكون بإلغاء/عكس
    المسار القائم وإنشاء مطالبة جديدة على الفاتورة الصحيحة، لا بنقل
    المطالبة نفسها.
    """

    objects = InsuranceClaimQuerySet.as_manager()

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّمة"
        APPROVED = "APPROVED", "معتمَدة"
        PARTIALLY_APPROVED = "PARTIALLY_APPROVED", "معتمَدة جزئيًا"
        REJECTED = "REJECTED", "مرفوضة"
        DISPUTED = "DISPUTED", "معترَض عليها"
        SETTLED = "SETTLED", "مسوَّاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="insurance_claims",
    )
    invoice = models.OneToOneField(
        VisitInvoice,
        on_delete=models.PROTECT,
        verbose_name="الفاتورة",
        related_name="insurance_claim",
    )
    number = models.CharField("رقم المطالبة", max_length=20, blank=True)
    insurance_company = models.CharField("شركة التأمين", max_length=128, blank=True)
    policy_number = models.CharField("رقم الوثيقة", max_length=64, blank=True)
    claimed_amount = models.DecimalField("المبلغ المطالَب به", **MONEY, default=Decimal("0"))
    approved_amount = models.DecimalField("المبلغ المعتمَد", **MONEY, null=True, blank=True)
    status = models.CharField("الحالة", max_length=20, choices=Status.choices, default=Status.DRAFT)
    submitted_date = models.DateField("تاريخ التقديم", null=True, blank=True)
    decision_date = models.DateField("تاريخ القرار", null=True, blank=True)
    decision_notes = models.TextField("ملاحظات القرار", blank=True)
    # دورة المتابعة بعد القرار: عدد مرات إعادة التقديم + تاريخ التسوية.
    resubmission_count = models.PositiveIntegerField("عدد مرات إعادة التقديم", default=0)
    settlement_date = models.DateField("تاريخ التسوية", null=True, blank=True)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد إعادة التصنيف (المرفوض على المريض)",
        related_name="insurance_claim",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مطالبة تأمين"
        verbose_name_plural = "مطالبات التأمين"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_medical_insurance_claim_number",
            ),
        ]

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if self.pk and (update_fields is None or "invoice" in update_fields or "invoice_id" in update_fields):
            original_invoice_id = type(self).objects.filter(pk=self.pk).values_list("invoice_id", flat=True).first()
            if original_invoice_id is not None and original_invoice_id != self.invoice_id:
                raise ValidationError("فاتورة مطالبة التأمين لا يمكن تغييرها بعد إنشاء المطالبة.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.get_status_display()}"


class MedicalInvoiceAdjustmentItem(models.Model):
    """بند إضافة/خصم مرن خاص بمريض على فواتير الزيارات."""

    class Kind(models.TextChoices):
        ADDITION = "ADDITION", "إضافة"
        DEDUCTION = "DEDUCTION", "خصم"

    class CalcType(models.TextChoices):
        FIXED = "FIXED", "مبلغ ثابت"
        PERCENT = "PERCENT", "نسبة من قيمة الفاتورة قبل الضريبة"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="medical_adjustment_items")
    patient = models.ForeignKey(
        Patient, on_delete=models.CASCADE, verbose_name="المريض", related_name="medical_adjustment_items"
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    calc_type = models.CharField("طريقة الحساب", max_length=12, choices=CalcType.choices, default=CalcType.FIXED)
    value = models.DecimalField("القيمة", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="medical_adjustment_items",
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    apply_by_default = models.BooleanField("يُطبق افتراضيًا", default=False)
    is_active = models.BooleanField("نشط", default=True)
    sort_order = models.PositiveIntegerField("الترتيب", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "بند إضافة/خصم فاتورة طبية"
        verbose_name_plural = "بنود إضافات وخصومات الفواتير الطبية"
        ordering = ["patient__name", "sort_order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="medical_adj_item_value_nonneg"),
            models.CheckConstraint(condition=models.Q(tax_rate__gte=0), name="medical_adj_item_tax_nonneg"),
        ]


class MedicalInvoiceAdjustment(models.Model):
    """لقطة بند مطبق على فاتورة زيارة — لا تتغير بتعديل التعريف."""

    invoice = models.ForeignKey(VisitInvoice, on_delete=models.CASCADE, related_name="adjustments")
    item = models.ForeignKey(MedicalInvoiceAdjustmentItem, on_delete=models.PROTECT, related_name="applied_adjustments")
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=MedicalInvoiceAdjustmentItem.Kind.choices)
    amount = models.DecimalField("المبلغ", **MONEY)
    account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, related_name="applied_medical_adjustments"
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إضافة/خصم مطبق على فاتورة طبية"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "item"], name="uniq_medical_adj_invoice_item"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="medical_adj_amount_nonneg"),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.kind == MedicalInvoiceAdjustmentItem.Kind.ADDITION else -self.amount

    @property
    def signed_tax(self):
        from decimal import ROUND_HALF_UP

        tax = (self.amount * self.tax_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return tax if self.kind == MedicalInvoiceAdjustmentItem.Kind.ADDITION else -tax


# ---------------------------------------------------------------------------
# بند ٥١ — باقات المرضى وسلف المرضى ومخصص مطالبات التأمين
# ---------------------------------------------------------------------------


class MedicalPackage(models.Model):
    """تعريف باقة: عدد زيارات (أو خدمات) بسعر مقطوع.

    الباقة التزام أداء واحد بسعر واحد: المريض يدفع السعر كاملًا عند الشراء
    وتُقدَّم الخدمة زيارة بعد زيارة. لذلك لا تُعترف بالإيراد عند البيع،
    بل عند كل استهلاك (انظر PatientPackageConsumption).
    """

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="medical_packages"
    )
    name = models.CharField("اسم الباقة", max_length=128)
    description = models.CharField("الوصف", max_length=255, blank=True)
    # عدد الوحدات المشمولة (زيارات/جلسات/خدمات). كل استهلاك يخصم وحدة.
    visits_included = models.PositiveSmallIntegerField("عدد الزيارات المشمولة")
    price = models.DecimalField("سعر الباقة", **MONEY)
    # صلاحية بالأيام من تاريخ الشراء. فارغة = بلا انتهاء.
    validity_days = models.PositiveSmallIntegerField("الصلاحية (أيام)", null=True, blank=True)
    revenue_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الإيراد",
        related_name="medical_packages",
    )
    is_active = models.BooleanField("نشطة", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "باقة علاجية"
        verbose_name_plural = "الباقات العلاجية"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="uq_medical_package_name"),
            models.CheckConstraint(condition=models.Q(visits_included__gt=0), name="ck_medical_package_visits_gt_zero"),
            models.CheckConstraint(condition=models.Q(price__gte=0), name="ck_medical_package_price_nonneg"),
        ]

    def __str__(self):
        return f"{self.name} — {self.visits_included} زيارة / {self.price}"


class MedicalSettings(models.Model):
    """سياسة الموديول الطبي على مستوى الشركة.

    سياسة انتهاء الباقة تحدد ما يحدث لمتبقي باقة انتهت صلاحيتها وهي فعّالة:
    `revenue` (الافتراضي) تعترف بالمتبقي إيرادًا على حساب «إيرادات باقات
    منتهية» وتصفّر الالتزام 2145، و`none` تتركه التزامًا حتى يقرر المستخدم.
    الرد النقدي ليس سياسة تلقائية أبدًا: أي مال خارج قرار يدوي صريح.
    """

    class PackageExpiryPolicy(models.TextChoices):
        REVENUE = "revenue", "اعتراف إيراد عند الانتهاء (الافتراضي)"
        NONE = "none", "لا شيء — يبقى التزامًا حتى قرار يدوي"

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        related_name="medical_settings",
        verbose_name="الشركة",
    )
    package_expiry_policy = models.CharField(
        "سياسة انتهاء الباقة",
        max_length=16,
        choices=PackageExpiryPolicy.choices,
        default=PackageExpiryPolicy.REVENUE,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إعدادات الموديول الطبي"
        verbose_name_plural = "إعدادات الموديول الطبي"

    def __str__(self):
        return f"إعدادات طبية — {self.company_id}"


class PatientPackage(NumberedDocumentMixin, models.Model):
    """باقة مشتراة لمريض: إيراد مقدم (2145) يُستهلك زيارة بزيارة.

    القيد عند الشراء: مدين الخزينة / دائن 2145 إيرادات مقدمة من المرضى —
    التزام لا إيراد، فالباقة لم تُقدَّم بعد. وكل استهلاك: مدين 2145 /
    دائن 4310 بقيمة الوحدة، فالإيراد يُعترف به عند تقديم الخدمة فعلًا
    (المعيار: الإيراد عند نقل الخدمة، لا عند القبض).

    قيمة الوحدة = السعر ÷ عدد الزيارات، والباقي غير القابل للقسمة يُحمَّل
    على آخر استهلاك، فيصل مجموع المعترف به إلى السعر بالقرش تمامًا
    ويُصفَّر الالتزام عند آخر زيارة.
    """

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشطة"
        EXHAUSTED = "EXHAUSTED", "مستهلكة بالكامل"
        EXPIRED = "EXPIRED", "منتهية الصلاحية"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="patient_packages"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.PROTECT, verbose_name="الفرع", related_name="patient_packages"
    )
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, verbose_name="المريض", related_name="packages")
    package = models.ForeignKey(MedicalPackage, on_delete=models.PROTECT, verbose_name="الباقة", related_name="sales")
    number = models.CharField("رقم الباقة", max_length=32, blank=True)
    purchase_date = models.DateField("تاريخ الشراء")
    price = models.DecimalField("السعر المدفوع", **MONEY)
    # لقطة من تعريف الباقة وقت الشراء: تعديل التعريف لاحقًا لا يغيّر
    # باقة مشتراة ولا رصيدها.
    visits_included = models.PositiveSmallIntegerField("الزيارات المشمولة")
    visits_used = models.PositiveSmallIntegerField("الزيارات المستهلكة", default=0)
    expires_on = models.DateField("تنتهي في", null=True, blank=True)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="patient_packages",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="patient_package",
    )
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الإيراد المقدم",
        related_name="patient_package_ledger_accounts",
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد البيع",
        related_name="patient_package",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "باقة مشتراة لمريض"
        verbose_name_plural = "الباقات المشتراة للمرضى"
        ordering = ["-purchase_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_medical_patient_package_number",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.patient} — {self.package}"

    @property
    def remaining_visits(self) -> int:
        return max(int(self.visits_included) - int(self.visits_used), 0)

    @property
    def consumed_value(self) -> Decimal:
        # القيمة المستهلكة تُقرأ من الكاش حين تكون الاستهلاكات
        # prefetched، وإلا فكل صف في قائمة الباقات بيعمل استعلام لوحده
        # (الشاشة على ٢٠٠ باقة كانت هتولّد ٢٠٠ استعلام).
        cached = getattr(self, "_prefetched_objects_cache", {}).get("consumptions")
        if cached is not None:
            return sum((row.amount for row in cached if not row.reversed), Decimal("0"))
        return sum(
            (row.amount for row in self.consumptions.filter(reversed=False)),
            Decimal("0"),
        )

    @property
    def remaining_value(self) -> Decimal:
        return (Decimal(self.price) - Decimal(self.consumed_value)).quantize(Decimal("0.01"))

    def is_usable_on(self, day) -> bool:
        if self.status != PatientPackage.Status.ACTIVE:
            return False
        if self.remaining_visits <= 0:
            return False
        return self.expires_on is None or day <= self.expires_on


class PatientPackageConsumption(models.Model):
    """استهلاك زيارة من باقة: مدين 2145 / دائن الإيراد.

    الاستهلاك هو لحظة الاعتراف بالإيراد: الباقة المدفوعة تصبح إيرادًا
    بقيمة الوحدة عند تقديم الخدمة، لا قبلها.
    """

    patient_package = models.ForeignKey(
        PatientPackage, on_delete=models.PROTECT, verbose_name="الباقة المشتراة", related_name="consumptions"
    )
    sequence = models.PositiveSmallIntegerField("ترتيب الاستهلاك")
    visit = models.ForeignKey(
        Visit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الزيارة",
        related_name="package_consumptions",
    )
    invoice = models.OneToOneField(
        VisitInvoice,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فاتورة الزيارة",
        related_name="package_consumption",
    )
    consumption_date = models.DateField("تاريخ الاستهلاك")
    amount = models.DecimalField("قيمة الوحدة المعترف بها", **MONEY)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="patient_package_consumption",
    )
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأه"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استهلاك زيارة من باقة"
        verbose_name_plural = "استهلاكات الباقات"
        ordering = ["patient_package", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["patient_package", "sequence"], name="uq_patient_package_consumption_sequence"
            ),
        ]

    def __str__(self):
        return f"{self.patient_package.number} — استهلاك {self.sequence}: {self.amount}"


class PatientAdvance(NumberedDocumentMixin, models.Model):
    """دفعة مقدمة من مريض قبل وجود فاتورة — التزام إيراد مقدم (2145).

    نفس نمط سلف العملاء في retail (CustomerAdvance): مستند مستقل يُرحّل
    مدين الخزينة / دائن 2145، ولا يمس ذمم المرضى (1100) ولا الإيراد.
    وتُستهلك الدفعة بإحدى طريقتين فقط:
    - تخصيص على فاتورة زيارة (PatientAdvanceAllocation): مدين 2145 /
      دائن 1100 — يسدّد ذمة الفاتورة بلا إيراد جديد.
    - رد للمريض (PatientAdvanceRefund): مدين 2145 / دائن الخزينة.
    والرصيد المتبقي = المبلغ − المخصص − المردود.
    """

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        PARTIALLY_ALLOCATED = "PARTIALLY_ALLOCATED", "مخصصة جزئيًا على فواتير"
        ALLOCATED = "ALLOCATED", "مخصصة بالكامل على فواتير"
        PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "مردود منها جزئيًا"
        REFUNDED = "REFUNDED", "مردودة بالكامل"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="patient_advances"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.PROTECT, verbose_name="الفرع", related_name="patient_advances"
    )
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, verbose_name="المريض", related_name="advances")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="patient_advances",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="patient_advance",
    )
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="patient_advance_ledger_accounts",
    )
    number = models.CharField("رقم السلفة", max_length=32, blank=True)
    advance_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    allocated_amount = models.DecimalField("المخصص على فواتير", default=Decimal("0"), **MONEY)
    refunded_amount = models.DecimalField("المردود للمريض", default=Decimal("0"), **MONEY)
    status = models.CharField("الحالة", max_length=24, choices=Status.choices, default=Status.OPEN)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة مقدمة من مريض"
        verbose_name_plural = "الدفعات المقدمة من المرضى"
        ordering = ["-advance_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_medical_patient_advance_number",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.amount}"

    @property
    def remaining_amount(self) -> Decimal:
        return (Decimal(self.amount) - Decimal(self.allocated_amount) - Decimal(self.refunded_amount)).quantize(
            Decimal("0.01")
        )


class PatientAdvanceAllocation(models.Model):
    """تخصيص سلفة مريض على فاتورة زيارة: مدين 2145 / دائن 1100.

    الربط المحاسبي الفعلي بمبلغ وقيد — لا حقل مرجعي: تخصيص 1,000 على
    فاتورة 1,000 يُطفئ التزام 2145 ويسدّد ذمة 1100 بلا إيراد جديد
    (الإيراد عُترف به في قيد الفاتورة مرة واحدة).
    """

    class Origin(models.TextChoices):
        AUTO = "AUTO", "تلقائي عند ترحيل الفاتورة"
        MANUAL = "MANUAL", "يدوي من المحاسب"

    advance = models.ForeignKey(
        PatientAdvance, on_delete=models.PROTECT, verbose_name="السلفة", related_name="allocations"
    )
    invoice = models.ForeignKey(
        VisitInvoice, on_delete=models.PROTECT, verbose_name="الفاتورة", related_name="advance_allocations"
    )
    amount = models.DecimalField("المبلغ المخصص", **MONEY)
    # فاتورة أجنبية: المبلغ الأجنبي المسدد (بعملة الفاتورة) وأصله وقيمته
    # الدفترية بالأساسي — بلا الثلاثة يبقى رصيد 1100 الأجنبي كاملًا بعد
    # سداد جزء منه، ويظهر المريض مدينًا رغم سداده من سلفته.
    settled_fc = models.DecimalField("المبلغ الأجنبي المسدد", null=True, blank=True, **MONEY)
    settled_base = models.DecimalField("المسدد بالأساسي (المستحق الأصلي)", null=True, blank=True, **MONEY)
    carrying_settled = models.DecimalField("القيمة الدفترية للجزء المسدد", null=True, blank=True, **MONEY)
    allocation_date = models.DateField("تاريخ التخصيص")
    origin = models.CharField("مصدر التخصيص", max_length=8, choices=Origin.choices, default=Origin.AUTO)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="patient_advance_allocation",
    )
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تخصيص سلفة مريض على فاتورة"
        verbose_name_plural = "تخصيصات سلف المرضى"
        ordering = ["-allocation_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} ← {self.invoice.number or self.invoice.pk}: {self.amount}"


class PatientAdvanceRefund(models.Model):
    """رد جزئي/كلي من سلفة مريض: مدين 2145 / دائن الخزينة.

    السقف هو الرصيد غير المخصص وغير المردود، فيبقى الالتزام المتبقي قائمًا.
    """

    advance = models.ForeignKey(PatientAdvance, on_delete=models.PROTECT, verbose_name="السلفة", related_name="refunds")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT, verbose_name="حساب الخزينة/البنك"
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="patient_advance_refund",
    )
    amount = models.DecimalField("المبلغ المردود", **MONEY)
    refund_date = models.DateField("تاريخ الرد")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="patient_advance_refund",
    )
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأه"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "رد من سلفة مريض"
        verbose_name_plural = "ردود سلف المرضى"
        ordering = ["-refund_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} — رد {self.amount}"


class ClaimsProvision(models.Model):
    """مخصص مطالبات التأمين (بند ٥١): تقدير المطالبات المشكوك في تحصيلها.

    القيد: مدين 6490 مصروف مخصص / دائن 2150 مخصص. الوثيقة تحفظ أساس
    الحساب (رصيد 1120 المفتوح في التاريخ) والنسبة والمخصص المستهدف،
    فالرقم قابل للشرح والمراجعة لا مجرد قيد بلا مستند. إعادة التقدير
    ترحّل الفرق وحده (زيادة أو تخفيضًا)، فلا يتضاعف المخصص بتكرار
    التشغيل.
    """

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="claims_provisions"
    )
    as_of_date = models.DateField("بتاريخ")
    basis_amount = models.DecimalField("أساس الحساب (ذمم التأمين المفتوحة)", **MONEY)
    pct = models.DecimalField("نسبة المخصص %", max_digits=6, decimal_places=2)
    target_amount = models.DecimalField("المخصص المستهدف", **MONEY)
    posted_amount = models.DecimalField("الفرق المرحّل", **MONEY)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="claims_provision",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأه"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مخصص مطالبات تأمين"
        verbose_name_plural = "مخصصات مطالبات التأمين"
        ordering = ["-as_of_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "as_of_date"], name="uq_claims_provision_date"),
            models.CheckConstraint(condition=models.Q(pct__gte=0), name="ck_claims_provision_pct_nonneg"),
        ]

    def __str__(self):
        return f"{self.as_of_date} — {self.target_amount} ({self.pct}%)"
