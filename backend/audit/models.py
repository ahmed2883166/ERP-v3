"""نماذج سجل التدقيق غير القابل للتعديل — توثيق من فعل ماذا ومتى.

الآلية مأخوذة من البرنامج القديم (erpsystem، nexus_next/backend/audit):
حدث تدقيق واحد لكل إجراء (إنشاء/تعديل/حذف/ترحيل/عكس/اعتماد/رفض/إرسال
للاعتماد)، مع الفاعل والشركة والمستند والتفاصيل (قديم ← جديد)،
والثبات مضمون على مستوى الموديل نفسه (لا حفظ ثانٍ ولا حذف ولا تحديث
جماعي)، حتى لا يستطيع أحد مسح أثره بعد وقوعه.
"""

from django.conf import settings
from django.db import models


class ImmutableAuditQuerySet(models.QuerySet):
    """مجموعة استعلامات تمنع تعديل أو حذف أحداث التدقيق."""

    def update(self, **kwargs):
        raise TypeError("Audit log entries are immutable.")

    def delete(self):
        raise TypeError("Audit log entries are immutable.")


class AuditLog(models.Model):
    """سجل تدقيق واحد: فعل + فاعل + مستند + وقت + تفاصيل."""

    class Action(models.TextChoices):
        CREATE = "create", "إنشاء"
        UPDATE = "update", "تعديل"
        DELETE = "delete", "حذف"
        POST = "post", "ترحيل"
        REVERSE = "reverse", "عكس"
        APPROVE = "approve", "اعتماد"
        REJECT = "reject", "رفض"
        CANCEL = "cancel", "إلغاء"
        SUBMIT = "submit", "إرسال للاعتماد"
        START = "start", "بدء العدّ"
        SEND = "send", "إرسال للعميل"
        ACCEPT = "accept", "قبول"
        CONFIRM = "confirm", "تأكيد"
        # تسليم البوليصة حدث مستقل عن «تأكيد»: السجل يميّز وصول الشحنة
        # عن اعتماد أمرها.
        DELIVER = "deliver", "تسليم"
        CONVERT = "convert", "تحويل لمستند آخر"
        CLOSE = "close", "إقفال سنة مالية"
        REOPEN = "reopen", "إعادة فتح سنة مالية"
        BACKUP = "backup", "نسخة احتياطية"
        RESTORE = "restore", "استعادة نسخة"
        RESET = "reset", "تصفير البرنامج"
        MATCH = "match", "مطابقة بنك"
        CONFIRM_NEGATIVE_TREASURY = (
            "confirm_negative_treasury",
            "تأكيد رصيد خزينة سالب",
        )
        CONFIRM_BUDGET_OVERRUN = (
            "confirm_budget_overrun",
            "تأكيد تجاوز موازنة",
        )
        # ٣٣ حرفًا: كان أطول من عمود 32 فينهار إقفال السنة بخطأ قاعدة بيانات
        # عند تأكيد «مسودة تأمين لوجستيات» (بند ٧ من تقرير الست سنوات).
        CONFIRM_LOGISTICS_INSURANCE_DRAFT = (
            "confirm_logistics_insurance_draft",
            "تأكيد مسودة تأمين لوجستيات",
        )
        # تحذير مسجَّل: العملية مرّت (لم تُمنع) لكنها تستحق انتباهًا —
        # مثل قيد يدوي على حساب رقابي يُربك مطابقة دفتره الفرعي.
        WARN = "warn", "تحذير"
        CALCULATE = "calculate", "احتساب"
        RECALCULATE = "recalculate", "إعادة احتساب"
        EXPORT = "export", "تصدير ملف"
        IMPORT = "import", "استيراد ملف"
        # دفعات العملاء المقدمة: كل تخصيص/فك تخصيص/رد له أثره المحاسبي
        # الخاص (2140 مع 1100 أو الخزينة)، فيُسمّى صراحة في السجل.
        ALLOCATE = "allocate", "تخصيص دفعة مقدمة"
        REVERSE_ALLOCATION = "reverse_allocation", "عكس تخصيص دفعة مقدمة"
        REFUND = "refund", "رد من دفعة مقدمة"
        REVERSE_REFUND = "reverse_refund", "عكس رد من دفعة مقدمة"
        LOCK_AUTO_ALLOCATION = "lock_auto_allocation", "قفل التخصيص التلقائي لدفعة مقدمة"
        UNLOCK_AUTO_ALLOCATION = "unlock_auto_allocation", "فتح قفل التخصيص التلقائي لدفعة مقدمة"

    # قابلة للفراغ: تصفير شركة يفصل سجلها التدقيقي عنها ولا يمحوه،
    # فيبقى الدليل بعد حذف الشركة (company=NULL).
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الشركة",
        related_name="audit_logs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المستخدم",
        related_name="audit_logs",
    )
    # فرع الحدث: فرع المستند المُدوَّن، وإلا فرع الفاعل. يقبل الفراغ
    # كبقية السجل: حدث نظامي (بلا فاعل ولا مستند) أو حدث أُنشئ قبل
    # إضافة العمود ولم يكن انتسابه لفرع واضحًا. والصف بلا فرع يبقى
    # ظاهرًا في كل الفروع حتى يُنسب — قاعدة المشروع نفسها
    # (core.permissions.branch_scope_q).
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="audit_logs",
    )
    action = models.CharField(
        "الإجراء",
        max_length=40,
        choices=Action.choices,
        db_index=True,
    )
    # نوع المستند: sales_invoice, purchase_order, journal_entry, ...
    resource_type = models.CharField("نوع المستند", max_length=40, db_index=True)
    object_id = models.PositiveIntegerField(
        "معرّف المستند",
        null=True,
        blank=True,
        db_index=True,
    )
    # وسم بشري للمستند (رقم الفاتورة، رقم القيد، ...).
    label = models.CharField("بيان المستند", max_length=120, blank=True)
    # تفاصيل: قيم قديمة ← جديدة للتعديلات، أو سبب الرفض، أو المبلغ، ...
    details = models.JSONField("التفاصيل", default=dict, blank=True)
    created_at = models.DateTimeField(
        "وقت الحدث",
        auto_now_add=True,
        db_index=True,
    )

    objects = ImmutableAuditQuerySet.as_manager()

    class Meta:
        verbose_name = "سجل تدقيق"
        verbose_name_plural = "سجل التدقيق"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("company", "created_at"), name="audit_company_created_idx"),
            models.Index(fields=("user", "created_at"), name="audit_user_created_idx"),
            models.Index(fields=("resource_type", "created_at"), name="audit_resource_created_idx"),
            models.Index(fields=("branch", "created_at"), name="audit_branch_created_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Audit log entries are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Audit log entries are immutable.")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} — {self.get_action_display()} {self.label}"


class DocumentNote(models.Model):
    """ملاحظة داخلية على مستند — «تاب ملاحظة» في سجل المستند.

    ليست حدث تدقيق: التدقيق سجل لا يُمحى لمن فعل ماذا، أما الملاحظة
    فرأي إنساني يُكتب ويُقرأ على المستند نفسه (نفس «Log a note» في
    أودو). لذلك لها كاتب ووقت، ولا تُخلط بأحداث التدقيق في الجدول.

    الشركة والمستند بنفس نمط AuditLog: النوع `resource_type` والمعرّف
    `object_id`، فيصلح لأي مستند في البرنامج بلا عمود لكل نوع.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="الشركة",
        related_name="document_notes",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="كاتب الملاحظة",
        related_name="document_notes",
    )
    resource_type = models.CharField("نوع المستند", max_length=40, db_index=True)
    object_id = models.PositiveIntegerField("معرّف المستند", db_index=True)
    body = models.TextField("الملاحظة")
    created_at = models.DateTimeField("وقت الملاحظة", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "ملاحظة على مستند"
        verbose_name_plural = "ملاحظات المستندات"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(
                fields=("company", "resource_type", "object_id", "created_at"),
                name="note_document_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} — {self.body[:40]}"
