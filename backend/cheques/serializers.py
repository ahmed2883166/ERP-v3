"""مسلسلات الشيكات."""

from decimal import Decimal

from rest_framework import serializers

from accounting.models import ChartOfAccount
from core.models import Currency
from core.serializers import CompanyScopedRelatedFieldsMixin
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import BANK_NAME_MAX, CHEQUE_NUMBER_MAX, INVOICE_NUMBER_MAX


def _invoice_numbers(kind, company_id, invoice_ids):
    """أرقام الفواتير المشار إليها في خطة التوزيع — استعلام واحد لكل شيك.

    الفواتير في موديولات نشاط، والاستيراد كسول حتى لا يرتبط موديول
    النواة بها عند التحميل.
    """
    ids = [pk for pk in invoice_ids if pk]
    if not ids or company_id is None:
        return {}
    if kind == Cheque.Kind.RECEIVED:
        from retail.models import SalesInvoice

        return dict(SalesInvoice.objects.filter(company_id=company_id, pk__in=ids).values_list("pk", "number"))
    from purchasing.models import PurchaseInvoice

    return dict(PurchaseInvoice.objects.filter(company_id=company_id, pk__in=ids).values_list("pk", "number"))


class ChequeBounceFeeSerializer(serializers.Serializer):
    """رسوم ارتداد: مبلغ، حساب المصروف، وحساب الخزينة الذي خصمها (اختياري)."""

    amount = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))
    expense_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    fee_date = serializers.DateField(required=False)
    # ارتداد حقيقي ثانٍ في نفس اليوم: تأكيد صريح + سبب (TRE-6).
    confirm_duplicate_bounce = serializers.BooleanField(required=False, default=False)
    duplicate_bounce_reason = serializers.CharField(required=False, allow_blank=True, default="")
    # fix3-6: تحميل الرسوم على العميل (1100) بدل المصروف البنكي.
    charge_to_customer = serializers.BooleanField(required=False, default=False)


class ChequeReplaceSerializer(serializers.Serializer):
    """شيك بديل لشيك مرتد — بيانات الورقة الجديدة وحدها.

    بقية الحقول (النوع، الطرف، حساب البنك، الفرع، الفاتورة المرتبطة)
    تُنسخ من الشيك المرتد: البديل ورقة أخرى للالتزام نفسه، فلا تُكتب
    يدويًا وتُخطئ. الحقول الاختيارية هنا تُترك فارغة فتُنسخ أيضًا.
    """

    cheque_number = serializers.CharField(max_length=CHEQUE_NUMBER_MAX)
    bank_name = serializers.CharField(max_length=BANK_NAME_MAX, required=False, allow_blank=True)
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, required=False, min_value=Decimal("0.01"))
    issue_date = serializers.DateField(required=False)
    due_date = serializers.DateField(required=False)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=4000)
    # بند ٦: الشيك البديل ورقة أجنبية مثل أصله. الحقول اختيارية: تُترك
    # فارغة فتُورَّث من الشيك المرتد (العملة والسعر والقيمة الأجنبية).
    currency = serializers.PrimaryKeyRelatedField(queryset=Currency.objects.all(), required=False, allow_null=True)
    exchange_rate = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True, min_value=Decimal("0.000001")
    )
    amount_fc = serializers.DecimalField(
        max_digits=15, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )


class ChequePlanRowSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سطر خطة توزيع الشيك كما تعرضه الشاشة: فاتورة برقمها ومبلغها."""

    id = serializers.IntegerField(read_only=True)
    invoice_id = serializers.IntegerField(read_only=True)
    invoice_number = serializers.CharField(read_only=True, allow_blank=True)
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)


class ChequeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    partner_name = serializers.CharField(read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True, default=None)
    journal_entry_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_entry_number = serializers.CharField(source="reversal_entry.number", read_only=True, default=None)
    is_overdue = serializers.BooleanField(read_only=True)
    # M-013: الربط بين الشيك المرتد/الملغى وبديله — بالاسم للعرض،
    # وبالبدائل للشيك الأصلي.
    replaces_number = serializers.CharField(source="replaces.cheque_number", read_only=True, default=None)
    replaced_by = serializers.SerializerMethodField()
    # خطة التوزيع: فواتير محددة بمبالغ — رابط لكل فاتورة في الشاشة.
    allocations = serializers.SerializerMethodField()
    # رسوم الارتداد: مجموع حركات الخزينة الموسومة بمصدر cheque_bounce_fee
    # لهذا الشيك. لا عمود في الموديل — المصدر هو الربط الموثوق.
    bounce_fees_total = serializers.SerializerMethodField()
    # fix3-4: الشاشة تحتاج معرفة أن قيدًا رُحّل عند التسجيل (مؤجل مفعّل)
    # حتى لا تقول «بلا أي قيد» كذبًا.
    post_dated_posted = serializers.SerializerMethodField()

    def get_post_dated_posted(self, obj):
        return bool(
            obj.post_dated_issue_payment_id or obj.post_dated_interim_entry_id or obj.post_dated_receipt_entry_id
        )

    # خدمي 11: ترحيل الشيك المؤجل (واردًا لأوراق القبض أو صادرًا
    # لشيكات مستحقة) محكوم بعلم الشركة المطفأ افتراضيًا. بلا إظهار
    # صريح يقرأ المستخدم ذمة العميل في 1100 كأن لا شيك استُلم.
    # الحقلان إعلان فقط — لا تغيير في الافتراضي ولا أثر رجعي.
    post_dated_posting_enabled = serializers.SerializerMethodField()
    accounting_warning_ar = serializers.SerializerMethodField()

    def get_post_dated_posting_enabled(self, obj):
        return bool(getattr(obj.company, "post_dated_cheques_enabled", False))

    def get_accounting_warning_ar(self, obj):
        from core.clock import today as clock_today

        if self.get_post_dated_posting_enabled(obj):
            return ""
        if obj.journal_entry_id:
            return ""
        if obj.status not in (Cheque.Status.PENDING, Cheque.Status.UNDER_COLLECTION, Cheque.Status.DUE):
            return ""
        if not obj.due_date or obj.due_date <= clock_today():
            return ""
        if obj.kind == Cheque.Kind.RECEIVED:
            return (
                "شيك وارد مؤجل بلا قيد أوراق قبض: ترحيل الشيكات المؤجلة موقوف في إعدادات الشركة، "
                "فالذمة باقية على العميل (1100) حتى التحصيل — فعّل المفتاح من صفحة الشركة "
                "لترحيل الشيكات الجديدة عند الاستلام (بلا أثر رجعي على هذا الشيك)."
            )
        return (
            "شيك صادر مؤجل بلا قيد عند الإصدار: ترحيل الشيكات المؤجلة موقوف في إعدادات الشركة، "
            "فذمة المورد باقية حتى الصرف — فعّل المفتاح من صفحة الشركة لترحيل الشيكات الجديدة "
            "عند الإصدار (بلا أثر رجعي على هذا الشيك)."
        )

    # قيود الشيك نفسه: تُقرأ من روابطه المحفوظة (تحصيل/صرف، إيداع للتحصيل،
    # إصدار أو استلام مؤجل، وقيود التحصيل الجزئي) بلا استعلام إضافي لكل
    # صف — الشاشة تعرضها كسطر «قيود اليومية» بلا بحث في دفتر اليومية.
    journal_entries = serializers.SerializerMethodField()

    def get_journal_entries(self, obj):
        from accounting.models import JournalEntry

        entry_ids = {
            entry_id
            for entry_id in (
                obj.journal_entry_id,
                obj.under_collection_entry_id,
                obj.post_dated_interim_entry_id,
                obj.post_dated_receipt_entry_id,
            )
            if entry_id
        }
        if obj.pk:
            entry_ids |= {
                entry_id for entry_id in obj.clearances.values_list("journal_entry_id", flat=True) if entry_id
            }
        if not entry_ids:
            return []
        rows = (
            JournalEntry.objects.filter(pk__in=entry_ids)
            .order_by("entry_date", "id")
            .values("id", "number", "entry_date", "source_type", "status")
        )
        return [
            {
                "id": row["id"],
                "number": row["number"],
                "entry_date": str(row["entry_date"]),
                "source_type": row["source_type"],
                "status": row["status"],
            }
            for row in rows
        ]

    def get_bounce_fees_total(self, obj):
        from .services import bounce_fees_total

        return str(bounce_fees_total(obj))

    def get_allocations(self, obj):
        rows = list(obj.allocations.all())
        if not rows:
            return []
        numbers = _invoice_numbers(obj.kind, obj.company_id, [row.invoice_id for row in rows])
        return [
            {
                "id": row.pk,
                "invoice_id": row.invoice_id,
                "invoice_number": numbers.get(row.invoice_id, ""),
                "amount": str(row.amount),
            }
            for row in rows
        ]

    def get_replaced_by(self, obj):
        return [
            {
                "id": row.pk,
                "cheque_number": row.cheque_number,
                "status": row.status,
                "amount": str(row.amount),
            }
            for row in obj.replaced_by.all().order_by("pk")
        ]

    # فرع الشيك هو أساس عزله (views.py)، لكنه لم يكن في الحقول فالواجهة
    # والتقارير لا تراه ولا تفلتر عليه. للقراءة فقط: الفرع يُملأ من الطلب.
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    # بند ٤٩: التحصيل الجزئي مدعوم — يُعلن في الـAPI فتظهر به الشاشة.
    partial_collection_supported = serializers.SerializerMethodField()
    # المتبقي على الورقة بعد تحصيلاتها الجزئية (قيمة الشيك − المحصَّل).
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    def get_partial_collection_supported(self, obj):
        return True

    class Meta:
        model = Cheque
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "kind",
            "kind_display",
            "cheque_number",
            "bank_name",
            "amount",
            "collected_amount",
            "remaining_amount",
            # بند ٤٩: إيقاف الصرف — تعليمة المصرف وتاريخها وتقديم الشيك بعدها.
            "stop_date",
            "stop_reason",
            "stop_presented_date",
            # بند ٣٣/٨: عملة الشيك وسعره وقيمته الأجنبية — بلا إظهارها في
            # القارئ لا تعرف الشاشة أن الشيك أجنبي فلا تطلب سعر التحصيل.
            "currency",
            "exchange_rate",
            "amount_fc",
            "clearance_rate",
            "issue_date",
            "due_date",
            "customer",
            "supplier",
            "partner_name",
            "related_invoice_id",
            "related_invoice_number",
            "related_shipment_id",
            "related_shipment_number",
            "allocations",
            "allocation_mode",
            "invoice_link_mismatch",
            "replaces",
            "replaces_number",
            "replaced_by",
            "status",
            "cleared_date",
            "bounced_date",
            "first_deposit_date",
            "status_display",
            "is_overdue",
            "treasury_account",
            "treasury_account_name",
            "journal_entry",
            "journal_entry_number",
            "reversal_entry",
            "reversal_entry_number",
            "clearance_receipt_id",
            "clearance_payment_id",
            "notes",
            "cleared_at",
            "deposit_date",
            "bounced_at",
            "bounce_reason",
            "cancel_reason",
            "action_date",
            "bounce_fees_total",
            "post_dated_posted",
            "partial_collection_supported",
            "collected_amount",
            "remaining_amount",
            "stop_date",
            "stop_reason",
            "stop_presented_date",
            "post_dated_posting_enabled",
            "accounting_warning_ar",
            # أرقام قيود الشيك وتواريخها — الشاشة تعرضها كلينكات مباشرة
            # لدفتر اليومية بدل البحث برقم الشيك (البحث يلمّ أرقامًا متشابهة).
            "journal_entries",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "partner_name",
            "status",
            "status_display",
            "kind_display",
            "treasury_account_name",
            "journal_entry",
            "journal_entry_number",
            "reversal_entry",
            "reversal_entry_number",
            "clearance_receipt_id",
            "clearance_payment_id",
            "invoice_link_mismatch",
            "allocation_mode",
            "allocations",
            "cleared_at",
            "deposit_date",
            "bounced_at",
            "bounce_reason",
            "cancel_reason",
            "action_date",
            "bounce_fees_total",
            "post_dated_posted",
            "post_dated_posting_enabled",
            "accounting_warning_ar",
            "journal_entries",
            "created_at",
            "is_overdue",
        ]


class ChequeActionSerializer(serializers.Serializer):
    """حمولة ارتداد/إلغاء شيك: سبب مكتوب إلزامي وتاريخ إجراء اختياري.

    السبب إلزامي عند حد الواجهة (الخدمة تسجّله كما يُمرَّر): ارتداد ورقة
    دفع أو إلغاؤها بلا تبرير كان يمرّ بزر واحد بلا أثر يشرحه.
    """

    reason = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    bounce_date = serializers.DateField(required=False, allow_null=True)
    cancel_date = serializers.DateField(required=False, allow_null=True)


class ChequeStopSerializer(serializers.Serializer):
    """إيقاف صرف شيك صادر: سبب مكتوب إلزامي وتاريخ تعليمة اختياري.

    الإيقاف يوقف ورقة دفع ويعكس قيد إصدارها المؤجل، فلا يمر بلا سبب
    ولا بتاريخ عمل يشرحه في سجل التدقيق.
    """

    reason = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    stop_date = serializers.DateField(required=False, allow_null=True)


class ChequeLiftStopSerializer(serializers.Serializer):
    """إلغاء إيقاف الصرف: سبب مكتوب وتاريخ إجراء اختياري."""

    reason = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    action_date = serializers.DateField(required=False, allow_null=True)


class ChequeStopPresentSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تقديم الشيك بعد الإيقاف: تاريخ التقديم، وهل صُرف رغم الإيقاف.

    paid=True يعني أن المصرف صرف الورقة رغم التعليمة — تُسجَّل صرفًا
    فعليًا، فلا بد من حساب بنك وتأكيد رصيد سالب إن لزم.
    """

    presented_date = serializers.DateField(required=False, allow_null=True)
    paid = serializers.BooleanField(required=False, default=False)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    confirm_negative_treasury = serializers.BooleanField(required=False, allow_null=True, default=None)
    note = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")

    def validate_treasury_account(self, value):
        if value is not None and value.kind != TreasuryAccount.Kind.BANK:
            raise serializers.ValidationError("حساب الصرف يجب أن يكون حساب بنك.")
        return value


class ChequeReverseClearanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس تحصيل شيك: سبب إلزامي، وحالة بعد العكس، وتاريخ إجراء اختياري.

    السبب إلزامي عند حد الواجهة: العكس يعيد خزينة وذممًا وأعمارًا لحالة
    سابقة، وبلا تبرير مكتوب يصبح تصحيح خطأ بلا أثر يشرحه.
    """

    reason = serializers.CharField(max_length=255, allow_blank=False, trim_whitespace=True)
    restore_status = serializers.ChoiceField(
        choices=("PENDING", "DUE", "CANCELLED"), required=False, allow_blank=True, default=""
    )
    action_date = serializers.DateField(required=False, allow_null=True)
    # التحصيل المطلوب عكسه بعينه (معرّف صف تحصيل). فارغ = آخر تحصيل سارٍ
    # (سلسلة العكس من الآخر إلى الأول). يُمرَّر ليعكس المستخدم أي جزء من
    # تحصيلات الشيك في أي ترتيب، فيُعاد حساب المحصَّل والحالة من الباقي.
    clearance = serializers.IntegerField(required=False, allow_null=True)


class ChequeCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    # بند ٢٢٧: إعلان رصيد العميل بدل الفواتير. الافتراضي `None` حتى
    # يُحسم من الحمولة نفسها: بلا `allocations` الشيك يُخصَّص على رصيد
    # العميل تلقائيًا (توافق مع الواجهة القائمة التي لا ترسل الحقل)، ومع
    # خطة فواتير يبقى False فلا خصم مزدوج.
    allocate_to_balance = serializers.BooleanField(required=False, allow_null=True, default=None)

    """تسجيل شيك: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو سالب يصل إلى الخدمة،
    ونوع الشيك نص حر، والعميل والمورّد وحساب البنك بلا تضييق على شركة الطلب،
    والحقول المجهولة تُسقَط بصمت. قواعد العمل (تكرار رقم الشيك، ربط الفاتورة،
    ازدواج الشريك مع النوع) تبقى في الخدمة.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    kind = serializers.ChoiceField(choices=Cheque.Kind.choices)
    cheque_number = serializers.CharField(max_length=CHEQUE_NUMBER_MAX)
    bank_name = serializers.CharField(max_length=BANK_NAME_MAX)
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))
    issue_date = serializers.DateField()
    due_date = serializers.DateField()
    # الشاشة ترسل الطرف غير المستخدم `null` صراحةً.
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False, allow_null=True)
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(), required=False, allow_null=True)
    related_invoice_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    related_invoice_number = serializers.CharField(
        max_length=INVOICE_NUMBER_MAX, required=False, allow_blank=True, allow_null=True, default=""
    )
    related_shipment_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    related_shipment_number = serializers.CharField(max_length=64, required=False, allow_blank=True, allow_null=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True, allow_null=True, default="")
    # خطة التوزيع: [{invoice, amount}] — لا ترحّل شيئًا، تُنفَّذ عند التحصيل.
    allocations = serializers.ListField(child=serializers.DictField(), required=False, allow_null=True)
    # M-013: الشيك المرتد/الملغى الذي يحل هذا الشيك محله.
    replaces = serializers.PrimaryKeyRelatedField(queryset=Cheque.objects.all(), required=False, allow_null=True)
    # بند ٢ و٣: طرف الشيك الطبي وفاتورة الزيارة المرتبطة.
    party_type = serializers.ChoiceField(choices=Cheque.PartyType.choices, required=False)
    medical_invoice_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    # بند ٣٣: عملة الشيك وسعر صرفه وقيمته بعملته (المبلغ المحلي يبقى `amount`).
    currency = serializers.PrimaryKeyRelatedField(queryset=Currency.objects.all(), required=False, allow_null=True)
    exchange_rate = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True, min_value=Decimal("0.000001")
    )
    amount_fc = serializers.DecimalField(
        max_digits=15, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )

    def validate(self, attrs):
        if attrs["due_date"] < attrs["issue_date"]:
            raise serializers.ValidationError({"due_date": "تاريخ الاستحقاق لا يمكن أن يكون قبل تاريخ الإصدار."})
        customer = attrs.get("customer")
        supplier = attrs.get("supplier")
        if attrs["kind"] == Cheque.Kind.RECEIVED:
            if customer is None:
                raise serializers.ValidationError({"customer": "الشيك الوارد يحتاج عميلًا."})
            if supplier is not None:
                raise serializers.ValidationError({"supplier": "الشيك الوارد لا يرتبط بمورّد."})
        else:
            if supplier is None:
                raise serializers.ValidationError({"supplier": "الشيك الصادر يحتاج مورّدًا."})
            if customer is not None:
                raise serializers.ValidationError({"customer": "الشيك الصادر لا يرتبط بعميل."})
        account = attrs.get("treasury_account")
        if account is not None and account.kind != TreasuryAccount.Kind.BANK:
            raise serializers.ValidationError({"treasury_account": "حساب البنك يجب أن يكون من نوع بنك."})
        # بند ٢٢٧: التصنيف الافتراضي من الحمولة نفسها — بلا خطة فواتير
        # يُخصَّص الشيك على رصيد العميل (توافق مع واجهة لا ترسل الحقل)،
        # ومع خطة فواتير يبقى False فلا خصم مزدوج.
        if attrs.get("allocate_to_balance") is None:
            attrs["allocate_to_balance"] = not attrs.get("allocations")
        return attrs


class ChequeUpdateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تعديل شيك قبل تحصيله: نفس تحقق الإنشاء على الحقول القابلة للتعديل.

    كان الـView يفلتر مفاتيح `request.data` المسموحة ويسقط الباقي بصمت.
    """

    bank_name = serializers.CharField(max_length=BANK_NAME_MAX, required=False)
    # شيكات 11: رقم الشيك نفسه كان غير قابل للتصحيح قبل التحصيل.
    cheque_number = serializers.CharField(max_length=CHEQUE_NUMBER_MAX, required=False)
    related_invoice_number = serializers.CharField(
        max_length=INVOICE_NUMBER_MAX, required=False, allow_blank=True, allow_null=True
    )
    # استبدال خطة التوزيع بالكامل (تُطبَّع وتُفحص في الخدمة).
    allocations = serializers.ListField(child=serializers.DictField(), required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    # TRE-11: المبلغ والاستحقاق والطرف كانوا غير قابلين للتعديل قبل
    # التحصيل — شيك كُتب بمبلغ خطأ يُلغى ويُعاد إنشاؤه (وقد يكون أُودع).
    # تُعدَّل الآن بصلاحية تعديل الشيك مع سطر تدقيق بالقديم والجديد.
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, required=False, min_value=Decimal("0.01"))
    due_date = serializers.DateField(required=False)
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False, allow_null=True)
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(), required=False, allow_null=True)

    def validate_bank_name(self, value):
        if not value.strip():
            raise serializers.ValidationError("اسم البنك مطلوب.")
        return value

    def validate_cheque_number(self, value):
        if not value.strip():
            raise serializers.ValidationError("رقم الشيك مطلوب.")
        return value.strip()

    def validate_treasury_account(self, value):
        if value is not None and value.kind != TreasuryAccount.Kind.BANK:
            raise serializers.ValidationError("حساب البنك يجب أن يكون من نوع بنك.")
        return value


class ChequeDepositSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إيداع الشيك للتحصيل: تاريخ إيداع اختياري."""

    deposit_date = serializers.DateField(required=False, allow_null=True)


class ChequeAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تخصيص جزء من الشيك على فاتورة مفتوحة أو استحقاق مصروف."""

    invoice = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    accrual = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"))

    def validate(self, attrs):
        # سطر واحد لمستند واحد: فاتورة أو استحقاق، لا الاثنان ولا لا شيء.
        if bool(attrs.get("invoice")) == bool(attrs.get("accrual")):
            raise serializers.ValidationError("كل سطر توزيع يحتاج فاتورة أو استحقاق مصروف — واحد فقط.")
        return attrs


class ChequeClearSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تحصيل/صرف الشيك: الحمولة تُفحص قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: التخصيصات تُمرَّر كما وصلت
    (نص أو قائمة مشوّهة تصل إلى الخدمة)، وحساب البنك بلا تضييق على شركة
    الطلب. تأكيد الرصيد السالب يبقى Boolean صريحًا لا نصًا.
    """

    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    clear_date = serializers.DateField(required=False, allow_null=True)
    allocations = ChequeAllocationSerializer(many=True, required=False, allow_null=True, default=list)
    confirm_negative_treasury = serializers.BooleanField(required=False, allow_null=True, default=None)
    # تحصيل شيك وارد قبل استحقاقه: تأكيد صريح وسبب اختياري يُسجَّل.
    # القيمة الخام تُقبل وتُحكَّم بـcoerce_confirm_flag في الـview: BooleanField
    # كان يرمي 400 على « FALSE » قبل أن يصل العلم إلى الخدمة، فتصير الحماية
    # 400 بدل 409 وتُقرأ كخطأ إدخال لا كطلب تأكيد.
    confirm_early_collection = serializers.JSONField(required=False, default=False)
    early_collection_reason = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")
    # بند ٤٩: الجزء المحصَّل الآن (فارغ = كل المتبقي على الشيك).
    amount = serializers.DecimalField(
        max_digits=15, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )
    # الشيك الأجنبي: سعر صرف يوم التحصيل (فارغ = سعر التسجيل، بلا فرق).
    clearance_rate = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True, min_value=Decimal("0.000001")
    )

    def validate_treasury_account(self, value):
        if value is not None and value.kind != TreasuryAccount.Kind.BANK:
            raise serializers.ValidationError("حساب التحصيل/الصرف يجب أن يكون حساب بنك.")
        return value
