"""نماذج المحاسبة: دليل الحسابات، القيود، سطور القيود."""

from core.models import NumberedDocumentMixin

from decimal import Decimal

from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

# سياق يسمح بحذف قيود غير مسودة — يُفتح من مسار حذف بيانات الشركة أثناء
# استعادة نسخة احتياطية فقط (backup/company_restore.py). القاعدة (أحمد،
# ٢٧ ديسمبر ٢٠٢٦) تبقى كما هي: المستخدم لا يحذف قيدًا مرحّلًا من الشاشة
# ولا من الـAPI ولا من أي سكربت. لكن **الاسترداد لا يتوقف أبدًا**: استعادة
# شركة تستبدل بياناتها فتحذف قيودها المرحّلة، وهي أهم بند عند أحمد.
# العلم محصور في المسار الذي يفتحه، فلا يفتح بابًا لغيره.
ALLOW_POSTED_DELETE = ContextVar("accounting_allow_posted_delete", default=False)


@contextmanager
def allow_posted_delete():
    """يفتح الحذف الجماعي للقيود داخل الكتلة، ويُغلقه عند الخروج."""
    token = ALLOW_POSTED_DELETE.set(True)
    try:
        yield
    finally:
        ALLOW_POSTED_DELETE.reset(token)


class ChartOfAccount(models.Model):
    """حساب في دليل الحسابات (هرمي)."""

    class Kind(models.TextChoices):
        ASSET = "asset", "أصول"
        LIABILITY = "liability", "خصوم"
        EQUITY = "equity", "حقوق ملكية"
        REVENUE = "revenue", "إيرادات"
        EXPENSE = "expense", "مصروفات"

    class StatementClass(models.TextChoices):
        """تصنيف الحساب في القوائم: متداول/غير متداول ونوعه.

        فراغ (NULL) = تُستخدم القاعدة القديمة (الاسم والكود) كما كانت
        قبل إضافة الحقل، فالترحيل يملأ القيم بالقواعد القديمة نفسها
        ولا يتغير أي رقم في تقرير."""

        # التسميات جمع مؤنث: هي التي تُطبع عناوين أقسام الميزانية
        # («أصول متداولة»، «خصوم طويلة الأجل»)، فالمفرد كان يطلع في رأس
        # قسم يجمع عشرات الحسابات. القيم (الأكواد) لم تتغير.
        CURRENT_ASSET = "CURRENT_ASSET", "أصول متداولة"
        NON_CURRENT_ASSET = "NON_CURRENT_ASSET", "أصول غير متداولة"
        CURRENT_LIABILITY = "CURRENT_LIABILITY", "خصوم متداولة"
        NON_CURRENT_LIABILITY = "NON_CURRENT_LIABILITY", "خصوم طويلة الأجل"
        EQUITY = "EQUITY", "حقوق ملكية"
        REVENUE = "REVENUE", "إيرادات"
        EXPENSE = "EXPENSE", "مصروفات"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="accounts",
    )
    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("الاسم بالعربية", max_length=255)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=255, blank=True)
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الحساب الأب",
        related_name="children",
    )
    is_active = models.BooleanField("نشط", default=True)

    # الدور الرقابي للحساب: مفتاح من CONTROL_ACCOUNT_ROLES (accounting/services.py)
    # أو فراغ. يُضبط لدليل الشركة الافتراضي عند إنشائه، ويستطيع المشغّل ضبطه
    # لأي حساب في دليل مخصص. الحقل هو مصدر الحقيقة: القيد اليدوي على حساب
    # دورُه رقابي يُسجَّل تحذيرًا في سجل التدقيق (انظر post_journal).
    control_role = models.CharField("الدور الرقابي", max_length=64, blank=True, default="")

    # تصنيف القوائم (متداول/غير متداول). الفراغ يعني: استخدم القاعدة
    # القديمة (اسم الحساب للخصم، وشجرة 1400/1410 للأصل) — فلا يتغير
    # رقم في أي تقرير لحساب لم يُعدّل تصنيفه بعد.
    statement_class = models.CharField(
        "تصنيف القوائم",
        max_length=32,
        choices=StatementClass.choices,
        null=True,
        blank=True,
    )
    # التصنيف جاء من تخمين الاسم (كلمات تمويل مثل «مرابحة» أو «تمويل»)
    # لا من كود ولا من تعديل يدوي. يُعرض في قائمة «تصنيف تقديري — أكّده»
    # في دليل الحسابات، لأن المستخدم لا يعرف أن التصنيف تقديري إلا إذا
    # قاله البرنامج. التعديل اليدوي للتصنيف يمسح العلامة.
    statement_class_estimated = models.BooleanField(
        "تصنيف تقديري",
        default=False,
        help_text="التصنيف مستنتج من اسم الحساب — يحتاج تأكيدًا من المستخدم.",
    )

    class Meta:
        verbose_name = "حساب"
        verbose_name_plural = "دليل الحسابات"
        unique_together = [("company", "code")]
        ordering = ["company", "code"]

    # تنبيه: الحارس هنا على `Model.delete()` وحده. `QuerySet.delete()`
    # (filter(...).delete()) يتخطاه ولا ينادي هذه الدالة؛ الحماية تحته من
    # قاعدة البيانات نفسها (BudgetLine.account = PROTECT يرمي ProtectedError).
    # مسار جماعي يحتاج رسالة عربية يمرّ على هذه الدالة صفًا صفًا.
    def delete(self, *args, **kwargs):
        """منع حذف حساب له أثر محاسبي أو موازنة — في كل المسارات لا في الشاشة وحدها.

        حذف حساب عليه سطور موازنة يمحو تاريخ موازنة سنوات سابقة ويغيّر
        تقاريرها بأثر رجعي (BG-11)، وحساب عليه قيود أو فروع يُعطَّل لا يُحذف.
        الرسالة عربية صريحة هنا حتى لا يصل المسار غير المتوقع (أدمن، سكربت)
        إلى ProtectedError كـ500 بلا شرح.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError

        if self.journal_lines.exists():
            raise DRFValidationError("لا يمكن حذف حساب عليه قيود مرحّلة.")
        if self.children.exists():
            raise DRFValidationError("لا يمكن حذف حساب له حسابات فرعية.")
        if self.budget_lines.exists():
            raise DRFValidationError(
                "لا يمكن حذف حساب له سطور موازنة — عطّله بدل حذفه حتى لا يُمحى تاريخ موازنة سنوات سابقة."
            )
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.code} — {self.name_ar}"

    def derive_statement_class(self):
        """يحسب التصنيف وعلامة «تقديري» من نوع الحساب وسلسلة أسمائه وأكواده."""
        from .statement_class import derive_statement_class

        names, codes, node, seen = [], [], self, set()
        while node is not None and (node.pk is None or node.pk not in seen):
            seen.add(node.pk)
            names.append(node.name_ar or "")
            codes.append(node.code or "")
            node = node.parent
        return derive_statement_class(self.kind, names, codes)

    def suggested_statement_class(self):
        """مقترح التأكيد الجماعي الموجّه (ق-5) — لا يُطبَّق بلا تأكيد."""
        from .statement_class import suggested_statement_class

        names, codes, node, seen = [], [], self, set()
        while node is not None and (node.pk is None or node.pk not in seen):
            seen.add(node.pk)
            names.append(node.name_ar or "")
            codes.append(node.code or "")
            node = node.parent
        return suggested_statement_class(self.kind, names, codes)

    def ancestors(self):
        """سلسلة الآباء من الجذر حتى الأب المباشر (بلا الحساب نفسه)."""
        chain = []
        node = self.parent
        seen = set()
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    def descendant_ids(self):
        """معرّفات كل الأبناء والأحفاد — تستخدمها فحوص الدوران والواجهة."""
        found = set()
        stack = list(self.children.all())
        while stack:
            node = stack.pop()
            if node.pk in found:
                continue
            found.add(node.pk)
            stack.extend(node.children.all())
        return found

    def assert_parent_allowed(self, parent):
        """يرفض أبًا لنفسه أو لأحد أبنائه/أحفاده (دوران في الشجرة)."""
        if parent is None:
            return
        if self.pk is not None and parent.pk == self.pk:
            raise ValidationError("لا يمكن أن يكون الحساب أبًا لنفسه.")
        if self.pk is not None and parent.pk in self.descendant_ids():
            raise ValidationError("لا يمكن أن يصبح الحساب الفرعي أبًا لحسابه الأعلى — هذا يُنشئ دورانًا في الشجرة.")

    def save(self, *args, **kwargs):
        # تغيير كود/نوع حساب عليه قيود يقسم الرصيد التاريخي (الكود
        # النظامي يُعاد إنشاؤه فارغًا) أو يعيد تصنيفه بلا قيد إعادة
        # تصنيف — يُمنع؛ الاسم والتنشيط يبقيان قابلين للتعديل.
        if self.pk:
            old = ChartOfAccount.objects.filter(pk=self.pk).values("code", "kind").first()
            if old and (old["code"] != self.code or old["kind"] != self.kind):
                if self.journal_lines.exists():
                    raise ValidationError("لا يمكن تغيير كود أو نوع حساب عليه قيود مرحّلة.")
                # سطر الموازنة يقارن بسقف مربوط بنوع الحساب: تغيير النوع
                # يحوّل مقارنة الحركة إلى مقارنة رصيد ختامي (أو العكس)
                # فيقلب معنى التجاوز بلا أي أثر (بند ١٦٨).
                if self.budget_lines.exists():
                    raise ValidationError(
                        "لا يمكن تغيير كود أو نوع حساب عليه سطر موازنة — احذف سطر الموازنة أو أنشئ حسابًا جديدًا."
                    )
        # الشجرة لا تدور: حساب لا يكون أبًا لنفسه ولا لأحد أبنائه.
        # الفحص هنا لا في الواجهة وحدها، فأي مسار (API، إدارة، أمر) يمر به.
        self.assert_parent_allowed(self.parent)
        # حساب جديد بلا تصنيف يأخذه من نوعه واسمه عند الإنشاء (وإلا بقي
        # بلا تصنيف فاستخدم التقرير القاعدة القديمة). الحساب الموجود لا
        # يُمسّ: تصنيفه الممسوح يدويًا (NULL) يبقى «القاعدة القديمة» كما
        # في هجرة 0026، والتعديل اليدوي يحمل تصنيفًا فلا يُغيَّر.
        if self._state.adding and not self.statement_class:
            self.statement_class, self.statement_class_estimated = self.derive_statement_class()
        return super().save(*args, **kwargs)


class JournalEntryQuerySet(models.QuerySet):
    """حارس الحذف الجماعي: قيد غير مسودة لا يُمسح بـqueryset.delete().

    قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): القيد المرحّل ممنوع حذفه نهائيًا — لا من
    الشاشة ولا من قاعدة البيانات. `perform_destroy` يحرس الـAPI، لكن سكربت
    أو `JournalEntry.objects.filter(...).delete()` كان يمرّ من تحته؛ هذا
    الحارس يوقف أي حذف جماعي فيه صف واحد غير مسودة قبل تنفيذ أي حذف.
    """

    def delete(self):
        if ALLOW_POSTED_DELETE.get():
            # مسار استعادة النسخة الاحتياطية: الاسترداد يحذف بيانات الشركة
            # كلها قبل كتابة النسخة، ومنها قيود مرحّلة.
            return super().delete()
        if self.exclude(status=JournalEntry.Status.DRAFT).exists():
            raise ValidationError("لا يمكن حذف قيد غير مسودة — القيد المرحّل يُعكس بدل أن يُحذف.")
        return super().delete()


class JournalEntry(NumberedDocumentMixin, models.Model):
    """قيد يومية — كل مستند تجاري يمر من هنا."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"
        # ملغى: مسودة لم تُرحَّل أُلغيت فتبقى في السجل بلا أثر في الأرصدة.
        # القيد لا يُحذف من الشاشة ولا من قاعدة البيانات (قاعدة أحمد،
        # ٢٧ ديسمبر ٢٠٢٦): التصحيح بقيد عكسي، والمسودة الملغاة تحفظ أثر
        # المحاولة لمن راجع الدفاتر بدل أن تختفي بلا سجل.
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="journal_entries",
    )
    # الفرع صاحب القيد — يُملأ من مستند المصدر عند الترحيل؛ قيود
    # قديمة/يدوية بلا فرع (NULL) تظهر في «كل الفروع» فقط، لا في
    # ميزان فرع واحد، حتى لا تُحسب مرتين. ميزان المراجعة والتقارير
    # تُصفّى بهذا الحقل عند اختيار فرع واحد.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="journal_entries",
    )
    # فارغ = مسودة لم تُرحّل بعد (لا NULL: القاعدة «نص فارغ» فقط).
    number = models.CharField("رقم القيد", max_length=32, blank=True, default="")
    entry_date = models.DateField("تاريخ القيد")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    description = models.CharField("البيان", max_length=500, blank=True)
    # مصدر القيد (مستند تجاري): مثلاً sales_invoice / رقم المستند
    source_type = models.CharField("نوع المصدر", max_length=64, blank=True)
    source_id = models.CharField("رقم المصدر", max_length=64, blank=True)
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عكس قيد",
        related_name="reversals",
    )
    # عملة القيد: فارغة = عملة الشركة الأساسية. القيد بعملة أجنبية
    # يحمل مبالغه الأصلية في سطوره (debit_fc/credit_fc) ويُرحَّل
    # بالعملة الأساسية بعد التحويل بسعر الصرف الفعّال في تاريخه —
    # فالدفاتر والتقارير كلها بالعملة الأساسية دائمًا.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="journal_entries",
    )
    exchange_rate = models.DecimalField(
        "سعر الصرف",
        max_digits=14,
        decimal_places=6,
        default=Decimal("1"),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="journal_entries",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قيد يومية"
        verbose_name_plural = "القيود اليومية"
        ordering = ["-entry_date", "-id"]
        # فهرس التقارير الساخن: الشركة + الحالة + التاريخ يغطي
        # effective_journal_lines + ميزان المراجعة + القوائم المالية.
        indexes = [
            models.Index(fields=["company", "status", "entry_date"]),
            models.Index(fields=["company", "branch", "entry_date"], name="acc_je_branch_date_idx"),
        ]
        constraints = [
            # تفرد الرقم على (الشركة، الرقم) بفهرس جزئي يستثني الفارغ:
            # كل القيود المسودة بلا رقم تتشارك النص الفارغ ولا تتعارض.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uniq_journal_entry_company_number",
            ),
            # عكس واحد لكل قيد أصلي على مستوى البيانات أيضًا، لا
            # بفحص الخدمة وحده (أي مسار آخر قد ينشئ عكسًا ثانيًا).
            models.UniqueConstraint(
                fields=["reversal_of"],
                condition=models.Q(reversal_of__isnull=False),
                name="uniq_reversal_per_journal_entry",
            ),
            # قيد واحد لفروق العملة غير المحققة في كل تاريخ إقفال: حارس
            # الخدمة قراءة فقط، ونداءان متزامنان كانا يمرّان معًا فيتضاعف
            # الفرق في 4720/5720. قيد العكس مستثنى (reversal_of غير فارغ)
            # فإعادة الترحيل بعد العكس تبقى ممكنة.
            # الفرع جزء من التفرّد: إعادة التقييم تُوجَّه لفرع واحد بالفرع
            # النشط، فتشغيل فرع ثانٍ لنفس التاريخ ليس تكرارًا. NULLS NOT
            # DISTINCT يحمي أيضًا تشغيل «كل الفروع» (branch=NULL).
            models.UniqueConstraint(
                fields=["company", "branch", "source_type", "entry_date"],
                condition=models.Q(
                    source_type="fx_revaluation",
                    status="POSTED",
                    reversal_of__isnull=True,
                ),
                nulls_distinct=False,
                name="uniq_posted_fx_revaluation_per_date",
            ),
        ]

    objects = JournalEntryQuerySet.as_manager()

    def delete(self, *args, **kwargs):
        """قيد غير مسودة لا يُحذف من الموديل نفسه — حتى من سكربت أو shell."""
        if ALLOW_POSTED_DELETE.get():
            return super().delete(*args, **kwargs)
        if self.status != self.Status.DRAFT:
            raise ValidationError("لا يمكن حذف قيد غير مسودة — القيد المرحّل يُعكس بدل أن يُحذف.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.display_number} ({self.get_status_display()})"

    @property
    def total_debit(self) -> Decimal:
        return sum((line.debit for line in self.lines.all()), Decimal("0"))

    @property
    def total_credit(self) -> Decimal:
        return sum((line.credit for line in self.lines.all()), Decimal("0"))


class JournalLine(models.Model):
    """سطر قيد: مدين أو دائن (وليس الاثنين معًا)."""

    entry = models.ForeignKey(
        JournalEntry,
        on_delete=models.CASCADE,
        verbose_name="القيد",
        related_name="lines",
    )
    account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="journal_lines",
    )
    debit = models.DecimalField("مدين", max_digits=15, decimal_places=2, default=Decimal("0"))
    credit = models.DecimalField("دائن", max_digits=15, decimal_places=2, default=Decimal("0"))
    # المبلغ بعملة القيد الأصلية (يساوي المدين/الدائن إن كان القيد
    # بالعملة الأساسية). سطور القيد الداخلي (تكلفة بضاعة مثلًا) بلا
    # مبلغ أصلي — تُشتق من الأساسي بالقسمة على السعر.
    debit_fc = models.DecimalField("مدين (عملة أجنبية)", max_digits=15, decimal_places=2, default=Decimal("0"))
    credit_fc = models.DecimalField("دائن (عملة أجنبية)", max_digits=15, decimal_places=2, default=Decimal("0"))
    description = models.CharField("البيان", max_length=500, blank=True)
    # مركز التكلفة (المصروف التحليلي) — اختياري دائمًا؛ سطور قديمة بلا
    # مركز تدخل في سلة «بدون مركز تكلفة» في التقرير التحليلي.
    # فرع السطر: يختلف عن فرع القيد في التحويل بين فرعين (مدين
    # المستقبِل على فرعه ودائن المرسِل على فرعه)؛ فارغ = فرع القيد.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="فرع السطر",
        related_name="journal_lines",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="journal_lines",
    )
    # طرف السطر (عميل أو مورّد): وصف السطر لا حسابه — لا يغيّر مبلغًا ولا
    # قاعدة ترحيل ولا رصيدًا. عمودان لا عمود واحد لأن العميل والمورّد
    # جدولان مستقلان في دليل الأطراف، والسطر يحمل أحدهما لا الاثنين
    # (قيد «طرف واحد للسطر» أدناه). PROTECT: لا يُحذف شريك له قيود.
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="journal_lines",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="journal_lines",
    )

    @property
    def partner_kind(self) -> str:
        """نوع الطرف: customer / supplier، أو "" لسطر بلا طرف."""
        if self.customer_id:
            return "customer"
        if self.supplier_id:
            return "supplier"
        return ""

    @property
    def partner_id(self):
        return self.customer_id or self.supplier_id or None

    @property
    def partner_name(self) -> str:
        partner = self.customer if self.customer_id else self.supplier
        return (getattr(partner, "name", "") or "").strip()

    class Meta:
        verbose_name = "سطر قيد"
        verbose_name_plural = "سطور القيود"
        # فهارس التقارير: التجميع حسب الحساب ومركز التكلفة؛ الشركة
        # والتاريخ على القيد نفسه (فهرسه أعلاه) فيُدمجان في الاستعلام.
        indexes = [
            models.Index(fields=["account", "entry"]),
            models.Index(fields=["cost_center", "entry"]),
            # قراءة حركة طرف واحد من الدفتر مباشرة (كشفه من القيود).
            models.Index(fields=["customer", "entry"], name="acc_jl_customer_entry_idx"),
            models.Index(fields=["supplier", "entry"], name="acc_jl_supplier_entry_idx"),
        ]
        constraints = [
            # طرف واحد للسطر: عميل أو مورّد أو لا شيء — لا الاثنان.
            models.CheckConstraint(
                condition=models.Q(customer__isnull=True) | models.Q(supplier__isnull=True),
                name="ck_journalline_single_partner",
            ),
            # حماية على مستوى قاعدة البيانات (CF-04): bulk_create
            # وأي مسار خارج الخدمة لا يستطيع كتابة سطر سالب أو
            # مدين ودائن معًا، بالأساسي أو بالعملة الأجنبية.
            models.CheckConstraint(condition=models.Q(debit__gte=0), name="ck_journalline_debit_nonneg"),
            models.CheckConstraint(condition=models.Q(credit__gte=0), name="ck_journalline_credit_nonneg"),
            models.CheckConstraint(condition=models.Q(debit_fc__gte=0), name="ck_journalline_debit_fc_nonneg"),
            models.CheckConstraint(condition=models.Q(credit_fc__gte=0), name="ck_journalline_credit_fc_nonneg"),
            models.CheckConstraint(
                condition=models.Q(debit=0) | models.Q(credit=0),
                name="ck_journalline_not_both_sides",
            ),
            models.CheckConstraint(
                condition=models.Q(debit_fc=0) | models.Q(credit_fc=0),
                name="ck_journalline_fc_not_both_sides",
            ),
        ]

    def __str__(self):
        return f"{self.entry.number} — {self.account.code} ({self.debit}/{self.credit})"


