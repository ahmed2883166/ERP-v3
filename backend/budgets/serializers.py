from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import MAX_BUDGET_AMOUNT, BudgetLine, negative_budget_allowed
from .services import assert_budget_editable, budget_revision_reason_required, is_contra_budget_account


class BudgetLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    fiscal_year_name = serializers.CharField(source="fiscal_year.name", read_only=True)
    # رسائل عربية بدل رسائل DRF الافتراضية: الخطأ هنا يصل للمستخدم في
    # واجهة الموازنة، ورسالة إنجليزية عامة لا تقول أي رقم خطأ ولماذا.
    # بعملة أجنبية يُشتق من amount_fc × planned_rate إن لم يُرسل (م-15).
    amount = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        required=False,
        error_messages={
            "invalid": "المبلغ غير صحيح: أدخل رقمًا بخانتين عشريتين على الأكثر.",
            "max_digits": "المبلغ أكبر من المسموح (13 خانة صحيحة وخانتان عشريتان).",
            "max_decimal_places": "المبلغ غير صحيح: خانتان عشريتان على الأكثر.",
            "max_whole_digits": "المبلغ أكبر من المسموح (13 خانة صحيحة وخانتان عشريتان).",
        },
    )
    # سبب التعديل: ليس حقل موديل — يُحفظ في نسخة التعديل (بند ١٥٩).
    # إلزامي فقط حين يكون الشهر عليه تجاوز قائم (انظر validate).
    reason = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        max_length=255,
        error_messages={"max_length": "سبب التعديل أطول من المسموح (255 حرفًا)."},
    )
    month = serializers.IntegerField(
        error_messages={
            "invalid": "الشهر يجب أن يكون رقمًا صحيحًا من 1 إلى 12.",
            "required": "الشهر مطلوب.",
        },
    )

    class Meta:
        model = BudgetLine
        fields = [
            "id",
            "company",
            "fiscal_year",
            "fiscal_year_name",
            "account",
            "account_code",
            "account_name",
            "month",
            "amount",
            "reason",
            "branch",
            "cost_center",
            "control_basis",
            "guard_mode",
            "allow_negative",
            "currency",
            "amount_fc",
            "planned_rate",
        ]
        read_only_fields = ["company"]

    def validate_branch(self, value):
        """الفرع من شركة المستخدم وحدها (نطاق السطر، بند ١٥٣)."""
        company = self._company()
        if value is not None and company is not None and value.company_id != company.pk:
            raise serializers.ValidationError("الفرع لا يتبع هذه الشركة.")
        return value

    def validate_cost_center(self, value):
        company = self._company()
        if value is not None and company is not None and value.company_id != company.pk:
            raise serializers.ValidationError("مركز التكلفة لا يتبع هذه الشركة.")
        return value

    def validate_month(self, value):
        if value < 1 or value > 12:
            raise serializers.ValidationError("الشهر يجب أن يكون من 1 إلى 12.")
        return value

    def validate_amount(self, value):
        # نفس قاعدة حفظ الشبكة (save_grid): السالب للحساب العكسي فقط
        # (م-13، يُفحص في validate حيث الحساب معروف)، ولا تجاوز للحد.
        amount = Decimal(value)
        if not amount.is_finite():
            raise serializers.ValidationError("المبلغ يجب أن يكون رقمًا صحيحًا.")
        # الحد الأقصى قبل quantize (نفس ترتيب save_grid): مبلغ بأس كبير
        # («1e50») يُخرج quantize عن دقة السياق فيرمي InvalidOperation.
        if abs(amount) > MAX_BUDGET_AMOUNT:
            raise serializers.ValidationError("المبلغ أكبر من المسموح (13 خانة صحيحة وخانتان عشريتان).")
        if amount != amount.quantize(Decimal("0.01")):
            raise serializers.ValidationError("المبلغ غير صحيح: خانتان عشريتان على الأكثر.")
        return amount

    def validate(self, attrs):
        """منع سطر مكرر (شركة، سنة مالية، حساب، شهر) برسالة عربية.

        بدون هذا الفحص يصل التكرار إلى قيد unique_together في القاعدة
        فيخرج IntegrityError = خطأ 500 بدل رسالة يفهمها المستخدم.
        """
        instance = getattr(self, "instance", None)

        def pick(name):
            if name in attrs:
                return attrs[name]
            return getattr(instance, name, None)

        company = self._company() or getattr(instance, "company", None)
        fiscal_year = pick("fiscal_year")
        account = pick("account")
        month = pick("month")
        # سنة مقفلة: أرقامها اعتُمدت، فلا سطر موازنة يُضاف أو يُعدّل فيها.
        # الفحص هنا يغطي الإنشاء والتعديل (ومنها PATCH) لا شبكة الحفظ وحدها.
        if fiscal_year is not None and fiscal_year.is_closed:
            raise serializers.ValidationError("السنة المالية مقفلة — أعد فتحها أولًا لتعديل موازنتها.")
        # موازنة معتمدة مقفلة (م-1): لا إنشاء ولا تعديل سطر حتى تُفتح مراجعة.
        if company is not None and fiscal_year is not None:
            try:
                assert_budget_editable(company, fiscal_year)
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
        amount = pick("amount")
        if (
            amount is not None
            and Decimal(amount) < 0
            and not pick("allow_negative")
            and not is_contra_budget_account(account)
        ):
            raise serializers.ValidationError(
                {"amount": "المبلغ السالب لحساب عكسي فقط (خصومات/مخصصات/مجمعات) — غيره صفرًا أو أكبر."}
            )
        if company is None or fiscal_year is None or account is None or month is None:
            return attrs
        # عملة الموازنة (م-15): أجنبية = مبلغ أصلي + سعر مخطط، والمقابل
        # الأساسي مشتق منهما دائمًا حتى لا يختلف رقمان لموازنة واحدة.
        currency = pick("currency")
        amount_fc = pick("amount_fc")
        planned_rate = pick("planned_rate")
        if currency is not None and currency.pk != company.currency_id:
            if amount_fc is None:
                raise serializers.ValidationError({"amount_fc": "موازنة بعملة أجنبية تحتاج مبلغًا بتلك العملة."})
            if not planned_rate or Decimal(planned_rate) <= 0:
                raise serializers.ValidationError({"planned_rate": "سعر الصرف المخطط يجب أن يكون أكبر من صفر."})
            attrs["amount"] = (Decimal(amount_fc) * Decimal(planned_rate)).quantize(Decimal("0.01"))
        elif "amount" not in attrs and instance is None:
            raise serializers.ValidationError({"amount": "المبلغ مطلوب."})
        # موازنة سالبة لحساب عكسي فقط (م-13).
        amount = attrs.get("amount", getattr(instance, "amount", None))
        if amount is not None and Decimal(amount) < 0:
            allow_negative = pick("allow_negative") or False
            if not negative_budget_allowed(account, allow_negative):
                raise serializers.ValidationError(
                    {"amount": "موازنة سالبة لحساب عكسي فقط — فعّل «موازنة سالبة» أو اختر حسابًا عكسيًا."}
                )
        # التفرّد بنطاق السطر: نفس الحساب والشهر يمكن أن يكون له سطر شركة
        # وسطر فرع (وسطر مركز) — كل نطاق سقفه.
        duplicates = BudgetLine.objects.filter(
            company=company,
            fiscal_year=fiscal_year,
            account=account,
            month=month,
            branch=pick("branch"),
            cost_center=pick("cost_center"),
        )
        if instance is not None:
            duplicates = duplicates.exclude(pk=instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError("يوجد سطر موازنة لنفس الحساب والشهر في هذه السنة المالية.")
        # تعديل سطر شهر عليه تجاوز قائم يحتاج سببًا مكتوبًا: بلا السبب
        # يُرفع السقف بعد الصرف فيختفي التجاوز بلا تفسير (بند ١٥٩).
        new_amount = attrs.get("amount")
        if instance is not None and new_amount is not None and new_amount != instance.amount:
            if (
                budget_revision_reason_required(instance.company, fiscal_year, month, account, instance.amount)
                and not (attrs.get("reason") or "").strip()
            ):
                raise serializers.ValidationError(
                    {"reason": "الشهر عليه تجاوز قائم — تعديل موازنته يحتاج سببًا مكتوبًا."}
                )
        return attrs
