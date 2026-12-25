"""نماذج الاعتمادات المالية: سياسة اعتماد الخصومات + طلبات اعتماد
مالية عامة.

- سياسة الخصم: حد نسبة وحد مبلغ لكل شركة ولكل نوع مستند (فاتورة بيع /
  فاتورة شراء / أمر شراء / دفعة). تجاوز أي حد يتطلب طلب اعتماد مالي
  معتمدًا قبل الترحيل، وإلا رُفض الترحيل برسالة واضحة بالسبب.
- طلب الاعتماد المالي: بوابة الاعتماد العامة للمستندات التي لا اعتماد
  لها أصلًا (فاتورة شراء / أمر شراء / دفعة مورّد / حركة خزينة / شراء
  أصول) ولتجاوز حد الخصم في فاتورة البيع. النمط مأخوذ من اعتماد فواتير
  المبيعات (retail/services.py::approve_sales_invoice): الحالة على
  الطلب نفسه، ولا يجوز لمنشئ الطلب أن يعتمده، والرفض بسبب مكتوب.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

MONEY = {"max_digits": 15, "decimal_places": 2}


class DiscountApprovalPolicy(models.Model):
    """حدود الخصم المسموح بها لكل شركة — تجاوزها يحتاج اعتمادًا."""

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="discount_policy",
    )
    # حد النسبة % وحد المبلغ (بالعملة الأساسية) لكل نوع مستند؛
    # فارغ = بلا حد على هذا البعد. تجاوز أيٍّ منهما يوجب الاعتماد.
    sales_max_discount_pct = models.DecimalField(
        "حد نسبة خصم فاتورة البيع %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    sales_max_discount_amount = models.DecimalField("حد مبلغ خصم فاتورة البيع", **MONEY, null=True, blank=True)
    purchase_max_discount_pct = models.DecimalField(
        "حد نسبة خصم فاتورة الشراء %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    purchase_max_discount_amount = models.DecimalField("حد مبلغ خصم فاتورة الشراء", **MONEY, null=True, blank=True)
    order_max_discount_pct = models.DecimalField(
        "حد نسبة خصم أمر الشراء %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    order_max_discount_amount = models.DecimalField("حد مبلغ خصم أمر الشراء", **MONEY, null=True, blank=True)
    payment_max_discount_pct = models.DecimalField(
        "حد نسبة خصم الدفعة %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    payment_max_discount_amount = models.DecimalField("حد مبلغ خصم الدفعة", **MONEY, null=True, blank=True)
    # الطبقة الثانية: فوق هذا الحد لا يعتمده إلا حامل
    # approvals:approve_high («اعتماد فوق حد المدير»)؛ وبين الحد العادي
    # وهذا الحد يعتمده أي حامل approvals:approve. فارغ = لا طبقة ثانية.
    sales_manager_discount_pct = models.DecimalField(
        "حد نسبة خصم البيع لاعتماد المدير %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    sales_manager_discount_amount = models.DecimalField(
        "حد مبلغ خصم البيع لاعتماد المدير", **MONEY, null=True, blank=True
    )
    # حد خصم السطر: سطر خصمه أعلى من كده يحتاج اعتمادًا ولو كان إجمالي
    # المستند داخل الحد. فارغ = نفس حد المستند.
    line_max_discount_pct = models.DecimalField(
        "حد نسبة خصم السطر %", max_digits=5, decimal_places=2, null=True, blank=True
    )

    class ValidityMode(models.TextChoices):
        NONE = "NONE", "بلا انتهاء"
        HOURS = "HOURS", "عدد ساعات"
        SAME_DAY = "SAME_DAY", "حتى نهاية اليوم"

    # صلاحية الاعتماد: الاعتماد بعد انتهاء صلاحيته لا يغطي ترحيلًا.
    approval_validity_mode = models.CharField(
        "صلاحية الاعتماد", max_length=12, choices=ValidityMode.choices, default=ValidityMode.NONE
    )
    approval_validity_hours = models.PositiveSmallIntegerField("عدد ساعات صلاحية الاعتماد", null=True, blank=True)
    is_active = models.BooleanField("مفعّلة", default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="آخر من عدّلها",
    )
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    # رفع حد الخصم (أو تعطيل السياسة) لا يسري بيد واحدة: يُحفظ هنا كطلب
    # معلّق حتى يعتمده مستخدم آخر بصلاحية approvals:approve. بلا ذلك يكفي
    # رفع الحد ثم ترحيل خصم ٩٠٪ ثم إعادته في خطوتين، والتدقيق يسجّل ولا
    # يمنع (M-032). التضييق (خفض حد أو تفعيل السياسة) يسري فورًا: يقيّد
    # لا يوسّع.
    pending_changes = models.JSONField("تغييرات معلّقة (رفع حدود)", default=dict, blank=True)
    pending_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pending_discount_policy_changes",
        verbose_name="طالب رفع الحد",
    )
    pending_requested_at = models.DateTimeField("وقت طلب رفع الحد", null=True, blank=True)

    class Meta:
        verbose_name = "سياسة اعتماد الخصومات"
        verbose_name_plural = "سياسات اعتماد الخصومات"

    def __str__(self):
        return f"سياسة خصم — {self.company.name}"

    def caps_for(self, doc_type: str):
        """(حد النسبة، حد المبلغ) لنوع مستند — (None, None) إن لم يوجد."""
        mapping = {
            FinancialApprovalRequest.DocType.SALES_INVOICE: (
                self.sales_max_discount_pct,
                self.sales_max_discount_amount,
            ),
            FinancialApprovalRequest.DocType.PURCHASE_INVOICE: (
                self.purchase_max_discount_pct,
                self.purchase_max_discount_amount,
            ),
            FinancialApprovalRequest.DocType.PURCHASE_ORDER: (
                self.order_max_discount_pct,
                self.order_max_discount_amount,
            ),
            FinancialApprovalRequest.DocType.SUPPLIER_PAYMENT: (
                self.payment_max_discount_pct,
                self.payment_max_discount_amount,
            ),
            # المرتجع عكس البيع: نفس حدوده، فلا إعداد جديد (M-035).
            FinancialApprovalRequest.DocType.SALES_RETURN: (
                self.sales_max_discount_pct,
                self.sales_max_discount_amount,
            ),
            # طلب المطعم بيع: خصمه (سعر بند أقل من القائمة) بنفس حدود
            # البيع، فلا إعداد ثالث لصاحب الشركة يضبطه وحدوده.
            FinancialApprovalRequest.DocType.RESTAURANT_ORDER: (
                self.sales_max_discount_pct,
                self.sales_max_discount_amount,
            ),
        }
        return mapping.get(doc_type, (None, None))

    def manager_caps_for(self, doc_type: str):
        """(حد نسبة المدير، حد مبلغ المدير) — (None, None) = لا طبقة ثانية."""
        if doc_type in (
            FinancialApprovalRequest.DocType.SALES_INVOICE,
            FinancialApprovalRequest.DocType.SALES_RETURN,
            FinancialApprovalRequest.DocType.RESTAURANT_ORDER,
        ):
            return self.sales_manager_discount_pct, self.sales_manager_discount_amount
        return None, None

    def line_cap_pct(self, doc_type: str):
        """حد خصم السطر — نفس حد المستند إن لم يُضبط حد مستقل للسطر."""
        if doc_type not in (
            FinancialApprovalRequest.DocType.SALES_INVOICE,
            FinancialApprovalRequest.DocType.SALES_RETURN,
            FinancialApprovalRequest.DocType.RESTAURANT_ORDER,
        ):
            return None
        if self.line_max_discount_pct is not None:
            return self.line_max_discount_pct
        return self.sales_max_discount_pct


class FinancialApprovalRequest(models.Model):
    """طلب اعتماد مالي عام على مستند — DRAFT ← PENDING ← APPROVED/REJECTED."""

    class DocType(models.TextChoices):
        SALES_INVOICE = "SALES_INVOICE", "فاتورة بيع"
        PURCHASE_INVOICE = "PURCHASE_INVOICE", "فاتورة شراء"
        PURCHASE_ORDER = "PURCHASE_ORDER", "أمر شراء"
        SUPPLIER_PAYMENT = "SUPPLIER_PAYMENT", "دفعة مورّد"
        SALES_RETURN = "SALES_RETURN", "مرتجع بيع"
        MANUAL_JOURNAL = "MANUAL_JOURNAL", "قيد يدوي"
        TREASURY_MOVEMENT = "TREASURY_MOVEMENT", "حركة خزينة"
        TREASURY_TRANSFER = "TREASURY_TRANSFER", "تحويل خزينة"
        ASSET_PURCHASE = "ASSET_PURCHASE", "شراء أصول"
        # طلب مطعم: البند يُباع بأقل من سعر القائمة بسبب مكتوب، وهذا خصم
        # فعلي لا يمرّ بأي بوابة اعتماد في المطعم — نفس ثغرة فاتورة البيع
        # (بند ٢٨ في تقرير المطعم).
        RESTAURANT_ORDER = "RESTAURANT_ORDER", "طلب مطعم"
        OWNER_CLAIM_SETTLEMENT = "OWNER_CLAIM_SETTLEMENT", "تسوية مطالبة مشحون له"
        INSURANCE_RELEASE = "INSURANCE_RELEASE", "صرف تأمين صاحب العربية"
        OWNER_ADVANCE = "OWNER_ADVANCE", "دفعة مقدمة لصاحب العربية"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        PENDING = "PENDING", "بانتظار الاعتماد"
        APPROVED = "APPROVED", "معتمد"
        REJECTED = "REJECTED", "مرفوض"
        # ملغى: قرار إداري بإنهاء الطلب بلا رفض — منشئه سحب طلبه أو المدير
        # أغلق طلبًا عالقًا. لازم حالة مستقلة عن REJECTED: «مرفوض» حكم على
        # المستند يظهر لمنشئه كرفض، و«ملغى» سحب الطلب نفسه. والحالتان
        # تحرّران المستند من الحظر (قيد الطلب المفتوح يخص DRAFT/PENDING).
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="approval_requests",
    )
    doc_type = models.CharField("نوع المستند", max_length=24, choices=DocType.choices)
    # معرّف المستند (PK) ورقمه للعرض — بلا FK حتى لا يتشابك الموديول
    # مع كل تطبيقات المستندات؛ تُحلّ اللقطة وقت الإنشاء من الخدمة.
    document_id = models.PositiveIntegerField("معرّف المستند")
    document_number = models.CharField("رقم المستند", max_length=64)
    requested_amount = models.DecimalField("المبلغ المطلوب", **MONEY, default=Decimal("0"))
    # الخصم وقت الطلب (لتجاوز حد الخصم): الاعتماد يغطي خصمًا حتى هذه
    # القيم؛ زيادة الخصم بعد الاعتماد تحتاج طلبًا جديدًا.
    discount_pct = models.DecimalField("نسبة الخصم % وقت الطلب", max_digits=5, decimal_places=2, null=True, blank=True)
    discount_amount = models.DecimalField("مبلغ الخصم وقت الطلب", **MONEY, null=True, blank=True)
    reason = models.TextField("سبب طلب الاعتماد")
    # لقطة المستند وقت الطلب (رقم/طرف/إجمالي/خصم/حالة) — للمراجعة
    # والمقارنة، لا تُعتمد عليها القيود (المستند قد يتغير بعدها).
    snapshot = models.JSONField("لقطة المستند", default=dict, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    rejection_reason = models.TextField("سبب الرفض", blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="طلبه",
        related_name="approval_requests_made",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="اعتمده",
        related_name="approval_requests_decided",
    )
    approved_at = models.DateTimeField("وقت القرار", null=True, blank=True)
    # صلاحية الاعتماد: تُحسب من سياسة الشركة لحظة الاعتماد. بعدها لا يغطي
    # الاعتماد أي ترحيل — اعتماد خصم قديم لا يظل مفتاحًا مفتوحًا للأبد.
    valid_until = models.DateTimeField("الاعتماد صالح حتى", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "طلب اعتماد مالي"
        verbose_name_plural = "طلبات الاعتماد المالي"
        ordering = ["-created_at"]
        constraints = [
            # طلب مفتوح واحد فقط لكل مستند (مسودة أو بانتظار الاعتماد).
            models.UniqueConstraint(
                fields=["company", "doc_type", "document_id"],
                condition=models.Q(status__in=["DRAFT", "PENDING"]),
                name="uq_approval_request_open_per_document",
            ),
        ]

    def is_expired(self, at=None) -> bool:
        """هل انتهت صلاحية الاعتماد؟ بلا صلاحية محددة = لا ينتهي."""
        if self.valid_until is None:
            return False
        return (at or timezone.now()) >= self.valid_until

    def __str__(self):
        return f"طلب اعتماد {self.get_doc_type_display()} {self.document_number} — {self.get_status_display()}"