class AccountPeriodBalance(models.Model):
    """رصيد حساب مخزَّن لشهر ميلادي — يُحسب من سطور القيود الفعّالة
    (مرحّلة + معكوسة، نفس اتفاق «count both») ويُستخدم في ميزان
    المراجعة بدل الحساب الحي متى كان مكتملًا، مع الرجوع للحساب الحي
    عند غيابه (بيانات قديمة أو شهر لم يُحسب بعد).

    opening = صافي (مدين − دائن) لكل ما قبل أول الشهر؛
    closing = opening + debit − credit.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="period_balances",
    )
    account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.CASCADE,
        verbose_name="الحساب",
        related_name="period_balances",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="السنة المالية",
        related_name="period_balances",
    )
    year = models.PositiveIntegerField("السنة")
    month = models.PositiveSmallIntegerField("الشهر")
    opening = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    debit = models.DecimalField("مدين الشهر", max_digits=15, decimal_places=2, default=Decimal("0"))
    credit = models.DecimalField("دائن الشهر", max_digits=15, decimal_places=2, default=Decimal("0"))
    closing = models.DecimalField("الرصيد الختامي", max_digits=15, decimal_places=2, default=Decimal("0"))
    computed_at = models.DateTimeField("حُسب في", auto_now=True)

    class Meta:
        verbose_name = "رصيد حساب شهري"
        verbose_name_plural = "أرصدة الحسابات الشهرية"
        unique_together = [("company", "account", "year", "month")]
        indexes = [
            models.Index(fields=["company", "year", "month"]),
        ]
        ordering = ["company", "year", "month", "account__code"]

    def __str__(self):
        return f"{self.account.code} {self.year}-{self.month:02d} — {self.closing}"


class AccountingSettings(models.Model):
    """إعدادات محاسبية لكل شركة: ربط الحسابات التي تحتاجها الوحدات.

    لا كود حساب محفور في الخدمات: كل حساب يُربط هنا لشركة بعينها،
    وغياب الربط يوقف الترحيل برسالة واضحة تسمّي الحساب الناقص، بدل
    إنشاء حساب تلقائيًا أو تعديل شجرة الحسابات من داخل خدمة.
    """

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="accounting_settings",
    )
    unbilled_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الإيراد غير المفوتر",
        related_name="settings_unbilled_revenue",
    )
    unbilled_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الذمم غير المفوترة",
        related_name="settings_unbilled_receivable",
    )
    transport_cost_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تكلفة النقل",
        related_name="settings_transport_cost",
    )
    expired_package_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيرادات الباقات المنتهية",
        related_name="settings_expired_package_revenue",
    )
    owner_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مستحق صاحب العربية",
        related_name="settings_owner_payable",
    )
    # تسوية صاحب العربية تحمل ثلاثة احتجازات لكلٍّ حسابها: خصم المنبع
    # (١٪ على مستحقات المقاول — التزام للمصلحة)، والتأمين، والادخار.
    # الحساب من الربط لا من كود محفور؛ وغياب الربط يرجع للكود القياسي
    # في شجرة الشركة (2130 / 2320 / 2321) فلا تتوقف تسوية قائمة.
    owner_wht_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب خصم منبع أصحاب العربيات",
        related_name="settings_owner_wht",
        help_text="التزام خصم المنبع المحتجز من مستحقات أصحاب العربيات — اجعله 2130 ليدخل تقرير وتسوية خصم المنبع.",
    )
    owner_insurance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تأمين أصحاب العربيات المحتجَز",
        related_name="settings_owner_insurance",
    )
    owner_savings_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب ادخار أصحاب العربيات المحتجَز",
        related_name="settings_owner_savings",
    )
    accrued_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المصروفات المستحقة",
        related_name="settings_accrued_expense",
    )
    # هامش الاعتماد المستندي (بند ٣٦): أصل مستقل يحمل النقد المحجوز لدى
    # البنك عند فتح الاعتماد، ويُقفل عند التصفية. حسابه من الربط لا من كود
    # محفور — دليل كل شركة يختلف.
    # بند ٥١: مخصص مطالبات التأمين (2150) — حساب الالتزام الذي يحمل تقدير
    # المطالبات المشكوك في تحصيلها. الربط هنا يسمح للشركة بمخصص داخل شجرة
    # حساباتها؛ وغياب الربط يُرجع إلى الجذر 2150 من الدليل الافتراضي.
    medical_claims_provision_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مخصص مطالبات التأمين",
        related_name="settings_medical_claims_provision",
    )
    lc_margin_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب هامش الاعتماد المستندي",
        related_name="settings_lc_margin",
    )
    # مصروفات التصدير (بند ٣٥): شحن/ميناء/تأمين شحنة تصدير تُحمَّل مصروفًا
    # وقت التسليم لا داخل تكلفة المخزون (البضاعة خرجت للبيع لا للحيازة).
    export_cost_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروفات التصدير",
        related_name="settings_export_cost",
    )
    # دفعات العملاء المقدمة (2140): رصيد العميل الدائن عندنا بعد مرتجع أو
    # شيك مؤجل أو سلفة مقاولات. كانت الخدمات تطلب الكود 2140 مباشرة أو
    # تُنشئه في دليل الشركة إن غاب — فشركة بأكواد مختلفة تلقى حسابًا
    # مزروعًا في شجرتها. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    customer_advance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدفعات المقدمة من العملاء",
        related_name="settings_customer_advance",
    )
    # اشتراكات التأمينات الاجتماعية المستحقة (2210): التزام شهري متكرر
    # يُقيَّد عند ترحيل المرتب ويُسدَّد للجهة لاحقًا. كان الكود 2210 محفورًا
    # في مسارات المرتبات والتسوية، وget_or_create_account كان يُنشئه في
    # دليل الشركة إن غاب. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    insurance_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب اشتراكات التأمينات الاجتماعية المستحقة",
        related_name="settings_insurance_payable",
    )
    # ذمم شركات التأمين (مطالبات): أصل يحمل الجزء الذي تتحمله شركة التأمين
    # في فاتورة طبية حتى التحصيل. كان الكود 1120 محفورًا في المسارات الطبية
    # وفي شيكات التأمين، وget_or_create_account كان يُنشئه في دليل الشركة
    # إن غاب. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    insurance_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب ذمم شركات التأمين (مطالبات)",
        related_name="settings_insurance_receivable",
    )
    # المخزون الافتراضي: حساب الصنف أو فئته يسبقه دائمًا، وهذا سقوط أخير
    # لبند بلا حساب (خدمة بلا صنف، تحويل مخزني بلا بنود مسعّرة). كان الكود
    # 1200 محفورًا في مسارات التحويل والمشتريات وفي حل حساب المنتج. الربط
    # هنا، وغيابه يرجع للكود القياسي فقط — والرفض يسمّي الربط الناقص.
    inventory_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المخزون الافتراضي",
        related_name="settings_inventory",
    )
    # فروق سعر/تكلفة الشراء (5100): فرق سعر الفاتورة عن تكلفة الاستلام،
    # والفرق المعياري في طريقة STD، والضريبة غير القابلة للاسترداد التي لم
    # تجد مخزونًا تُطبَّق عليه. كانت كلها بكود محفور في المشتريات والتوريد
    # والتصدير وتكلفة البيع. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    price_variance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب فروق سعر/تكلفة الشراء",
        related_name="settings_price_variance",
    )
    # حسابات افتراضية لمسارات لا يختار فيها المستخدم الحساب: مصروف عام
    # (6000) للدفعة الخزينة غير المصنّفة ومصروف الرحلة، عمولات بنكية
    # (6010) للرسوم، وإيراد المبيعات الافتراضي (4000) لصنف بلا حساب إيراد.
    # كانت أكوادًا محفورة في الخزينة والبنوك والمطاعم والمبيعات. الربط هنا،
    # وغيابه يرجع للكود القياسي فقط.
    general_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المصروفات العمومية والإدارية",
        related_name="settings_general_expense",
    )
    bank_fees_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المصروفات البنكية والعمولات",
        related_name="settings_bank_fees",
    )
    default_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيراد المبيعات الافتراضي",
        related_name="settings_default_revenue",
    )
    # حسابات المرتبات الأساسية: مصروف المرتبات (6200)، صافي المستحق
    # للموظفين (2200)، ضريبة كسب العمل المستحقة (2110)، وسلف الموظفين
    # (1150). كانت محفورة في ترحيل المرتب وسداده وفي تسوية العهدة،
    # وget_or_create_account كان يُنشئها في دليل الشركة إن غابت. الربط
    # هنا، وغيابه يرجع للكود القياسي فقط.
    payroll_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف المرتبات",
        related_name="settings_payroll_expense",
    )
    payroll_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب صافي المرتبات المستحقة",
        related_name="settings_payroll_payable",
    )
    payroll_tax_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب ضريبة كسب العمل المستحقة",
        related_name="settings_payroll_tax_payable",
    )
    employee_loan_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب سلف الموظفين",
        related_name="settings_employee_loan",
    )
    # رصيد افتتاحي (حقوق ملكية): الطرف المقابل لأرصدة العملاء والموردين
    # والخزائن الافتتاحية، وللرصيد الافتتاحي في قيد الافتتاح العام. كان
    # الكود 3100 محفورًا في مسارات الأطراف والخزينة والافتتاحي. الربط هنا،
    # وغيابه يرجع للكود القياسي فقط.
    opening_equity_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الرصيد الافتتاحي (حقوق ملكية)",
        related_name="settings_opening_equity",
    )
    # فروق الجرد: عجز/زيادة النقدية في إقفال الخزينة والعهدة (5790)، وفروق
    # جرد/تلف المخزون وإهلاك الأصول (5200). حركات يومية، وكان الكود محفورًا
    # وget_or_create_account يُنشئه في دليل الشركة إن غاب. الربط هنا، وغيابه
    # يرجع للكود القياسي فقط.
    cash_count_variance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب فروق جرد النقدية",
        related_name="settings_cash_count_variance",
    )
    stock_count_variance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب فروق جرد المخزون",
        related_name="settings_stock_count_variance",
    )
    # إيداعات في الطريق (1990): أصل بطبيعته، لا يُقيَّد دائنًا في قيد جديد.
    # كان الكود محفورًا في حارس post_journal، فشركة بدليل مخصص تُفلت من
    # الحارس أو تُرفض على حساب آخر يحمل الرقم نفسه.
    deposits_in_transit_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيداعات في الطريق",
        related_name="settings_deposits_in_transit",
    )
    # صندوق النثريات (1020): كان الكود محفورًا في petty_cash/services.py
    # ويُنشئ الحساب عند الحاجة، فشركة بدليل مخصص تفتح صندوقًا على حساب آخر
    # أو تنشئ 1020 في دليلها بلا داعٍ.
    petty_cash_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب صندوق النثريات",
        related_name="settings_petty_cash",
    )
    # تكاليف المشاريع (6300): مصروف مباشر على مشروع مقاولات — صرفية،
    # مصروف مباشر، إتلاف مواد على مشروع، ودفعة مقاول باطن بلا شهادة.
    # كان الكود محفورًا في مسارات المقاولات وget_or_create_account كان
    # يُنشئه في دليل الشركة. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    project_cost_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تكاليف المشاريع",
        related_name="settings_project_cost",
    )
    # العهد والدفعات: عهد الموظفين (1160) ومصروف الرحلة عليها، عهد
    # السائقين (1170)، ودفعات ومطالبات أصحاب العربيات (1180). أصول
    # تشغيلية يومية كانت أكوادها محفورة في الموارد البشرية واللوجستيك،
    # وget_or_create_account كان يُنشئها في دليل الشركة. الربط هنا،
    # وغيابه يرجع للكود القياسي فقط.
    employee_custody_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب عهد الموظفين",
        related_name="settings_employee_custody",
    )
    driver_custody_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب عهد السائقين",
        related_name="settings_driver_custody",
    )
    owner_advance_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب دفعات ومطالبات أصحاب العربيات",
        related_name="settings_owner_advance",
    )
    # حسابات وسيطة: قبض غير مصنّف (2190) التزامًا حتى يُصنَّف، وحساب
    # جارٍ بين الفروع (1900) الطرف المقابل لنقل المخزون والأصول بين
    # فرعين. كانا محفورين في الخزينة والتحويل المخزني. الربط هنا، وغيابه
    # يرجع للكود القياسي فقط.
    unclassified_receipt_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب القبض غير المصنّف",
        related_name="settings_unclassified_receipt",
    )
    inter_branch_clearing_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب جارٍ بين الفروع",
        related_name="settings_inter_branch_clearing",
    )
    # إيراد الخدمات الطبية (4310): إيراد الزيارة والباقة العادية. كان
    # الكود محفورًا في مسارات القطاع الطبي وget_or_create_account كان
    # يُنشئه في دليل الشركة. الربط هنا، وغيابه يرجع للكود القياسي فقط.
    medical_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيرادات الخدمات الطبية",
        related_name="settings_medical_revenue",
    )
    # أعمال تحت التنفيذ (1240)، وبضاعة مسلّمة لم تُفوتر (1210)، ومحجوزات
    # المستخلصات (1310 مدين للمقاول / 2300 التزام لمقاولي الباطن). أصول
    # والتزامات تشغيلية كانت أكوادها محفورة في الخدمات والمقاولات والمبيعات،
    # وget_or_create_account كان يُنشئها في دليل الشركة. الربط هنا، وغيابه
    # يرجع للكود القياسي فقط.
    work_in_progress_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب أعمال تحت التنفيذ",
        related_name="settings_work_in_progress",
    )
    delivered_not_invoiced_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب بضاعة مسلّمة لم تُفوتر",
        related_name="settings_delivered_not_invoiced",
    )
    retention_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب محجوز ضمان مستخلصات — مدين",
        related_name="settings_retention_receivable",
    )
    retention_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب محجوز ضمان مقاولي الباطن",
        related_name="settings_retention_payable",
    )
    # أدوار متفرقة: خصم منبع مدين (1140)، أرباح مرحلة (3200)، إيراد
    # خدمات (4100)، خدمات مشتراة (5300)، زكاة مستحقة (2220)، وفروق تسوية
    # ضريبية (5990). كلها كانت أكوادًا محفورة في مساراتها. الربط هنا،
    # وغيابه يرجع للكود القياسي فقط.
    wht_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب ضريبة خصم منبع مدينة",
        related_name="settings_wht_receivable",
    )
    retained_earnings_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب أرباح مرحلة",
        related_name="settings_retained_earnings",
    )
    services_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيرادات الخدمات",
        related_name="settings_services_revenue",
    )
    purchased_services_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب خدمات مشتراة",
        related_name="settings_purchased_services",
    )
    zakat_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب زكاة مستحقة",
        related_name="settings_zakat_payable",
    )
    tax_settlement_difference_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب فروقات تسوية ضريبية",
        related_name="settings_tax_settlement_difference",
    )
    # آخر أدوار الترحيل: إيراد عقود المقاولات (4300)، مصروف الزكاة (6220)،
    # حصة صاحب العمل في التأمينات (6210)، مديونية تأمينات الموظف (1156)،
    # شطب الأدوية (5700)، وتكلفة النقل المؤجلة (1220). الربط هنا، وغيابه
    # يرجع للكود القياسي فقط.
    contract_revenue_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيرادات عقود المقاولات",
        related_name="settings_contract_revenue",
    )
    zakat_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف الزكاة",
        related_name="settings_zakat_expense",
    )
    employer_insurance_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب حصة صاحب العمل في التأمينات",
        related_name="settings_employer_insurance_expense",
    )
    employee_insurance_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مديونية تأمينات الموظف",
        related_name="settings_employee_insurance_receivable",
    )
    medicine_writeoff_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب شطب أدوية مصروفة",
        related_name="settings_medicine_writeoff",
    )
    deferred_transport_cost_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تكلفة نقل مؤجلة",
        related_name="settings_deferred_transport_cost",
    )
    input_vat_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب ضريبة القيمة المضافة على المدخلات",
        related_name="settings_input_vat",
    )
    withholding_tax_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخصم من المنبع",
        related_name="settings_withholding_tax",
    )
    trip_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروفات الرحلات",
        related_name="settings_trip_expense",
    )
    # حسابات مصروف الفائدة لتغطية الفائدة (مفتاح interest_expense_accounts):
    # أكثر من حساب ممكن (فوائد قروض، فوائد بنك، أعباء تمويل)، والربط هو
    # المصدر الوحيد حين يُضبط — وإلا طابقت التقارير بالاسم عربيًا وإنجليزيًا.
    # بلا هذا الربط كان التقرير يجمع ما طابقه الاسم فقط، فحساب فائدة ثانٍ
    # يبقى خارج المقام وتطلع التغطية أكبر من الحقيقة بلا تحذير.
    interest_expense_accounts = models.ManyToManyField(
        ChartOfAccount,
        blank=True,
        verbose_name="حسابات مصروف الفائدة",
        related_name="settings_interest_expense",
        help_text="تُستخدم في تغطية الفائدة. فارغة = مطابقة بالاسم (عربي وإنجليزي).",
    )
    # فروق العملة المحققة (بند ٥٠): تُقيَّد وقت الصرف من خزينة بعملة
    # أجنبية بسعر يخالف سعر الدفتر. ربطان منفصلان عن غير المحققة (4720/5720)
    # ولا كود محفور في الكود: غياب الربط يوقف الصرف برسالة تسمّيه.
    realized_fx_gain_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب أرباح فروق عملة محققة",
        related_name="settings_realized_fx_gain",
    )
    # إيرادات/فروق بنكية من بند كشف موجب (بند ٥٢): ربط صريح بدل كود محفور،
    # وغيابه يوقف العملية برسالة تسمّيه.
    bank_income_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب إيرادات/فروق بنكية",
        related_name="settings_bank_income",
    )
    notes_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="أوراق قبض",
        related_name="+",
    )
    # شيكات برسم التحصيل: حساب الأصل الذي يقف فيه الشيك الوارد من لحظة
    # إيداعه في البنك حتى تحصيله. ربط صريح قابل للتغيير، والافتراضي 1130.
    cheques_under_collection_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="شيكات برسم التحصيل",
        related_name="settings_cheques_under_collection",
    )
    eos_provision_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مخصص نهاية الخدمة",
        related_name="settings_eos_provision",
    )
    eos_provision_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف مخصص نهاية الخدمة",
        related_name="settings_eos_provision_expense",
    )
    # مخصص الإجازات: حسابان يربطهما المشغّل من شجرته — لا يُنشئهما البرنامج.
    # غياب الربط يوقف ترحيل المخصص برسالة تسمّي الحساب الناقص (قاعدة المالك:
    # الحسابات تأتي من الربط، والنظام لا يكتب في شجرة الحسابات).
    leave_provision_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مخصص الإجازات (الالتزام)",
        related_name="settings_leave_provision",
        help_text="حساب الالتزام الذي يُقيَّد عليه مخصص الإجازات — عادةً حساب فرعي تحت «مصروفات مستحقة».",
    )
    leave_provision_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف مخصص الإجازات",
        related_name="settings_leave_provision_expense",
        help_text="حساب المصروف التقديري للمخصص — منفصل عن حساب مصروف المرتبات النقدي.",
    )
    shortage_receivable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب عجز العهدة المحمَّل على الموظف",
        related_name="settings_shortage_receivable",
        help_text="ذمة مدينة على الموظف عن عجز عهدة — لا يُنشأ تلقائيًا؛ يُربط من شجرة الشركة.",
    )
    realized_fx_loss_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب خسائر فروق عملة محققة",
        related_name="settings_realized_fx_loss",
    )
    # حسابا المراقبة الأساسيان (بند ٤ من الفرز): العملاء والموردون. كان
    # 1100/2000 محفورين في الخدمات؛ صارا ربطًا لكل شركة على حدة، وغياب
    # الربط يرجع للكود القياسي (1100/2000) فلا يتغير سلوك شركة قائمة ولا
    # يتأثر قيد واحد. حسابات الموردين/العملاء الرقابية تبقى أصولًا/التزامات.
    customer_control_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب العملاء الرقابي",
        related_name="settings_customer_control",
        help_text="ذمم العملاء المدينة. فارغ = 1100 من شجرة الشركة.",
    )
    supplier_control_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الموردين الرقابي",
        related_name="settings_supplier_control",
        help_text="ذمم الموردين الدائنة. فارغ = 2000 من شجرة الشركة.",
    )
    default_payment_terms_days = models.PositiveIntegerField(
        "مهلة السداد الافتراضية (أيام)",
        default=30,
        help_text="تُستخدم في تاريخ استحقاق الفواتير التي لا تحمل شرط سداد ولا مهلة على الشريك.",
    )
    # سياسة خصم بند البيع: حتى هذه النسبة يُقبل خصم البند بصلاحية الإنشاء،
    # وما فوقها يحتاج صلاحية الاعتماد (retail:approve). إعداد لكل شركة بدل
    # رقم محفور في الكود — الشركات تختلف في حدود الخصم المسموح للبائع.
    max_line_discount_pct = models.DecimalField(
        "أقصى خصم بند بيع بلا اعتماد (%)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("10"),
        help_text="خصم بند أكبر من هذه النسبة من قيمة البند يحتاج صلاحية اعتماد المبيعات.",
    )
    # حد اعتماد صرف النقل: الشطب وصرف التسوية وصرف التأمين/الادخار والدفعة
    # المقدمة لصاحب العربية بمبلغ >= هذا الحد يحتاج اعتمادًا ماليًا معتمدًا
    # قبل الترحيل (الفصل بين من ينشئ ومن يعتمد). صفر = البوابة مطفية،
    # ويبقى حارس «منع اعتماد المنشئ لمستنده» شغّالًا في كل الأحوال.
    logistics_payout_approval_threshold = models.DecimalField(
        "حد اعتماد صرف النقل",
        max_digits=14,
        decimal_places=2,
        default=Decimal("50000"),
        validators=[MinValueValidator(Decimal("0"))],
        help_text=(
            "تسوية مطالبة (شطب فرق أو صرف من الخزينة) بمبلغ يساوي هذا الحد أو يزيده تحتاج طلب اعتماد "
            "مالي معتمدًا قبل الترحيل. صفر = البوابة مطفية (ويبقى منع اعتماد المنشئ لمستنده شغّالًا)."
        ),
    )
    # خصم المنبع على مستحقات أصحاب العربيات (المقاولون): ١٪ قياسًا على
    # م.٥٩ من قانون الضريبة على الدخل. نسبة لكل شركة لا رقم محفور في
    # الخدمة، وتُثبَّت على كل تسوية وقت ترحيلها — تغييرها لاحقًا لا يغيّر
    # مستندًا صادرًا. صفر = بلا خصم منبع.
    owner_wht_rate = models.DecimalField(
        "نسبة خصم المنبع على أصحاب العربيات (%)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        help_text="تُحتجز من إجمالي مستحق صاحب العربية في التسوية وتُقيَّد على حساب خصم منبع أصحاب العربيات.",
    )
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    # نوع الحساب المتوقع لكل ربط — يُفحص عند الحفظ وعند الربط من الواجهة.
    # مكافآت · علاوات · بدل عطلات (قرار أحمد ٢٨/١٢/٢٠٢٦): كل نوع بحساب مصروف
    # وحساب مستحق باسمه — قيد الاستحقاق مدين مصروف النوع / دائن مستحقه، وقيد
    # الصرف يقفل مستحق النوع نفسه (من قيد الدورة لو البند دخلها، أو بسند صرف
    # مستقل لو اعتمد بره الدورة). الغياب يوقف الترحيل برسالة تسمّي الحساب
    # الناقص — لا رجوع صامت إلى 6200 المجمّع.
    bonus_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف المكافآت",
        related_name="settings_bonus_expense",
    )
    bonus_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مكافآت مستحقة",
        related_name="settings_bonus_payable",
    )
    salary_increase_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف العلاوات",
        related_name="settings_salary_increase_expense",
    )
    salary_increase_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب علاوات مستحقة",
        related_name="settings_salary_increase_payable",
    )
    holiday_allowance_expense_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف بدل العطلات",
        related_name="settings_holiday_allowance_expense",
    )
    holiday_allowance_payable_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب بدل عطلات مستحق",
        related_name="settings_holiday_allowance_payable",
    )

    EXPECTED_KINDS = {
        "unbilled_revenue_account": ChartOfAccount.Kind.REVENUE,
        "unbilled_receivable_account": ChartOfAccount.Kind.ASSET,
        "transport_cost_account": ChartOfAccount.Kind.EXPENSE,
        "owner_payable_account": ChartOfAccount.Kind.LIABILITY,
        "owner_wht_account": ChartOfAccount.Kind.LIABILITY,
        "owner_insurance_account": ChartOfAccount.Kind.LIABILITY,
        "owner_savings_account": ChartOfAccount.Kind.LIABILITY,
        "accrued_expense_account": ChartOfAccount.Kind.LIABILITY,
        "trip_expense_account": ChartOfAccount.Kind.EXPENSE,
        "leave_provision_account": ChartOfAccount.Kind.LIABILITY,
        "leave_provision_expense_account": ChartOfAccount.Kind.EXPENSE,
        "shortage_receivable_account": ChartOfAccount.Kind.ASSET,
        "customer_control_account": ChartOfAccount.Kind.ASSET,
        "supplier_control_account": ChartOfAccount.Kind.LIABILITY,
        "lc_margin_account": ChartOfAccount.Kind.ASSET,
        "medical_claims_provision_account": ChartOfAccount.Kind.LIABILITY,
        "export_cost_account": ChartOfAccount.Kind.EXPENSE,
        "bonus_expense_account": ChartOfAccount.Kind.EXPENSE,
        "bonus_payable_account": ChartOfAccount.Kind.LIABILITY,
        "salary_increase_expense_account": ChartOfAccount.Kind.EXPENSE,
        "salary_increase_payable_account": ChartOfAccount.Kind.LIABILITY,
        "holiday_allowance_expense_account": ChartOfAccount.Kind.EXPENSE,
        "holiday_allowance_payable_account": ChartOfAccount.Kind.LIABILITY,
    }

    # فروق العملة غير المحققة (4720/5720): إعادة تقييم أرصدة العملات في
    # نهاية الفترة. منفصلة عن المحققة عمدًا — غير المحقق يزول بالسداد أو
    # بتغيّر السعر، وخلطهما يجعل ربحًا غير محقق يبدو محققًا في قائمة الدخل.
    unrealized_fx_gain_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب أرباح فروق عملة غير محققة",
        related_name="settings_unrealized_fx_gain",
    )
    unrealized_fx_loss_account = models.ForeignKey(
        ChartOfAccount,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب خسائر فروق عملة غير محققة",
        related_name="settings_unrealized_fx_loss",
    )

    class Meta:
        verbose_name = "إعدادات محاسبية"
        verbose_name_plural = "إعدادات محاسبية"
        constraints = [
            # حماية على مستوى القاعدة: أي كاتب لا يمر بالسيريالايزر
            # (fixtures، أمر إداري، shell) لا يضع حدًا سالبًا.
            models.CheckConstraint(
                condition=models.Q(logistics_payout_approval_threshold__gte=0),
                name="ck_accounting_settings_payout_threshold_gte_zero",
            ),
            models.CheckConstraint(
                condition=models.Q(owner_wht_rate__gte=0) & models.Q(owner_wht_rate__lte=100),
                name="ck_accounting_settings_owner_wht_rate_range",
            ),
        ]

    def clean(self):
        super().clean()
        for field, kind in self.EXPECTED_KINDS.items():
            account = getattr(self, field, None)
            if account is None:
                continue
            if account.company_id != self.company_id:
                raise ValidationError({field: "الحساب المحاسبي يجب أن يتبع نفس الشركة."})
            if account.kind != kind:
                raise ValidationError(
                    {field: f"الحساب {account.code} نوعه {account.get_kind_display()} ولا يصلح لهذا الربط."}
                )

    def __str__(self):
        return f"إعدادات محاسبية — {self.company}"


class RecurringJournalTemplate(models.Model):
    """قالب قيد متكرر (ه١): بنود ثابتة تُولَّد قيدًا في مواعيدها.

    التوليد الافتراضي **مسودة**: المحاسب يراجعها ويُرحّلها، فلا يدخل الدفاتر
    قيد لم تره عين. والقالب الذي يختار «ترحيل تلقائي» يُرحَّل عند التوليد.
    """

    class Frequency(models.TextChoices):
        WEEKLY = "weekly", "أسبوعي"
        MONTHLY = "monthly", "شهري"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="recurring_journal_templates"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="recurring_journal_templates",
    )
    name = models.CharField("اسم القالب", max_length=200)
    description = models.CharField("بيان القيد", max_length=500, blank=True)
    frequency = models.CharField("الدورية", max_length=10, choices=Frequency.choices, default=Frequency.MONTHLY)
    start_date = models.DateField("تاريخ البداية")
    end_date = models.DateField("تاريخ النهاية", null=True, blank=True)
    day_of_month = models.PositiveSmallIntegerField("يوم الشهر", null=True, blank=True)
    weekday = models.PositiveSmallIntegerField("يوم الأسبوع (٠=الاثنين)", null=True, blank=True)
    auto_post = models.BooleanField("ترحيل تلقائي", default=False)
    is_active = models.BooleanField("نشط", default=True)
    last_generated_on = models.DateField("آخر تاريخ توليد", null=True, blank=True)
    created_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="recurring_journal_templates",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قالب قيد متكرر"
        verbose_name_plural = "قوالب القيود المتكررة"
        ordering = ["name"]

    def __str__(self):
        return self.name


class RecurringJournalTemplateLine(models.Model):
    """بند في قالب قيد متكرر: حساب ومبلغ واتجاه."""

    class Side(models.TextChoices):
        DEBIT = "debit", "مدين"
        CREDIT = "credit", "دائن"

    template = models.ForeignKey(
        RecurringJournalTemplate, on_delete=models.CASCADE, related_name="lines", verbose_name="القالب"
    )
    account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, verbose_name="الحساب", related_name="+"
    )
    side = models.CharField("الاتجاه", max_length=6, choices=Side.choices, default=Side.DEBIT)
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2, default=Decimal("0"))
    note = models.CharField("ملاحظة", max_length=200, blank=True)

    class Meta:
        verbose_name = "بند قالب قيد متكرر"
        verbose_name_plural = "بنود قوالب القيود المتكررة"

    def __str__(self):
        return f"{self.template_id}: {self.account_id} {self.side} {self.amount}"
