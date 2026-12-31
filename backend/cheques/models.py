"""نماذج الشيكات (الآجلة): سجل شيكات واردة (من عملاء) وصادرة (لموردين).

الشيك عند تسجيله وعدٌ فقط — لا يرحّل أي قيد. الأثر المحاسبي يحدث
عند التحصيل/الصرف فقط، وعند ارتداد شيك محصَّل يُعكَس مستند التحصيل/
الصرف من مساره المخصص (reverse_customer_receipt / reverse_supplier_payment)
فيبقى محفوظًا بحالة REVERSED مع تخصيصاته، والشيك نفسه + سجل التدقيق
يحفظان الأثر — لا شطب صامت أبدًا).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from core.clock import today as clock_today


class Cheque(models.Model):
    """شيك واحد: وارد من عميل أو صادر لمورّد."""

    class Kind(models.TextChoices):
        RECEIVED = "RECEIVED", "وارد (من عميل)"
        ISSUED = "ISSUED", "صادر (لمورّد)"

    class Status(models.TextChoices):
        PENDING = "PENDING", "بانتظار الاستحقاق"
        # الشيك المودع في البنك قبل التحصيل: خرج من يد المحاسب ولم يدخل
        # النقد بعد. حالة بين الانتظار والتحصيل بلا أي أثر محاسبي.
        UNDER_COLLECTION = "UNDER_COLLECTION", "مودع للتحصيل"
        DUE = "DUE", "مستحق"
        CLEARED = "CLEARED", "مصفّى"
        BOUNCED = "BOUNCED", "مرتد"
        CANCELLED = "CANCELLED", "ملغى"
        # بند ٤٩: إيقاف صرف — الشيك الصادر لم يُصرف ولن يُصرف حتى يُلغى
        # الإيقاف. حالة مستقلة عن الإلغاء: الالتزام قائم والورقة موجودة.
        STOPPED = "STOPPED", "إيقاف صرف"
        # بند ٤٩: تحصيل جزئي — جزء من قيمة الورقة حُصّل/صُرف، والباقي
        # ما زال مستحقًا عليها.
        PARTIAL = "PARTIAL", "محصّل جزئيًا"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cheques",
    )
    # فرع الشيك: أساس عزل قوائم الشيكات وإجراءاتها (تحصيل/ارتداد/
    # إلغاء). الشيكات القديمة بلا فرع (null) تبقى ظاهرة في كل
    # الفروع كبقية المستندات القديمة، والشيك الجديد يُنسب لفرع منشئه.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="cheques",
    )
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    cheque_number = models.CharField("رقم الشيك", max_length=64)
    bank_name = models.CharField("البنك المسحوب عليه", max_length=255)
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    # بند ٤٩: مجموع ما حُصّل/صُرف من هذه الورقة عبر كل إيصالاتها.
    # `amount` يبقى قيمة الورقة نفسها (ورقة ١٠,٠٠٠ تُحصَّل ٦,٠٠٠ تبقى
    # ١٠,٠٠٠ والفرق مستحق) — لا يُنقص المبلغ فيضيع أصل الورقة.
    collected_amount = models.DecimalField(
        "المبلغ المحصَّل/المصروف",
        max_digits=15,
        decimal_places=2,
        default=Decimal("0"),
    )
    issue_date = models.DateField("تاريخ الإصدار")
    due_date = models.DateField("تاريخ الاستحقاق")
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="cheques",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="cheques",
    )
    # ربط اختياري بفاتورة (مرجع بشري + معرّف؛ بلا قيد خارجي حتى لا
    # يرتبط موديول النواة هذا بموديولات النشاط).
    related_invoice_id = models.PositiveIntegerField(
        "معرّف الفاتورة المرتبطة",
        null=True,
        blank=True,
    )
    related_invoice_number = models.CharField(
        "رقم الفاتورة المرتبطة",
        max_length=64,
        blank=True,
    )
    # بند ٤١ (إعادة فحص ٢٤ ديسمبر): الشيك الصادر لمورّد شحنة استيراد كان بلا
    # أي إشارة لشحنتها — ربط دفعة المورّد بالشحنة موجود، والشيك نفسه لا
    # يعرفها فلا تُقرأ من المستند. رقم + معرّف بنفس نمط الفاتورة (بلا قيد
    # خارجي حتى لا يرتبط موديول النواة هذا بموديولات النشاط).
    related_shipment_id = models.PositiveIntegerField(
        "معرّف الشحنة المرتبطة",
        null=True,
        blank=True,
    )
    related_shipment_number = models.CharField(
        "رقم الشحنة المرتبطة",
        max_length=64,
        blank=True,
    )
    # بند ٣٣: عملة الشيك وسعر صرفه وقيمته الأجنبية. الشيك الأجنبي كان
    # يُسجَّل بمبلغ محلي فقط، والمبلغ الأجنبي يعيش على سطر التوزيع وحده —
    # فلا يعرف مستند الشيك عملته ولا سعره، ولا يمكن تسجيل شيك بلا فاتورة
    # أجنبية تحمل قيمته. `amount` يبقى القيمة بالعملة المحلية (أساس كل
    # التقارير والقيود)، وهذه الحقول تصف الورقة نفسها.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عملة الشيك",
        related_name="cheques",
    )
    exchange_rate = models.DecimalField(
        "سعر الصرف",
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
    )
    amount_fc = models.DecimalField(
        "المبلغ بعملة الشيك",
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
    )
    # سعر صرف التحصيل الفعلي: الشيك الأجنبي يُحصَّل بسعر يوم التحصيل لا
    # بسعر تسجيله، والفرق بين القيمة الدفترية وما دخل البنك فعلًا فرق صرف
    # محقق — يروح حسابه (4710/5710) لا الصندوق. فارغ = حُصّل بسعر التسجيل
    # فلا فرق (سلوك الشيكات القديمة كما هو).
    clearance_rate = models.DecimalField(
        "سعر صرف التحصيل",
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
    )
    # حركة فرق الصرف المرحّلة مع التحصيل — تُعكس معه فيبقى البنك صحيحًا.
    clearance_fx_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cheque_clearance_fx",
        verbose_name="حركة فرق صرف التحصيل",
    )

    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    # نتيجة فحص «هل وقع تخصيص فعلي على الفاتورة المربوطة؟» وقت التحصيل/
    # الصرف: True = الشيك يحمل رقم فاتورة لم تُخصَّص لها أي دفعة.
    # None = لم يُقيَّم (شيك لم يُحصَّل، أو شيك قديم قبل الحقل).
    invoice_link_mismatch = models.BooleanField(
        "ربط الفاتورة لا يطابق التخصيص",
        null=True,
        blank=True,
    )
    # حساب البنك المستخدم عند التحصيل/الصرف (يُحدَّد عند التسجيل أو عند
    # التحصيل) — يجب أن يكون من نوع بنك.
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب البنك",
        related_name="cheques",
    )
    # قيد التحصيل/الصرف + قيد عكسه عند الارتداد (بعد التحصيل).
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد التحصيل/الصرف",
        related_name="cleared_cheques",
    )
    # قيد «شيكات برسم التحصيل» عند الإيداع في البنك: مدين 1130 / دائن
    # ذمة الطرف (أو أوراق قبض للشيك المؤجل). قيد واحد بلا أي سطر على
    # البنك — يُعكس عند سحب الإيداع أو الارتداد قبل التحصيل.
    under_collection_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد شيكات برسم التحصيل",
        related_name="under_collection_cheques",
    )
    reversal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الارتداد",
        related_name="bounced_cheques",
    )
    # معرّفات إيصال التحصيل / دفعة المورّد الناتجة عن التحصيل
    # (أرقام فقط بلا قيد خارجي؛ تبقى بعد الارتداد للإشارة إلى المستند
    # المعكوس وتخصيصاته — العكس عبر مسار المستند نفسه لا حذفًا).
    clearance_receipt_id = models.PositiveIntegerField(
        "إيصال التحصيل",
        null=True,
        blank=True,
    )
    clearance_payment_id = models.PositiveIntegerField(
        "دفعة المورّد",
        null=True,
        blank=True,
    )
    # بند 44: الشيك الصادر المؤجل يُرحَّل عند الإصدار (مدين 2000 / دائن
    # 2105) بدل انتظار التحصيل. الحقلان يحفظان أثر الإصدار لعكسه عند
    # الإلغاء أو الارتداد قبل التحصيل — بلا حفظهما يبقى قيد الإصدار
    # معلّقًا على شيك لم يُصرف أبدًا.
    post_dated_issue_payment_id = models.PositiveIntegerField(
        "دفعة إصدار الشيك المؤجل",
        null=True,
        blank=True,
    )
    post_dated_receipt_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد استلام الشيك الوارد المؤجل",
        related_name="post_dated_received_cheques",
    )

    # بند ٢ و٣ (حرج طبي): طرف الشيك. شيك المريض وشيك شركة التأمين كانا
    # يُقيَّدان دائنًا 1100 (ذمم العملاء) دائمًا، فذمة الزيارة وذمة التأمين
    # تبقى مفتوحة رغم التحصيل ويُقبل تحصيل ثانٍ — تحصيل مزدوج صامت.
    # PATIENT: قيد الاستلام دائن 1100 (حصة المريض)، والتحصيل يسوّي فاتورة
    # الزيارة. INSURANCE: قيد الاستلام دائن 1120 (ذمة شركات التأمين)،
    # والتحصيل يسوّي المطالبة المعتمدة.
    class PartyType(models.TextChoices):
        CUSTOMER = "CUSTOMER", "عميل"
        PATIENT = "PATIENT", "مريض"
        INSURANCE = "INSURANCE", "شركة تأمين"

    party_type = models.CharField(
        "نوع الطرف",
        max_length=12,
        choices=PartyType.choices,
        default=PartyType.CUSTOMER,
    )
    # فاتورة الزيارة المرتبطة (رقم + معرّف؛ بلا قيد خارجي حتى لا يرتبط
    # موديول النواة هذا بموديولات النشاط، مثل related_invoice_id).
    medical_invoice_id = models.PositiveIntegerField(
        "معرّف فاتورة الزيارة",
        null=True,
        blank=True,
    )
    medical_invoice_number = models.CharField(
        "رقم فاتورة الزيارة",
        max_length=64,
        blank=True,
    )

    # بند ٢٢٧: تصنيف تخصيص الشيك الوارد — فواتير محددة أم رصيد العميل
    # المعلن. العمود يجعل النوع ظاهرًا في السجل بدل تخمينه من غياب الخطة:
    # 1100 بلا تصنيف كان يترك الأعمار والدفتر يقولان رقمين مختلفين.
    class AllocationMode(models.TextChoices):
        INVOICES = "INVOICES", "فواتير محددة"
        BALANCE = "BALANCE", "رصيد العميل"

    allocation_mode = models.CharField(
        "تصنيف التخصيص",
        max_length=12,
        choices=AllocationMode.choices,
        blank=True,
        default="",
    )
    # جديد٤: كل قيود زوج إصدار المؤجل عبر دوراته (وسيط + دفعة مورد) —
    # لا تُمسح عند محو الإصدار، حتى تستبعدها التسوية البنكية دائمًا.
    post_dated_issue_entry_ids = models.JSONField(
        "قيود إصدار الشيك المؤجل (سجل دائم)",
        default=list,
        blank=True,
    )
    post_dated_interim_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الشيك المؤجل الوسيط",
        related_name="post_dated_cheques",
    )
    # الشيك البديل (M-013): الشيك المرتد أو الملغى يُستبدل بشيك جديد من
    # العميل/المورّد، والربط بينهما مستند. بلا ربط كان البديل يظهر شيكًا
    # مستقلًا والأصل يبقى مرتدًا بلا أثر لما حلّ محله.
    replaces = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="يستبدل الشيك",
        related_name="replaced_by",
    )
    notes = models.TextField("ملاحظات", blank=True)
    cleared_at = models.DateTimeField("وقت التحصيل/الصرف", null=True, blank=True)
    # TRE-10: التاريخ التجاري للإجراء منفصل عن وقت الإدخال. التقارير
    # والأعمار تحتاج يوم التحصيل/الارتداد الذي وقع فعلًا (قد يُدخل
    # متأخرًا)، والتدقيق يحتاج وقت الإدخال — الحقلان القديمان
    # (cleared_at/bounced_at) يبقيان وقت الإدخال، وهذان تاريخ العمل.
    cleared_date = models.DateField("تاريخ التحصيل/الصرف", null=True, blank=True)
    bounced_date = models.DateField("تاريخ الارتداد", null=True, blank=True)
    # تاريخ إيداع الشيك في البنك للتحصيل — تاريخ عمل لا يرحّل شيئًا،
    # ويُثبت متى خرج الشيك من الدرج.
    deposit_date = models.DateField("تاريخ الإيداع", null=True, blank=True)
    # الإيداع الثاني بعد الارتداد لا يكتب فوق تاريخ الإيداع الأول:
    # deposit_date يبقى آخر إيداع، وهذا يبقى أول مرة خرج فيها الشيك.
    first_deposit_date = models.DateField("تاريخ أول إيداع", null=True, blank=True)
    bounced_at = models.DateTimeField("وقت الارتداد", null=True, blank=True)
    # سبب وتاريخ إجراء الارتداد/الإلغاء: إجراء يغيّر مصير ورقة دفع، فلا
    # يمر بلا سبب مكتوب ولا بتاريخ عمل. كان الشيك يُعلَّم مرتدًا/ملغى
    # بزر واحد بلا تبرير، ونفس الرقم يبقى محجوزًا للأبد بعد الإلغاء.
    bounce_reason = models.CharField("سبب الارتداد", max_length=255, blank=True, default="")
    cancel_reason = models.CharField("سبب الإلغاء", max_length=255, blank=True, default="")
    action_date = models.DateField("تاريخ إجراء الارتداد/الإلغاء", null=True, blank=True)
    # تاريخ الإلغاء وحده (action_date يحمل الارتداد أيضًا، فيُكتب فوقه عند
    # الإلغاء التالي). التقارير بتاريخ التقرير تقرأ هذا الحقل: شيك أُلغي في
    # نوفمبر كان يسقط من تقرير سبتمبر بمجرد فلتر الحالة.
    cancelled_at = models.DateField("تاريخ الإلغاء", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_cheques",
    )
    # بند ٤٩: إيقاف الصرف — تاريخ تعليمة البنك وسببها، ووقت الإدخال.
    # الأثر المحاسبي لقيد الإصدار المؤجل يُعكس عند الإيقاف ويُعاد عند
    # إلغائه (انظر stop_cheque_payment / lift_cheque_stop).
    stop_date = models.DateField("تاريخ إيقاف الصرف", null=True, blank=True)
    stop_reason = models.CharField("سبب إيقاف الصرف", max_length=255, blank=True, default="")
    stopped_at = models.DateTimeField("وقت إيقاف الصرف", null=True, blank=True)
    # تاريخ تقديم الشيك على البنك بعد الإيقاف (رُدّ بلا صرف) — واقعة
    # مصرفية تُسجَّل على الورقة ولا تغيّر أثرًا محاسبيًا.
    stop_presented_date = models.DateField("تاريخ التقديم بعد الإيقاف", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "شيك"
        verbose_name_plural = "الشيكات"
        # رقم الشيك فريد في نطاق البنك المسحوب عليه: رقمان متطابقان
        # من بنكين مختلفين شيكان مختلفان، وكان القيد السابق يرفض الثاني.
        # الشيك الملغى مستثنى: رقمه يعود متاحًا لشيك جديد (كان محجوزًا
        # للأبد حتى بعد الإلغاء).
        constraints = [
            models.UniqueConstraint(
                fields=["company", "kind", "bank_name", "cheque_number"],
                condition=~models.Q(status="CANCELLED"),
                name="uq_cheque_number_per_bank_active",
            )
        ]
        ordering = ["due_date", "id"]

    def __str__(self):
        return f"شيك {self.get_kind_display()} {self.cheque_number} — {self.amount} ({self.get_status_display()})"

    @property
    def partner_name(self):
        if self.kind == self.Kind.RECEIVED:
            return self.customer.name if self.customer else ""
        return self.supplier.name if self.supplier else ""

    @property
    def remaining_amount(self):
        """المتبقي على الورقة = قيمتها − ما حُصّل منها (بند ٤٩)."""
        return (self.amount or Decimal("0")) - (self.collected_amount or Decimal("0"))

    @property
    def is_overdue(self):

        return (
            self.status in (self.Status.PENDING, self.Status.UNDER_COLLECTION, self.Status.DUE)
            and self.due_date < clock_today()
        )


class ChequeClearance(models.Model):
    """Permanent link from a cheque to each clearance's original journal."""

    cheque = models.ForeignKey(Cheque, on_delete=models.CASCADE, related_name="clearances")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.CASCADE, related_name="cheque_clearance"
    )
    # بند ٤٩: مبلغ هذا التحصيل وحده. الشيك الجزئي له أكثر من قيد تحصيل،
    # وعكسه يردّ الجزء الأخير لا الورقة كلها. صفر = قيد قديم قبل الحقل
    # (يُقرأ بمبلغ الشيك كاملًا كما كان).
    # nullable: بيانات قديمة/Backfill تُدخل صفوفًا بلا مبلغ، وتُقرأ
    # بمبلغ الشيك كاملًا (سلوك ما قبل بند ٤٩) — عمود إلزامي كان يُفشل
    # إدخال الصفوف القديمة.
    amount = models.DecimalField(
        "المبلغ المحصَّل بهذا القيد",
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
    )


