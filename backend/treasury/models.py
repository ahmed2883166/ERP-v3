"""نماذج الخزينة: حسابات النقدية/البنوك وحركات القبض والصرف."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class TreasuryAccount(models.Model):
    """حساب خزينة (صندوق نقدية أو حساب بنكي) مربوط بحساب في الدليل."""

    class Kind(models.TextChoices):
        CASH = "CASH", "نقدية (صندوق)"
        BANK = "BANK", "بنك"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_accounts",
    )
    name = models.CharField("اسم الحساب", max_length=255)
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices, default=Kind.CASH)
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الدليل",
        related_name="treasury_accounts",
    )
    opening_balance = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    # الرصيد الافتتاحي بالعملة الأجنبية وسعر صرفه (بند ٤٩): بلا هذين
    # الحقلين كان الافتتاحي يُرحَّل كأنه عملة الشركة ويخرج من إعادة
    # التقييم، فيبقى فرق العملة عليه بلا حساب أبدًا.
    opening_amount_fc = models.DecimalField(
        "الرصيد الافتتاحي بالعملة الأجنبية", max_digits=15, decimal_places=2, null=True, blank=True
    )
    opening_rate = models.DecimalField(
        "سعر صرف الرصيد الافتتاحي", max_digits=14, decimal_places=6, null=True, blank=True
    )
    current_balance = models.DecimalField("الرصيد الحالي", max_digits=15, decimal_places=2, default=Decimal("0"))
    # عملة الحساب: فارغة = عملة الشركة الأساسية. الرصيد الحالي
    # بالعملة الأساسية دائمًا؛ العملة للعرض ولإعادة التقييم.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="treasury_accounts",
    )
    is_active = models.BooleanField("نشط", default=True)
    # الفرع المالك للحساب — الحسابات القديمة تُرحَّل إلى الفرع الرئيسي
    # (ترحيل بيانات)، والجديدة تتطلب فرعًا (يُملأ من الفرع النشط عند الإنشاء).
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="treasury_accounts",
    )

    class Meta:
        verbose_name = "حساب خزينة"
        verbose_name_plural = "حسابات الخزينة"
        ordering = ["company", "name"]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()}) — {self.current_balance}"

    def has_account_movements(self):
        """هل بدأ استخدام حساب الدليل المرتبط فعلًا؟

        حركات الخزينة والتحويلات والرصيد الافتتاحي/الحالي وقيد
        الافتتاح كلها تثبّت الربط. كذلك أي سطر قيد على حساب دليل
        مخصص (خارج أكواد النقدية الثابتة 1000/1010/1020) لا يربطه
        حساب خزينة آخر: فكّ الربط عنه يُخرجه من تصنيف النقدية في
        التدفقات التاريخية رغم بقاء رصيده على الحساب القديم.
        """
        if (
            self.opening_balance
            or self.current_balance
            or self.transactions.exists()
            or self.transfers_out.exists()
            or self.transfers_in.exists()
        ):
            return True
        from accounting.models import JournalEntry, JournalLine

        if JournalEntry.objects.filter(
            company_id=self.company_id, source_type="treasury_opening", source_id=str(self.pk)
        ).exists():
            return True
        account = self.account
        if account.code in {"1000", "1010", "1020"}:
            return False
        if TreasuryAccount.objects.filter(account_id=self.account_id).exclude(pk=self.pk).exists():
            return False
        return JournalLine.objects.filter(entry__company_id=self.company_id, account_id=self.account_id).exists()

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        watched = ("account", "kind", "currency")
        if self.pk and (update_fields is None or any(field in update_fields for field in watched)):
            old = TreasuryAccount.objects.filter(pk=self.pk).select_related("account").first()
            if old is not None and old.has_account_movements():
                if old.account_id != self.account_id:
                    raise ValidationError(
                        {
                            "account": "لا يمكن تغيير حساب الدليل المرتبط بالخزينة بعد وجود حركات أو رصيد عليه؛ "
                            "أنشئ حساب خزينة جديدًا وحوّل الرصيد إليه."
                        }
                    )
                # نوع الخزينة يحدد تصنيف التدفقات النقدية (نقدية/بنك) ويُفحص
                # عند الاسترداد وطرق السداد؛ وعملتها أساس إعادة التقييم.
                # تغييرهما بعد الحركات يعيد كتابة التاريخ: حركات صندوق
                # تصبح «بنكية» بأثر رجعي، ورصيد بعملة يُقيَّم بعملة أخرى.
                if old.kind != self.kind:
                    raise ValidationError(
                        {
                            "kind": "لا يمكن تغيير نوع حساب الخزينة (نقدية/بنك) بعد وجود حركات أو رصيد عليه؛ "
                            "أنشئ حساب خزينة جديدًا بالنوع الصحيح وحوّل الرصيد إليه."
                        }
                    )
                if old.currency_id != self.currency_id:
                    raise ValidationError(
                        {
                            "currency": "لا يمكن تغيير عملة حساب الخزينة بعد وجود حركات أو رصيد عليه؛ "
                            "أنشئ حسابًا بالعملة الصحيحة وحوّل الرصيد إليه."
                        }
                    )
        super().save(*args, **kwargs)


class TreasuryTransaction(models.Model):
    """حركة قبض أو صرف — ترحّل قيدًا عبر خدمة المحاسبة."""

    class Kind(models.TextChoices):
        RECEIPT = "RECEIPT", "قبض"
        PAYMENT = "PAYMENT", "صرف"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_transactions",
    )
    treasury_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="transactions",
    )
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    transaction_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    # الحساب المقابل في القيد (إيراد/مصروف/عميل/مورد...)
    counterpart_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="treasury_transactions",
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="treasury_transaction",
    )
    # مركز تكلفة الحركة (بند ٨٧): يُسند إلى سطر الحساب المقابل فقط إن كان
    # حساب مصروفات تحليلية (6xxx) — نفس نطاق التقرير التحليلي في
    # `post_journal`. حركة على مورد/عميل/أصل تبقى بلا مركز على القيد
    # (ويُحفظ على المستند للعرض) بدل إسقاطه على سطر غير مصروف.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="treasury_transactions",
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
        verbose_name = "حركة خزينة"
        verbose_name_plural = "حركات الخزينة"
        ordering = ["-transaction_date", "-id"]
        indexes = [models.Index(fields=["company", "treasury_account", "transaction_date"])]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} — {self.treasury_account.name}"


class TreasuryFxTransaction(models.Model):
    """حركة خزينة بعملة أجنبية: مبلغ أجنبي وسعر صرف يُحسب به المبلغ الأساسي.

    تُنشأ مسودة أولًا (معاينة)، ثم تُرحَّل بتشغيل صريح فتُنشأ حركة خزينة
    عادية بالمبلغ الأساسي — فلا مسار تقييم ثانٍ ولا رصيد بلا قيد.
    العكس يُنشئ حركة معاكسة ويبقي المستند للأثر.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_fx_transactions",
    )
    treasury_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="fx_transactions",
    )
    kind = models.CharField("النوع", max_length=16, choices=TreasuryTransaction.Kind.choices)
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة",
        related_name="treasury_fx_transactions",
    )
    amount_fc = models.DecimalField("المبلغ بالعملة الأجنبية", max_digits=15, decimal_places=2)
    exchange_rate = models.DecimalField("سعر الصرف", max_digits=18, decimal_places=6)
    base_amount = models.DecimalField("المبلغ الأساسي", max_digits=15, decimal_places=2)
    transaction_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    counterpart_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="treasury_fx_transactions",
    )
    # ب-2: القيمة الدفترية (بالأساسية) للذمة التي يُقفلها القبض — بلا
    # ربط شريك على المستند هي الطريقة الصريحة لقياس فرق العملة المحقق
    # عند القبض: المقابل يُقفل بها والفرق عن الأساسي ربح/خسارة محققة.
    # فارغة = قبض عادي بلا ذمة مقفلة (المقابل بالمبلغ الأساسي كما كان).
    counterpart_book_amount = models.DecimalField(
        "القيمة الدفترية للطرف المقابل", max_digits=15, decimal_places=2, null=True, blank=True
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    treasury_transaction = models.OneToOneField(
        TreasuryTransaction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fx_source",
        verbose_name="حركة الخزينة",
    )
    reversal_transaction = models.OneToOneField(
        TreasuryTransaction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fx_reversal",
        verbose_name="حركة العكس",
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
        verbose_name = "حركة خزينة بعملة أجنبية"
        verbose_name_plural = "حركات الخزينة بالعملات الأجنبية"
        ordering = ["-transaction_date", "-id"]
        indexes = [models.Index(fields=["company", "status", "transaction_date"])]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount_fc} {self.currency.code} — {self.treasury_account.name}"


class TreasuryTransfer(models.Model):
    """تحويل أموال بين حسابي خزينة — قيد واحد: مدين المستقبِل / دائن المرسِل.

    الرصيدان التشغيليان يتحركان في المعاملة نفسها مع القيد، فلا
    يظهر فرق في مطابقة الخزينة مع الدليل. العكس يردّ الطرفين.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_transfers",
    )
    from_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="من حساب",
        related_name="transfers_out",
    )
    to_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="إلى حساب",
        related_name="transfers_in",
    )
    # المبلغ بعملة الشركة الخارج من حساب المصدر (قيمة دفتره عند المصدر
    # الأجنبي). هو ما يتحرك به رصيد المرسِل في الدليل والخزينة.
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    # تحويل بين حسابين بعملة أجنبية: المبلغ الأجنبي وسعر الصرف إلزاميان،
    # فالمبلغ الأساسي وحده لا يمكن تقييمه بعدها بسعر الإقفال (IAS 21).
    # يُبقى للتوافق مع المستندات القديمة؛ الجديد يُكتب في from_amount/to_amount.
    amount_fc = models.DecimalField("المبلغ الأجنبي", max_digits=15, decimal_places=2, null=True, blank=True)
    # سعر الصرف المستخدم: بعملة الشركة لكل وحدة من الطرف الأجنبي (الوجهة إن
    # كانت أجنبية، وإلا المصدر). الصفر والسالب مرفوضان.
    exchange_rate = models.DecimalField("سعر الصرف", max_digits=18, decimal_places=6, null=True, blank=True)
    # بند ٥٠ — تحويل بين عملتين مختلفتين: كل طرف بمبلغه بعملته هو، فلا
    # يختلط رصيدان ولا يُخمَّن مبلغ الطرف الثاني من الأول.
    from_amount = models.DecimalField(
        "المبلغ من الحساب المصدر بعملته", max_digits=15, decimal_places=2, null=True, blank=True
    )
    to_amount = models.DecimalField(
        "المبلغ المستلم بعملة الحساب الوجهة", max_digits=15, decimal_places=2, null=True, blank=True
    )
    # قيمة الطرف المستلم بعملة الشركة بسعر التحويل المستخدم — الطرف المدين
    # في القيد. تختلف عن amount عند اختلاف العملتين، والفرق بينهما فرق
    # عملة محقق (fx_difference) يُقيَّد على حساب فروق العملة لا إيرادًا ولا مصروفًا تشغيليًا.
    to_base_amount = models.DecimalField(
        "قيمة المبلغ المستلم بعملة الشركة", max_digits=15, decimal_places=2, null=True, blank=True
    )
    fx_difference = models.DecimalField("فرق العملة المحقق", max_digits=15, decimal_places=2, default=Decimal("0"))
    transfer_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="treasury_transfer",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="treasury_transfer_reversal",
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
        verbose_name = "تحويل بين حسابات الخزينة"
        verbose_name_plural = "التحويلات بين حسابات الخزينة"
        ordering = ["-transfer_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_account=models.F("to_account")),
                name="ck_treasury_transfer_distinct_accounts",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="ck_treasury_transfer_amount_positive"),
        ]

    def __str__(self):
        return f"تحويل {self.amount} من {self.from_account.name} إلى {self.to_account.name}"


class TreasuryFxRevaluationAdjustment(models.Model):
    """أثر قيد فروق العملة غير المحققة على رصيد خزينة واحدة.

    القيد يُرحَّل على حساب الدليل، ورصيد الخزينة التشغيلي
    (`TreasuryAccount.current_balance`) هو ما تقارنه شاشة المطابقة
    بالدليل؛ فبلا هذا الصف يتحرك الدليل وحده ويبقى فرق دائم في
    المطابقة. يُسجَّل الفرق لكل خزينة على حدة لأن عدة خزائن قد
    تتشارك حساب دليل واحدًا فلا يمكن استخراج نصيب كل واحدة من
    سطور القيد بعد الترحيل. عكس القيد يردّ نفس الفروق.
    """

    entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.CASCADE,
        verbose_name="قيد إعادة التقييم",
        related_name="fx_revaluation_adjustments",
    )
    treasury_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="fx_revaluation_adjustments",
    )
    amount = models.DecimalField("الفرق المطبَّق على الرصيد", max_digits=15, decimal_places=2)

    class Meta:
        verbose_name = "أثر إعادة تقييم على خزينة"
        verbose_name_plural = "آثار إعادة التقييم على الخزائن"
        ordering = ["entry", "treasury_account"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "treasury_account"],
                name="uniq_fx_revaluation_adjustment_entry_account",
            ),
        ]

    def __str__(self):
        return f"{self.treasury_account.name}: {self.amount}"


class TreasuryDailyClosing(models.Model):
    """إقفال يوم خزينة واحدة: عدّ فعلي مقابل الدفاتر، والفرق يُرحَّل.

    الإقفال يقفل **اليوم** لا العدّ وحده: بعده لا تُقبل حركة على هذه
    الخزينة بتاريخه أو أقدم إلا بعكس الإقفال نفسه. المتوقع محسوب من
    الأستاذ (افتتاحي + حركات اليوم) ومطابَق برصيد الحساب في نهاية اليوم،
    وأي أثر مباشر على الحساب يظهر في «تسويات أخرى» بدل أن يُخفى.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مقفول"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_daily_closings",
    )
    treasury_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="daily_closings",
    )
    # فرع الخزينة وقت الإقفال: عزل قوائم الإقفالات كبقية مستندات الخزينة.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="treasury_daily_closings",
    )
    closing_date = models.DateField("تاريخ الإقفال")
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    # لقطة اليوم كما كانت في الدفاتر لحظة الإقفال — لا تُعاد حسابها لاحقًا،
    # فالإقفال شهادة على أرقام لا على استعلام متغيّر.
    opening_balance = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    receipts_total = models.DecimalField("إجمالي القبض", max_digits=15, decimal_places=2, default=Decimal("0"))
    payments_total = models.DecimalField("إجمالي الصرف", max_digits=15, decimal_places=2, default=Decimal("0"))
    transfers_in_total = models.DecimalField("تحويلات واردة", max_digits=15, decimal_places=2, default=Decimal("0"))
    transfers_out_total = models.DecimalField("تحويلات صادرة", max_digits=15, decimal_places=2, default=Decimal("0"))
    fx_adjustments_total = models.DecimalField(
        "فروق إعادة تقييم العملة", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    other_adjustments = models.DecimalField(
        "تسويات أخرى على الحساب", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    expected_balance = models.DecimalField("الرصيد المتوقع", max_digits=15, decimal_places=2, default=Decimal("0"))
    counted_balance = models.DecimalField("المبلغ المعدود", max_digits=15, decimal_places=2, default=Decimal("0"))
    difference = models.DecimalField("الفرق", max_digits=15, decimal_places=2, default=Decimal("0"))
    # سبب الفرق إجباري حين يوجد فرق (يفرضه الخدمة، لا قاعدة البيانات:
    # الإقفال بلا فرق لا سبب له أصلًا).
    difference_reason = models.CharField("سبب الفرق", max_length=500, blank=True)
    notes = models.CharField("ملاحظات", max_length=500, blank=True)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد فرق الإقفال",
        related_name="treasury_daily_closing",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الإقفال",
        related_name="treasury_daily_closing_reversal",
    )
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)
    reversal_reason = models.CharField("سبب العكس", max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقفال يومي لخزينة"
        verbose_name_plural = "الإقفالات اليومية للخزائن"
        ordering = ["-closing_date", "-id"]
        indexes = [models.Index(fields=["company", "treasury_account", "closing_date"])]
        constraints = [
            # يوم واحد مقفول لكل خزينة؛ المعكوس يبقى في السجل للأثر
            # ولا يمنع إقفالًا جديدًا لنفس اليوم.
            models.UniqueConstraint(
                fields=["treasury_account", "closing_date"],
                condition=models.Q(status="POSTED"),
                name="uniq_treasury_daily_closing_posted_day",
            ),
            models.CheckConstraint(
                condition=models.Q(counted_balance__gte=0),
                name="ck_treasury_daily_closing_counted_non_negative",
            ),
        ]

    def __str__(self):
        return f"إقفال {self.treasury_account.name} — {self.closing_date} ({self.get_status_display()})"