class ChequeAllocation(models.Model):
    """سطر في خطة توزيع الشيك على فواتير محددة.

    خطة لا تخصيص محاسبي: لا ترحّل قيدًا ولا تمسّ أرصدة الفواتير. عند
    التحصيل/الصرف تُنسخ السطور إلى تخصيصات إيصال التحصيل (وارد) أو دفعة
    المورّد (صادر) في المستند الذي يرحّل القيد نفسه وبتاريخه — فالتوزيع
    يصبح فعليًا وقت دخول/خروج النقد فقط، كما كان التحصيل يعمل.

    بلا قيد خارجي على الفاتورة (رقم فقط) حتى لا يرتبط موديول النواة هذا
    بموديولات النشاط — نفس سبب related_invoice_id.
    """

    class DocumentType(models.TextChoices):
        INVOICE = "INVOICE", "فاتورة"
        ACCRUAL = "ACCRUAL", "استحقاق مصروف"

    cheque = models.ForeignKey(
        Cheque,
        on_delete=models.CASCADE,
        verbose_name="الشيك",
        related_name="allocations",
    )
    # نوع المستند الموزَّع عليه: فاتورة شراء/بيع أو استحقاق مصروف. الافتراضي
    # فاتورة حتى تبقى كل السطور القديمة كما هي بلا هجرة بيانات.
    document_type = models.CharField(
        "نوع المستند",
        max_length=16,
        choices=DocumentType.choices,
        default=DocumentType.INVOICE,
    )
    invoice_id = models.PositiveIntegerField("معرّف الفاتورة", null=True, blank=True)
    # استحقاق المصروف: موديول النواة نفسه، فالقيد الخارجي هنا آمن (بخلاف
    # الفواتير التي تخص موديولات نشاط).
    accrual = models.ForeignKey(
        "accruals.Accrual",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الاستحقاق",
        related_name="cheque_allocations",
    )
    amount = models.DecimalField("المبلغ الموزَّع", max_digits=15, decimal_places=2)
    # المبلغ الأجنبي المسدد على فاتورة أجنبية: بلا حفظه في الخطة يضيع
    # أساس حساب فرق العملة المحقق عند التحصيل.
    amount_fc = models.DecimalField("المبلغ الأجنبي الموزَّع", max_digits=15, decimal_places=2, null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_cheque_allocations",
    )
    # default لا auto_now_add: الحقل أُضيف على جدول قائم، فالقيمة الافتراضية
    # تسمح بالهجرة بلا سؤال ولا صفوف بلا وقت.
    created_at = models.DateTimeField("تاريخ الإنشاء", default=timezone.now)

    class Meta:
        verbose_name = "توزيع شيك على فاتورة"
        verbose_name_plural = "توزيعات الشيك"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["cheque", "invoice_id"],
                condition=models.Q(invoice_id__isnull=False),
                name="uq_cheque_allocation_invoice",
            ),
            models.UniqueConstraint(
                fields=["cheque", "accrual"],
                condition=models.Q(accrual__isnull=False),
                name="uq_cheque_allocation_accrual",
            ),
        ]

    def __str__(self):
        return f"{self.cheque_id} ← {self.invoice_id}: {self.amount}"
