"""مسلسلات الموارد البشرية — مع تحقق نموذج كامل (full_clean) لكل كتابة،
فتتحول أخطاء النماذج إلى 400 واضحة بدل 500."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db.models import Q
from core.clock import today as clock_today
from core.country_features import CountryFeatureError, assert_item_country, is_feature_available
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from core.serializers import CompanyScopedRelatedFieldsMixin
from permissions.services import user_has_permission_in_request

from .models import (
    AttendanceRecord,
    BonusLine,
    BonusRun,
    BusinessTrip,
    ComponentApplication,
    DeductionRule,
    Department,
    Employee,
    EmployeeBenefit,
    EmployeeBonus,
    EmployeeComponent,
    EmployeeContract,
    EmployeeDisciplinary,
    EmployeeFamilyMember,
    EmployeeInsuranceEvent,
    EmployeeLoan,
    EmployeeSalaryHistory,
    EndOfServiceSettlement,
    HolidayAllowanceLine,
    HolidayAllowanceRun,
    InsuranceAuthority,
    InsuranceSettlement,
    InsuranceSettlementPayment,
    JobGrade,
    JobPosition,
    LeavePolicy,
    LeaveRequest,
    LoanInstallment,
    LoanRepayment,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollPosting,
    PayrollResult,
    PayrollResultLine,
    PayrollRuleSet,
    PublicHoliday,
    RecruitmentCandidate,
    RecruitmentInterview,
    RecruitmentOffer,
    RecruitmentRequest,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
    SalaryIncreaseSkip,
    TaxTable,
    TaxTableVersion,
)
from .services import contract_type_matches, resolve_contract_type_filter

# حساب مستحقات المرتبات — بند استقطاع مربوط به لا يُخصم من الموظف.
PAYROLL_PAYABLE_CODE = "2200"


def _frozen_value(value):
    """قيمة حقل للمقارنة: معرّف الكائن المرتبط بدل الكائن نفسه."""
    return getattr(value, "pk", value)


def _reject_frozen_changes(attrs, instance, frozen, message):
    """يرفض تعديل حقول مجمّدة بعد الإنشاء — رسالة عربية لكل حقل تغيّر."""
    if instance is None:
        return
    changed = [
        field
        for field in frozen
        if field in attrs and _frozen_value(attrs[field]) != _frozen_value(getattr(instance, field))
    ]
    if changed:
        raise serializers.ValidationError({field: message for field in changed})


class ValidatedModelSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """ModelSerializer يستدعي full_clean() قبل الحفظ — تحقق النموذج
    (بما فيه القيود الفريدة) يصل للعميل كـ 400."""

    def create(self, validated_data):
        m2m_names = {field.name for field in self.Meta.model._meta.many_to_many}
        instance = self.Meta.model(**{k: v for k, v in validated_data.items() if k not in m2m_names})
        instance.full_clean()
        return super().create(validated_data)

    def update(self, instance, validated_data):
        m2m_names = {field.name for field in self.Meta.model._meta.many_to_many}
        for attr, value in validated_data.items():
            if attr not in m2m_names:
                setattr(instance, attr, value)
        instance.full_clean()
        return super().update(instance, validated_data)


class DepartmentSerializer(ValidatedModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "company", "code", "name_ar", "branch", "parent", "is_active"]
        read_only_fields = ["company"]


class JobGradeSerializer(ValidatedModelSerializer):
    class Meta:
        model = JobGrade
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "min_salary",
            "max_salary",
            "description",
            "is_active",
        ]
        read_only_fields = ["company"]


class JobPositionSerializer(ValidatedModelSerializer):
    class Meta:
        model = JobPosition
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "department",
            "grade",
            "job_level",
            "description",
            "approved_headcount",
            "is_active",
        ]
        read_only_fields = ["company"]


class PayrollFieldsHiddenMixin:
    """يحذف حقول أجر الموظف من الرد لمن لا يملك مشاهدة المرتبات.

    شاشة المرتبات صلاحية مستقلة (hr:view_payroll، قرار 16/12). صلاحية عرض
    الموظفين تفتح الملف — الإدارة والمسمى والفرع والحضور — لا الراتب ولا
    الرقم القومي ولا الحساب البنكي (بند 18/12 LM-003). الحقول تُحذف من الرد
    نفسه، لا تُخفى في الواجهة فقط، فلا تُسرب ولو قرأ المستخدم الاستجابة.
    """

    PAYROLL_ONLY_FIELDS: tuple = ()
    # حقول أجر/حساب لا تُكتب بلا مشاهدة المرتبات: من لا يرى المرتب لا يوجّه
    # راتب موظف لحساب بنكي آخر ولا يغيّر أجر تأمينه (بند 18/12 LM-003).
    PAYROLL_WRITE_FIELDS: tuple = ()

    def _company_for(self, obj):
        company = getattr(obj, "company", None)
        if company is not None:
            return company
        # مسلسلات بلا حقل شركة مباشر: الشركة من الموظف أو المرشح.
        for attr in ("employee", "candidate"):
            related = getattr(obj, attr, None)
            company = getattr(related, "company", None) if related is not None else None
            if company is not None:
                return company
        return None

    def _can_view_payroll(self, obj=None):
        request = self.context.get("request")
        if request is None:
            return False
        company = self._company_for(obj) if obj is not None else None
        if company is None:
            company = getattr(getattr(request, "user", None), "company", None)
        if company is None:
            return False
        return user_has_permission_in_request(request, company, "hr", "view_payroll")

    def assert_payroll_writable(self, attrs, instance=None):
        """يمنع كتابة حقول الأجر/الحساب بلا صلاحية مشاهدة المرتبات."""
        if not self.PAYROLL_WRITE_FIELDS or self._can_view_payroll(instance):
            return
        blocked = [field for field in self.PAYROLL_WRITE_FIELDS if field in attrs]
        if blocked:
            raise PermissionDenied(
                "تعديل "
                + "، ".join(blocked)
                + " يحتاج صلاحية مشاهدة المرتبات (hr:view_payroll) — بيانات الأجر والحساب البنكي لا تُكتب بلا رؤيتها."
            )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self._can_view_payroll(instance):
            for field in self.PAYROLL_ONLY_FIELDS:
                data.pop(field, None)
        return data


class EmployeeSerializer(PayrollFieldsHiddenMixin, ValidatedModelSerializer):
    PAYROLL_ONLY_FIELDS = (
        "national_id",
        "basic_salary",
        "insurance_wage",
        "insurance_wage_warning",
        "bank_name",
        "bank_account",
    )
    # الراتب الأساسي خارج قائمة الكتابة المحظورة عمدًا: إنشاء موظف يحتاجه،
    # وتعديله محظور أصلًا (يتم بإجراء تغيير الراتب). فصاحب hr:create بلا
    # hr:view_payroll ينشئ موظفًا براتب يكتبه مرة واحدة، ثم لا يراه ولا
    # يغيّره — متسق مع قرار فصل مشاهدة المرتبات عن إدارة ملف الموظف.
    PAYROLL_WRITE_FIELDS = ("national_id", "insurance_wage", "bank_name", "bank_account")

    # كود جهاز البصمة اختياري في النموذج (blank=True)، والشاشة ترسله فارغًا
    # عندما يتركه المستخدم خاليًا. DRF يجعل أي حقل داخل UniqueConstraint
    # مطلوبًا، فيرفض طلبًا لا يحمل الحقل أصلًا بـ«هذا الحقل مطلوب» — نعلنه
    # هنا اختياريًا صراحةً؛ القيد الفريد الشرطي يبقى يعمل عبر full_clean.
    device_code = serializers.CharField(required=False, allow_blank=True, max_length=64)
    department_name = serializers.CharField(source="department.name_ar", read_only=True)
    position_name = serializers.CharField(source="position.name_ar", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    # تحذير أجر التأمين: يظهر في شاشة الموظف حين يقل أجر التأمين عن
    # الأساسي (سياسة «تحذير فقط») مع أثر التأمينات الشهري بالأرقام.
    insurance_wage_warning = serializers.SerializerMethodField()
    # HR-17: مديونية صافي المرتب السالب على الموظف — تظهر في ملفه.
    payroll_debt = serializers.SerializerMethodField()

    def get_payroll_debt(self, obj):
        """بيانات مرتّبات: لا تُعرض لمن لا يملك مشاهدة المرتبات."""
        from .services import employee_payroll_debt

        if obj is None or obj.pk is None or not self._can_view_payroll(obj):
            return None
        return str(employee_payroll_debt(obj))

    def get_insurance_wage_warning(self, obj):
        """التحذير يظهر في شهر المراجعة فقط — لا تحذير متكرر طول السنة."""
        from .services import insurance_wage_gap

        if obj is None or obj.pk is None or not self._can_view_payroll(obj):
            return None
        gap = insurance_wage_gap(obj)
        if gap is None or not gap["is_review_month"]:
            return None
        return gap

    def _insurance_confirmed(self):
        """تأكيد المستخدم الصريح: ترويسة أو حقل في الحمولة."""
        request = self.context.get("request")
        if request is None:
            return False
        header = (request.headers.get("X-Confirm-Insurance-Below-Basic") or "").strip().lower()
        if header in ("1", "true", "yes"):
            return True
        flag = request.data.get("confirm_insurance_below_basic") if hasattr(request, "data") else None
        return str(flag).strip().lower() in ("1", "true", "yes")

    class Meta:
        model = Employee
        fields = [
            "id",
            "company",
            "user",
            "code",
            "device_code",
            "full_name_ar",
            "full_name_en",
            "birth_date",
            "national_id",
            "is_insured",
            "insurance_wage",
            "insurance_wage_warning",
            "payroll_debt",
            "is_saudi_national",
            "is_gosi_new_law",
            "employment_status",
            "pension_date",
            "email",
            "phone",
            "address",
            "branch",
            "branch_name",
            "department",
            "department_name",
            "cost_center",
            "position",
            "position_name",
            "is_doctor",
            "medical_specialty",
            "consultation_fee",
            "manager",
            "contract_type",
            "hire_date",
            "contract_end_date",
            "termination_date",
            "previous_employee",
            "status",
            "basic_salary",
            "currency",
            "payment_method",
            "bank_name",
            "bank_account",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        """أجر تأمين أقل من الأساسي لا يُحفظ بلا تأكيد صريح من المستخدم.

        وبنود الأجور السعودية (الجنسية ونظام GOSI الجديد) لا تُقبل لشركة
        غير سعودية — من جدول بنود البلد الواحد (core/country_features).
        """
        attrs = super().validate(attrs)
        instance = self.instance
        self.assert_payroll_writable(attrs, instance)
        company = attrs.get("company") or getattr(instance, "company", None)
        if company is None:
            request = self.context.get("request")
            company = getattr(getattr(request, "user", None), "company", None)
        saudi_only = {
            "is_saudi_national": attrs.get("is_saudi_national", getattr(instance, "is_saudi_national", False)),
            "is_gosi_new_law": attrs.get("is_gosi_new_law", getattr(instance, "is_gosi_new_law", False)),
        }
        if company is not None and not is_feature_available(company.country, "saudi_payroll"):
            for field, value in saudi_only.items():
                if value:
                    raise serializers.ValidationError(
                        {
                            field: "«سعودي الجنسية» ونظام GOSI الجديد يخصان الشركات السعودية فقط — "
                            "لمصر استخدم «خاضع للتأمينات» و«الأجر التأميني».",
                        }
                    )
        insured = attrs.get("is_insured", getattr(instance, "is_insured", False))
        wage = attrs.get("insurance_wage", getattr(instance, "insurance_wage", None))
        basic = attrs.get("basic_salary", getattr(instance, "basic_salary", None))
        if insured and wage is not None and basic is not None:
            from .services import insurance_wage_needs_confirmation

            # الشركة غير موجودة في attrs عند الإنشاء (حقل للقراءة فقط)،
            # فنأخذها من المستخدم حتى يعمل التأكيد في الإنشاء والتعديل.
            company = attrs.get("company") or getattr(instance, "company", None)
            if company is None:
                request = self.context.get("request")
                company = getattr(getattr(request, "user", None), "company", None)
            if (
                company is not None
                and insurance_wage_needs_confirmation(company, basic, wage)
                and not self._insurance_confirmed()
            ):
                wage, basic = Decimal(str(wage)), Decimal(str(basic))
                from .exceptions import InsuranceBelowBasicConfirmationRequired
                from .services import money

                gap = money(basic - wage)
                raise InsuranceBelowBasicConfirmationRequired(
                    f"أجر التأمين ({wage}) أقل من الراتب الأساسي ({basic}) بفرق {gap}. "
                    "لو هذا مقصود (التأمين على أجر أقل من الفعلي) أكّد المتابعة.",
                    warnings=[
                        {"field": "insurance_wage", "basic_salary": basic, "insurance_wage": wage, "wage_gap": gap}
                    ],
                )
        return attrs

    def update(self, instance, validated_data):
        # الراتب الأساسي لا يُعدَّل مباشرة أبدًا — عبر إجراء تغيير الراتب.
        if "basic_salary" in validated_data:
            new_value = validated_data["basic_salary"]
            if new_value is not None and Decimal(str(new_value)) != instance.basic_salary:
                raise serializers.ValidationError(
                    {
                        "basic_salary": "لا تعدّل الراتب الأساسي مباشرة؛ استخدم "
                        "إجراء تغيير الراتب ليُحفظ الأثر التاريخي.",
                    }
                )
            validated_data.pop("basic_salary", None)
        return super().update(instance, validated_data)


class EmployeeContractSerializer(PayrollFieldsHiddenMixin, ValidatedModelSerializer):
    # راتب العقد رقم أجر: يُعرض لمشاهدي المرتبات وحدهم.
    PAYROLL_ONLY_FIELDS = ("salary",)

    class Meta:
        model = EmployeeContract
        fields = [
            "id",
            "employee",
            "contract_type",
            "start_date",
            "end_date",
            "salary",
            "notes",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class EmployeeSalaryHistorySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = EmployeeSalaryHistory
        fields = [
            "id",
            "employee",
            "effective_date",
            "previous_salary",
            "new_salary",
            "change_type",
            "reason",
            "changed_by",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class PayrollComponentSerializer(ValidatedModelSerializer):
    # الطرق التي يحسبها النظام من قواعد التأمينات والضرائب: كود البند
    # ونوعه وطريقة حسابه تُقفل بعد الإنشاء، لأن تغييرها من الشاشة يغيّر
    # حساب المرتب بصمت. الاسم والقيمة الافتراضية والحسابات والحالة تبقى
    # قابلة للتعديل.
    SYSTEM_METHODS = (
        PayrollComponent.Method.EMPLOYEE_INSURANCE,
        PayrollComponent.Method.EMPLOYER_INSURANCE,
        PayrollComponent.Method.PROGRESSIVE_TAX,
    )

    used_in_bonus_runs = serializers.SerializerMethodField()

    class Meta:
        model = PayrollComponent
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "kind",
            "method",
            "base",
            "formula",
            "default_value",
            "affects_taxable_base",
            "tax_exemption_reference",
            "affects_insurance_base",
            "pay_during_unpaid_leave",
            "is_recurring",
            "account_type",
            "is_variable",
            "excludes_from_eos_base",
            "payout_mode",
            "is_active",
            "expense_account",
            "payable_account",
            "used_in_bonus_runs",
        ]
        read_only_fields = ["company", "used_in_bonus_runs"]

    def get_used_in_bonus_runs(self, obj):
        """هل البند مستخدم في دورات مكافآت؟ الشاشة تقفل حقل التأمين عليه."""
        return obj.bonus_runs.exists() if obj.pk else False

    # أكواد يحجزها محرك الاحتساب: بند مستخدم بنفس الكود يُخلط بسطر النظام
    # في القسيمة والترحيل (سطرا BASIC أو INS-EMP مكرران بنفس الاسم).
    RESERVED_CODES = {
        "BASIC",
        "INS-EMP",
        "INS-EMPR",
        "INS-RECV",
        "TAX",
        "EMPLOYER_SHARE_DISPLAY",
        "EMPLOYER_SHARE_OFFSET",
    }
    # طريقة الاحتساب تفرض نوع البند: تأمينات الموظف استقطاع، وحصة صاحب
    # العمل حصة صاحب عمل، وضريبة الشرائح استقطاع — غير ذلك سطر في الاتجاه
    # الخطأ (استقطاع يُضاف للصافي أو مصروف على الموظف).
    METHOD_KINDS = {
        PayrollComponent.Method.EMPLOYEE_INSURANCE: PayrollComponent.Kind.DEDUCTION,
        PayrollComponent.Method.EMPLOYER_INSURANCE: PayrollComponent.Kind.EMPLOYER_SHARE,
        PayrollComponent.Method.PROGRESSIVE_TAX: PayrollComponent.Kind.DEDUCTION,
    }

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = self.instance
        kind_value = attrs.get("kind", getattr(instance, "kind", None))
        method_value = attrs.get("method", getattr(instance, "method", None))
        code_value = str(attrs.get("code", getattr(instance, "code", "")) or "").strip().upper()
        # الوعاء الضريبي (بند 18/12 M-047): استحقاق يُضاف بلا تحديد للعلم كان
        # يأخذ «لا» فيخرج من وعاء ضريبة كسب العمل بصمت، فتقل ضريبة الموظف
        # شهريًا وتظهر فروق عند التسوية السنوية. الافتراضي الآن «نعم» لكل
        # استحقاق جديد، والإعفاء قرار صريح يُلغى به العلم؛ والاستقطاع وحصة
        # صاحب العمل لا يدخلان وعاء الموظف فيُصفَّر العلم عليهما.
        if kind_value == PayrollComponent.Kind.EARNING:
            if instance is None and "affects_taxable_base" not in attrs:
                attrs["affects_taxable_base"] = True
        else:
            # استقطاع أو حصة صاحب عمل — على الإنشاء والتعديل معًا: افتراضي
            # العمود صار «خاضع» (للإعفاء بلا سند)، وإنشاء استقطاع بلا إرسال
            # العلم كان يورّث «خاضع» فيدخل الوعاء الضريبي. الشرط القديم
            # («المفتاح موجود أو القيمة الحالية True») لا يتحقق عند الإنشاء
            # لأن attrs خالٍ وinstance = None.
            attrs["affects_taxable_base"] = False
        # قفل بنود النظام أولًا: تعديل النوع أو الكود أو الطريقة على بند نظامي
        # يُرفض بحقل الحقل نفسه، قبل أي فحص آخر — وإلا سبقه خطأ حقل تاني
        # (سند الإعفاء) فيضيع السبب الحقيقي على المستخدم.
        if instance is not None and instance.method in self.SYSTEM_METHODS:
            for field in ("code", "kind", "method"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {
                            field: "بند مرتبط بالنظام: لا يمكن تغيير الكود أو النوع أو "
                            "طريقة الحساب — عدّل الاسم أو القيمة أو الحسابات أو الحالة."
                        }
                    )
        # إعفاء بلا سند مرفوض (قرار أحمد ٢٤/١٢/٢٠٢٦): المادة (٩) من قانون
        # ٩١/٢٠٠٥ تخضع كل المستحقات أيًا كانت مسمياتها، والمادة (١٣) هي
        # الاستثناء — فتعطيل العلم بلا مادة أو بند أو سبب مكتوب لا يُحفظ.
        taxable_value = attrs.get("affects_taxable_base", getattr(instance, "affects_taxable_base", True))
        reference_value = str(
            attrs.get("tax_exemption_reference", getattr(instance, "tax_exemption_reference", "")) or ""
        ).strip()
        if kind_value == PayrollComponent.Kind.EARNING and not taxable_value and not reference_value:
            raise serializers.ValidationError(
                {
                    "tax_exemption_reference": (
                        "الإعفاء من ضريبة المرتبات يحتاج سندًا مكتوبًا (مادة/بند/سبب). "
                        "اترك البند خاضعًا للضريبة، أو اكتب السند الذي يعفيه."
                    )
                }
            )
        if taxable_value:
            attrs["tax_exemption_reference"] = ""
        required_kind = self.METHOD_KINDS.get(method_value)
        if required_kind is not None and kind_value != required_kind:
            raise serializers.ValidationError(
                {
                    "kind": "طريقة الاحتساب المختارة تفرض نوع البند "
                    f"«{PayrollComponent.Kind(required_kind).label}»؛ راجع النوع أو الطريقة."
                }
            )
        if instance is None or code_value != str(instance.code or "").strip().upper():
            if code_value in self.RESERVED_CODES or code_value.startswith("LOAN-"):
                raise serializers.ValidationError(
                    {"code": f"الكود «{code_value}» محجوز لمحرك احتساب المرتبات؛ اختر كودًا آخر."}
                )
        # كل بند مرتبط بحساب من دليل الحسابات: الاستحقاق على حساب مصروف،
        # والاستقطاع على حساب التزام، وحصة صاحب العمل تحتاج الاثنين.
        kind = attrs.get("kind", getattr(instance, "kind", None))
        expense = attrs.get("expense_account", getattr(instance, "expense_account", None))
        payable = attrs.get("payable_account", getattr(instance, "payable_account", None))
        errors = {}
        if kind in (PayrollComponent.Kind.EARNING, PayrollComponent.Kind.EMPLOYER_SHARE) and expense is None:
            errors["expense_account"] = "اربط البند بحساب محاسبي (حساب مصروف) من دليل الحسابات."
        if kind in (PayrollComponent.Kind.DEDUCTION, PayrollComponent.Kind.EMPLOYER_SHARE) and payable is None:
            errors["payable_account"] = "اربط البند بحساب محاسبي (حساب التزام) من دليل الحسابات."
        if errors:
            raise serializers.ValidationError(errors)
        # بند استقطاع مربوط بحساب مستحقات المرتبات: القسط يُضاف للصافي
        # ويُصرف مع المرتب، فلا يُخصم من الموظف شيئًا (السلفة تُصرف مرتين).
        if (
            kind == PayrollComponent.Kind.DEDUCTION
            and payable is not None
            and getattr(payable, "code", "") == PAYROLL_PAYABLE_CODE
            and not self._deduction_confirmed()
        ):
            from .exceptions import DeductionOnPayrollPayableConfirmationRequired

            raise DeductionOnPayrollPayableConfirmationRequired(
                f"بند الاستقطاع «{attrs.get('name_ar', getattr(instance, 'name_ar', ''))}» مربوط بحساب "
                f"مستحقات المرتبات ({PAYROLL_PAYABLE_CODE}). بهذا الربط لا يُخصم القسط من الموظف: "
                "يُضاف إلى الصافي ويُصرف مع المرتب. اربطه بحساب السلفة/المستحق الصحيح، "
                "أو أكّد إن كان هذا مقصودًا.",
                warnings=[{"field": "payable_account", "code": PAYROLL_PAYABLE_CODE, "kind": "deduction"}],
            )
        return attrs

    def validate_default_value(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("القيمة الافتراضية للعنصر لا يمكن أن تكون سالبة.")
        return value

    def _deduction_confirmed(self):
        request = self.context.get("request")
        if request is None:
            return False
        header = (request.headers.get("X-Confirm-Deduction-On-Payroll-Payable") or "").strip().lower()
        if header in ("1", "true", "yes"):
            return True
        flag = request.data.get("confirm_deduction_on_payroll_payable") if hasattr(request, "data") else None
        return str(flag).strip().lower() in ("1", "true", "yes")


class EmployeeComponentSerializer(ValidatedModelSerializer):
    component_name = serializers.CharField(source="component.name_ar", read_only=True)
    # تاب «بنود المرتبات» يفصل الاستحقاق عن الاستقطاع ويعرف البند المحسوب
    # بالقواعد من غيره — كلها قراءة من تعريف البند.
    component_code = serializers.CharField(source="component.code", read_only=True)
    component_kind = serializers.CharField(source="component.kind", read_only=True)
    component_method = serializers.CharField(source="component.method", read_only=True)
    is_statutory = serializers.SerializerMethodField()
    deactivated_at = serializers.DateTimeField(read_only=True)

    def get_is_statutory(self, obj):
        from .services import component_is_statutory

        return component_is_statutory(obj.component) if obj.component_id else False

    class Meta:
        model = EmployeeComponent
        fields = [
            "id",
            "employee",
            "component",
            "component_name",
            "component_code",
            "component_kind",
            "component_method",
            "is_statutory",
            "value",
            "effective_from",
            "effective_to",
            "is_active",
            "deactivated_at",
            "created_at",
        ]
        read_only_fields = ["created_at", "deactivated_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = self.instance
        employee = attrs.get("employee", getattr(instance, "employee", None))
        component = attrs.get("component", getattr(instance, "component", None))
        if employee is not None and component is not None:
            if employee.company_id != component.company_id:
                raise serializers.ValidationError("عنصر المرتب والموظف يجب أن يتبعا نفس الشركة.")
        is_active = attrs.get("is_active", getattr(instance, "is_active", True))
        effective_from = attrs.get("effective_from", getattr(instance, "effective_from", None))
        effective_to = attrs.get("effective_to", getattr(instance, "effective_to", None))
        if is_active and employee is not None and component is not None and effective_from:
            # فترتان نشطتان متداخلتان لنفس الموظف والعنصر تُحتسبان
            # مرتين في المرتب. تغيير القيمة بسريان جديد مسموح إذا
            # أُغلقت الفترة السابقة في اليوم السابق لبدايته.
            overlap = EmployeeComponent.objects.filter(
                employee=employee,
                component=component,
                is_active=True,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from))
            if effective_to is not None:
                overlap = overlap.filter(effective_from__lte=effective_to)
            if instance is not None:
                overlap = overlap.exclude(pk=instance.pk)
            if overlap.exists():
                raise serializers.ValidationError(
                    "توجد فترة نشطة متداخلة لنفس العنصر — أغلق الفترة السابقة قبل بدء الجديدة."
                )
            # عنصران قانونيان مختلفان لنفس الموظف (ضريبتان أو تأمينان)
            # يُحتسبان معًا فيُخصم من الموظف ضعف المستحق.
            statutory = {
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
                PayrollComponent.Method.PROGRESSIVE_TAX,
            }
            method = attrs.get("component", getattr(instance, "component", None))
            method = getattr(method, "method", None)
            if method in statutory:
                twins = (
                    EmployeeComponent.objects.filter(
                        employee=employee,
                        is_active=True,
                        component__method=method,
                    )
                    .exclude(component=component)
                    .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from))
                )
                if effective_to is not None:
                    twins = twins.filter(effective_from__lte=effective_to)
                if instance is not None:
                    twins = twins.exclude(pk=instance.pk)
                if twins.exists():
                    raise serializers.ValidationError(
                        "يوجد عنصر قانوني آخر من نفس النوع لنفس الموظف في فترة متداخلة — "
                        "عنصر واحد فقط للضريبة وواحد لكل حصة تأمين."
                    )
        return attrs


class AttendanceSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    # ساعات الإضافي بلا سقف = صرف ضخم بضغطة (1000 ساعة × أجر الساعة).
    overtime_hours = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, min_value=Decimal("0"), max_value=Decimal("24")
    )

    class Meta:
        model = AttendanceRecord
        fields = [
            "id",
            "employee",
            "employee_name",
            "work_date",
            "status",
            "worked_hours",
            "overtime_hours",
            "friday_worked",
            "late_minutes",
            "notes",
            "manual_override",
        ]
        read_only_fields = ["manual_override"]

    # أي إنشاء أو تعديل من هذه الواجهة كتابة بشرية: يُوسم السجل
    # بـ«تصحيح يدوي» فلا يطمسه تجميع البصمات لاحقًا. الحقل للقراءة فقط
    # في الـAPI — يُضبط هنا لا من جسم الطلب، حتى لا يُلغي عميلٌ الوسم.
    def create(self, validated_data):
        validated_data["manual_override"] = True
        return super().create(validated_data)

    # الحقول المؤثرة على الحضور المحتسب: تغيّر أي منها وسم التصحيح اليدوي.
    # تعديل الملاحظات وحدها لا يقفل اليوم أمام البصمات.
    TIME_AFFECTING_FIELDS = (
        "employee",
        "work_date",
        "status",
        "worked_hours",
        "overtime_hours",
        "friday_worked",
        "late_minutes",
    )

    def update(self, instance, validated_data):
        changed = any(
            field in validated_data and validated_data[field] != getattr(instance, field)
            for field in self.TIME_AFFECTING_FIELDS
        )
        if changed:
            validated_data["manual_override"] = True
        return super().update(instance, validated_data)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = self.instance
        employee = attrs.get("employee", getattr(instance, "employee", None))
        work_date = attrs.get("work_date", getattr(instance, "work_date", None))
        # الحضور داخل فترة مرتبات مرحّلة أو مصروفة لا يُضاف ولا يُعدّل:
        # نتيجة المرتبات لقطة لحظة الترحيل، فأي تغيير بعدها يجعل سجل
        # الحضور يخالف ما دُفع فعلًا. التصحيح بعكس الترحيل/الصرف أولًا.
        if employee is not None and work_date is not None:
            if AttendanceRecord._is_locked_by_paid_payroll(employee.pk, work_date):
                raise serializers.ValidationError(AttendanceRecord.POSTED_PERIOD_MESSAGE)
        # نقل السجل من يوم مقفل إلى يوم آخر ممنوع كذلك: اليوم القديم
        # يبقى مقفلًا حتى لو تغيّر تاريخ السجل.
        if instance is not None and AttendanceRecord._is_locked_by_paid_payroll(
            instance.employee_id, instance.work_date
        ):
            raise serializers.ValidationError(AttendanceRecord.POSTED_PERIOD_MESSAGE)
        # ويوم له بصمات لا يُنقل: المزوّج يجمّع بـ(الموظف، يوم البصمة)، فنقل
        # السجل إلى تاريخ أو موظف آخر يترك اليوم الأصلي فراغًا يعيد المزوّج
        # ملأه «حاضر» عند أول استيراد — أي طمس التصحيح اليدوي نفسه.
        if instance is not None:
            moved = (employee is not None and employee.pk != instance.employee_id) or (
                work_date is not None and work_date != instance.work_date
            )
            if moved and instance.has_punches():
                raise serializers.ValidationError(AttendanceRecord.PUNCH_DAY_VACATE_MESSAGE)
        return attrs


class LeaveRequestSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    # عدد الأيام مشتق من أيام العمل في المدة، فليس مطلوبًا في الطلب:
    # يُحسب على الخادم ولا يُقبل رقم مخالف (بند M-062).
    days = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "employee",
            "employee_name",
            "kind",
            "start_date",
            "end_date",
            "days",
            "reason",
            "status",
            "approved_by",
            "approved_at",
            "cancelled_by",
            "cancelled_at",
            "cancellation_reason",
            "created_at",
        ]
        read_only_fields = [
            "status",
            "approved_by",
            "approved_at",
            "cancelled_by",
            "cancelled_at",
            "cancellation_reason",
            "created_at",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = self.instance
        if instance is not None and instance.status == LeaveRequest.Status.APPROVED:
            # الإجازة المعتمدة لا تُعدَّل مباشرة: تغيير الموظف/النوع/
            # التواريخ/الأيام بعد الاعتماد يغيّر أثرًا اعتُمد وربما
            # دخل مرتبات مرحّلة. التصحيح بطلب جديد وإعادة اعتماد.
            protected = ("employee", "kind", "start_date", "end_date", "days")
            if any(field in attrs and attrs[field] != getattr(instance, field) for field in protected):
                raise serializers.ValidationError("الإجازة المعتمدة لا تُعدَّل — أنشئ طلبًا جديدًا ليُعاد اعتماده.")
        if instance is not None:
            # تعديل يمس فترة مرتبات مرحّلة/مصروفة ممنوع ولو قبل
            # الاعتماد: الفترة أُقفلت محاسبيًا على التواريخ القديمة.
            employee = attrs.get("employee", instance.employee)
            start = attrs.get("start_date", instance.start_date)
            end = attrs.get("end_date", instance.end_date)
            touched = (
                employee.pk != instance.employee_id
                or start != instance.start_date
                or end != instance.end_date
                or attrs.get("days", instance.days) != instance.days
                or attrs.get("kind", instance.kind) != instance.kind
            )
            if (
                touched
                and PayrollCycle.objects.filter(
                    company=employee.company,
                    status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
                    period_start__lte=max(end, instance.end_date),
                    period_end__gte=min(start, instance.start_date),
                ).exists()
            ):
                raise serializers.ValidationError("لا يمكن تعديل إجازة تمس فترة مرتبات مرحّلة أو مصروفة.")
        # عدد الأيام مشتق من أيام العمل (بند M-062): إجازة 30 يومًا بـdays=0.5
        # كانت تُقبل وتستهلك نصف يوم من الرصيد بينما الموظف غائب الشهر كله.
        # الآن يُحسب على الخادم، وأي رقم مخالف يُرفض برسالة تحمل العدد الصحيح؛
        # ونصف اليوم يبقى سجلًا بكسر (0.5) على طلب مدته يوم واحد.
        employee = attrs.get("employee", getattr(instance, "employee", None))
        start = attrs.get("start_date", getattr(instance, "start_date", None))
        end = attrs.get("end_date", getattr(instance, "end_date", None))
        if employee is not None and start and end and end >= start:
            from .services import leave_working_days

            working_days = leave_working_days(employee, start, end)
            span = Decimal((end - start).days + 1)
            declared = Decimal(str(attrs["days"])) if attrs.get("days") is not None else None
            if declared is not None and declared > span:
                raise serializers.ValidationError({"days": f"عدد الأيام ({declared}) يتجاوز مدة الطلب ({span}) يومًا."})
            if working_days <= 0:
                raise serializers.ValidationError(
                    {"end_date": "المدة المختارة كلها جُمَع أو عُطل مسجلة — لا أيام عمل فيها، فلا إجازة تُسجَّل."}
                )
            half_day = working_days == 1 and declared == Decimal("0.5")
            if declared is None:
                # حقل بلا رقم: يُشتق. في التعديل لا نكتب قيمة لم تُرسل —
                # إلا إذا تغيّر الموظف أو التواريخ فأيام العمل نفسها تغيّرت.
                identity_changed = instance is not None and (
                    employee.pk != instance.employee_id or start != instance.start_date or end != instance.end_date
                )
                if instance is None or identity_changed:
                    attrs["days"] = working_days
            elif declared != working_days and not half_day:
                raise serializers.ValidationError(
                    {
                        "days": (
                            f"عدد أيام الطلب مشتق من أيام العمل: {working_days} يومًا "
                            f"(المدة {span} يومًا تقويميًا بلا الجُمَع والعُطل). اكتب {working_days} "
                            "أو عدّل التواريخ؛ نصف اليوم يُسجَّل 0.5 على طلب مدته يوم واحد."
                        )
                    }
                )
        return attrs


class LoanInstallmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = LoanInstallment
        fields = [
            "id",
            "loan",
            "due_date",
            "amount",
            "paid_amount",
            "paid_date",
            "status",
            "payroll_cycle",
            "override_amount",
            "override_reason",
            "override_at",
        ]
        # تعديل مبلغ القسط له مساراه (installment-plan / cycle-override)
        # بتدقيق وسبب وسقف الرصيد — لا يُكتب من الحفظ العام.
        read_only_fields = [
            "paid_amount",
            "paid_date",
            "status",
            "payroll_cycle",
            "override_amount",
            "override_reason",
            "override_at",
        ]


class LoanRepaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = LoanRepayment
        fields = [
            "id",
            "loan",
            "amount",
            "payment_date",
            "treasury_transaction",
            "reversal_transaction",
            "reversed_at",
            "allocation",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class EmployeeLoanSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    installments = LoanInstallmentSerializer(many=True, read_only=True)
    repayments = LoanRepaymentSerializer(many=True, read_only=True)
    # HR-04: الأقساط تُبنى على قيم الصرف — لا تُعدَّل بعد الصرف.
    LOCKED_AFTER_DISBURSEMENT = (
        "employee",
        "principal",
        "installment_count",
        "installment_amount",
        "issue_date",
        "receivable_account",
    )

    class Meta:
        model = EmployeeLoan
        fields = [
            "id",
            "employee",
            "employee_name",
            "company",
            "reference",
            "issue_date",
            "principal",
            "installment_count",
            "installment_amount",
            "receivable_account",
            "disbursement_transaction",
            "disbursed_at",
            "disbursed_by",
            "outstanding_balance",
            "status",
            "is_frozen",
            "frozen_at",
            "frozen_reason",
            "unfrozen_at",
            "notes",
            "installments",
            "repayments",
        ]
        read_only_fields = [
            "company",
            "disbursement_transaction",
            "disbursed_at",
            "disbursed_by",
            "outstanding_balance",
            "status",
            # التجميد له مساراه الخاصان (freeze/unfreeze) بتدقيق وسبب؛
            # تعديله من الحفظ العام يفتح تجميدًا بلا أثر.
            "is_frozen",
            "frozen_at",
            "frozen_reason",
            "unfrozen_at",
        ]

    # بعد الصرف لا تتغير حقول أساس القرض: الأقساط وقيد 1150 (أو الحساب
    # المخصص للسلفة) بُنيت على هذه القيم، فتعديلها يترك الأقساط تُرحَّل
    # على حساب آخر وأرصدة لا تطابق الأصل.
    LOCKED_AFTER_DISBURSEMENT = (
        "employee",
        "principal",
        "installment_count",
        "installment_amount",
        "issue_date",
        "receivable_account",
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance is not None and (self.instance.disbursed_at or self.instance.disbursement_transaction_id):
            _reject_frozen_changes(
                attrs,
                self.instance,
                self.LOCKED_AFTER_DISBURSEMENT,
                "هذا الحقل مجمّد بعد صرف السلفة؛ لا يُعدَّل حتى لا تختلف الأقساط "
                "والقيود عن أصل السلفة وحسابها — ألغِ السلفة أو سوِّها بسلفة جديدة.",
            )
        return attrs

    def create(self, validated_data):
        # سلفة مجدولة بتاريخ إصدار مستقبلي لم تُصرف بعد: لا رصيد مستحق
        # عليها اليوم. الصرف في تاريخها (أو بعده) يعيد الرصيد إلى الأصل،
        # فلا تظهر سلفة لم يخرج نقدها كأنها مصروفة.
        issue_date = validated_data.get("issue_date")
        if issue_date is not None and issue_date > clock_today():
            validated_data["outstanding_balance"] = Decimal("0")
        else:
            validated_data["outstanding_balance"] = validated_data["principal"]
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if instance.disbursement_transaction_id:
            locked = [name for name in self.LOCKED_AFTER_DISBURSEMENT if name in validated_data]
            if locked:
                raise serializers.ValidationError(
                    "لا تُعدَّل بيانات السلفة المصروفة (الموظف/الأصل/الأقساط/تاريخ الإصدار/الحساب)؛ الأقساط المرحّلة مبنية عليها."
                )
        # قبل الصرف فقط، وعندما يتغير أساس الرصيد فعلًا (الأصل أو تاريخ
        # الإصدار): تعديل الملاحظات أو غيره لا يعيد الرصيد إلى الأصل بعد
        # أن خُصم منه قسط. سلفة ملغاة أو مسددة لا يُستعاد رصيدها أبدًا.
        recompute = (
            instance.status == EmployeeLoan.Status.ACTIVE
            and not (instance.disbursed_at or instance.disbursement_transaction_id)
            and any(name in validated_data for name in ("principal", "issue_date"))
        )
        instance = super().update(instance, validated_data)
        if recompute:
            issue_date = instance.issue_date
            balance = Decimal("0") if issue_date is not None and issue_date > clock_today() else instance.principal
            EmployeeLoan.objects.filter(pk=instance.pk).update(outstanding_balance=balance)
            instance.outstanding_balance = balance
        return instance


class TaxTableSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = TaxTable
        fields = ["id", "code", "country", "name_ar", "law_reference"]


class TaxTableVersionSerializer(ValidatedModelSerializer):
    table_code = serializers.CharField(source="tax_table.code", read_only=True)

    class Meta:
        model = TaxTableVersion
        fields = [
            "id",
            "tax_table",
            "table_code",
            "valid_from",
            "valid_to",
            "annual_personal_exemption",
            "bracket_groups",
            "created_at",
        ]
        read_only_fields = ["created_at"]

    def validate(self, attrs):
        # لا تعديل على إصدار سارٍ سبق استخدامه في احتساب — أضف إصدارًا جديدًا.
        if self.instance is not None:
            changed = [
                f
                for f in (
                    "tax_table",
                    "valid_from",
                    "annual_personal_exemption",
                    "bracket_groups",
                )
                if f in attrs
                and getattr(self.instance, f if f != "tax_table" else "tax_table_id")
                != (attrs[f].pk if f == "tax_table" else attrs[f])
            ]
            if changed:
                raise serializers.ValidationError("لا يمكن تعديل إصدار جدول ضريبي؛ أضف إصدارًا جديدًا بتاريخ سريان جديد.")
        # إصدار جدول بلد آخر لا يُقبل لشركة هذا البلد (نفس جدول بنود البلد).
        table = attrs.get("tax_table") or getattr(self.instance, "tax_table", None)
        if table is not None:
            request = self.context.get("request")
            company = None
            if request is not None:
                from core.permissions import company_from_request

                company = company_from_request(request)
            if company is not None:
                try:
                    assert_item_country(company.country, table.country, "هذا الجدول الضريبي")
                except CountryFeatureError as exc:
                    raise serializers.ValidationError({"tax_table": str(exc)}) from None
        return attrs


class PayrollRuleSetSerializer(ValidatedModelSerializer):
    # تنبيه قراءة فقط: الحزمة القانونية اتغيّرت والقواعد دي لسه على أرقامها
    # القديمة (النسب تُنسخ عند البذر ولا تتحدّث تلقائيًا).
    insurance_pack_warning = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRuleSet
        fields = [
            "id",
            "company",
            "country",
            "name",
            "effective_from",
            "effective_to",
            "configuration",
            "retirement_age",
            "is_active",
            "created_at",
            "insurance_pack_warning",
        ]
        read_only_fields = ["company", "created_at"]

    def get_insurance_pack_warning(self, obj):
        from hr.services import insurance_pack_status

        if obj.company_id is None:
            return ""
        status = insurance_pack_status(obj.company)
        # تنبيهان مختلفان على نفس الشاشة: قواعد قديمة (نسخة/أرقام) وحزمة
        # انتهت صلاحيتها. كلاهما يعني «الأرقام المستخدمة مش محدَّثة».
        return status.get("message") or status.get("expiry_message", "")

    def validate(self, attrs):
        company = attrs.get("company", getattr(self.instance, "company", None))
        country = attrs.get("country", getattr(self.instance, "country", None))
        if company and country and company.country != country:
            raise serializers.ValidationError(
                {
                    "country": "بلد مجموعة القواعد يجب أن يطابق بلد الشركة.",
                }
            )
        retirement_age = attrs.get("retirement_age", getattr(self.instance, "retirement_age", 60))
        if retirement_age not in (60, 61):
            raise serializers.ValidationError(
                {
                    "retirement_age": "سن التقاعد المسموح به 60 أو 61 سنة فقط.",
                }
            )
        configuration = attrs.get("configuration", getattr(self.instance, "configuration", {}))
        if not isinstance(configuration, dict):
            raise serializers.ValidationError(
                {
                    "configuration": "إعدادات المرتبات يجب أن تكون كائن إعدادات صحيحًا.",
                }
            )
        # الضريبة لا تعيش هنا أبدًا — مصدرها جداول ضريبية مؤرخة الإصدار.
        if "tax" in configuration:
            raise serializers.ValidationError(
                {
                    "configuration": "الضريبة تُدار من جداول ضريبية مؤرخة الإصدار "
                    "(TaxTableVersion) وليس من مجموعة القواعد.",
                }
            )
        if configuration.get("insurance_expat") and not is_feature_available(country, "saudi_payroll"):
            raise serializers.ValidationError({"configuration": "تأمينات الوافدين (GOSI) تخص الشركات السعودية فقط."})
        if country == "SA" and configuration.get("tax"):
            raise serializers.ValidationError(
                {
                    "configuration": "السعودية لا تطبق ضريبة دخل على رواتب الموظفين؛ أدخل إعدادات التأمينات GOSI فقط.",
                }
            )

        def numeric(value, field, *, minimum=None, maximum=None):
            try:
                number = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError(
                    {
                        "configuration": f"القيمة {field} يجب أن تكون رقمًا صحيحًا.",
                    }
                ) from None
            if (
                not number.is_finite()
                or (minimum is not None and number < minimum)
                or (maximum is not None and number > maximum)
            ):
                raise serializers.ValidationError(
                    {
                        "configuration": f"القيمة {field} خارج النطاق المسموح.",
                    }
                )
            return number

        divisor = configuration.get("monthly_daily_divisor")
        if divisor is not None:
            # المقسم هو أيام الشهر (28–31): مقسم أقل من 28 يدفع أساسًا أكبر
            # من الراتب (26 مقابل شهر 30 يومًا = 115%)، وأكثر من 31 يخفضه.
            numeric(divisor, "monthly_daily_divisor", minimum=Decimal("28"), maximum=Decimal("31"))
        for section_name in ("insurance", "insurance_expat"):
            insurance = configuration.get(section_name, {})
            if insurance is None:
                continue
            if not isinstance(insurance, dict):
                raise serializers.ValidationError(
                    {
                        "configuration": f"قسم {section_name} يجب أن يكون كائنًا.",
                    }
                )
            min_base = (
                numeric(insurance["min_base"], f"{section_name}.min_base", minimum=Decimal("0"))
                if "min_base" in insurance
                else None
            )
            max_base = (
                numeric(insurance["max_base"], f"{section_name}.max_base", minimum=Decimal("0"))
                if "max_base" in insurance
                else None
            )
            if min_base is not None and max_base is not None and min_base > max_base:
                raise serializers.ValidationError(
                    {
                        "configuration": "حد التأمين الأدنى لا يمكن أن يتجاوز الحد الأعلى.",
                    }
                )
            for rate_key in ("employee_rate", "employer_rate"):
                if rate_key in insurance:
                    numeric(
                        insurance[rate_key],
                        f"{section_name}.{rate_key}",
                        minimum=Decimal("0"),
                        maximum=Decimal("100"),
                    )
        # لا تداخل بين إصدارات القواعد النشطة لنفس الشركة والبلد —
        # التحقق في PayrollRuleSet.clean() (يعمل عند الإنشاء والتعديل).
        return attrs


class PayrollResultLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollResultLine
        fields = [
            "id",
            "component",
            "code_snapshot",
            "name_snapshot",
            "kind_snapshot",
            "amount",
            "display_only",
            "calculation_snapshot",
        ]


class PayrollResultSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)
    lines = PayrollResultLineSerializer(many=True, read_only=True)
    # السطر محسوب على حزمة تأمينات منتهية؟ الحساب يكمل، والكشف يقولها.
    pack_note = serializers.SerializerMethodField()

    def get_pack_note(self, obj):
        from hr.services import payroll_pack_note

        return payroll_pack_note(obj.cycle) if obj.cycle_id else ""

    class Meta:
        model = PayrollResult
        fields = [
            "id",
            "cycle",
            "employee",
            "employee_code",
            "employee_name",
            "basic_salary_snapshot",
            "earnings_total",
            "employee_deductions_total",
            "employer_share_total",
            "net_pay",
            "company_cost",
            "calculation_snapshot",
            "pack_note",
            "lines",
        ]


class PayrollPostingSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = PayrollPosting
        fields = [
            "id",
            "cycle",
            "branch",
            "branch_name",
            "journal_entry",
            "payment_journal_entry",
            "payment_treasury_transaction",
            "payment_reversal_transaction",
            "is_current",
            "created_at",
        ]


class PayrollCycleSerializer(ValidatedModelSerializer):
    results = PayrollResultSerializer(many=True, read_only=True)
    postings = PayrollPostingSerializer(many=True, read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = PayrollCycle
        fields = [
            "id",
            "company",
            "period_start",
            "period_end",
            "payment_date",
            "status",
            "status_display",
            "rule_set",
            "journal_entry",
            "created_by",
            "calculated_by",
            "calculated_at",
            "reviewed_by",
            "reviewed_at",
            "approved_by",
            "approved_at",
            "posted_by",
            "posted_at",
            "paid_by",
            "paid_at",
            "created_at",
            "updated_at",
            "results",
            "postings",
        ]
        read_only_fields = [
            "company",
            "status",
            "journal_entry",
            "created_by",
            "calculated_by",
            "calculated_at",
            "reviewed_by",
            "reviewed_at",
            "approved_by",
            "approved_at",
            "posted_by",
            "posted_at",
            "paid_by",
            "paid_at",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        rule_set = attrs.get("rule_set", getattr(self.instance, "rule_set", None))
        company = attrs.get("company", getattr(self.instance, "company", None))
        if company is None:
            request = self.context.get("request")
            if request is not None:
                from core.permissions import company_from_request

                company = company_from_request(request)
        if rule_set and company and rule_set.company_id != company.pk:
            raise serializers.ValidationError(
                {
                    "rule_set": "مجموعة القواعد يجب أن تتبع نفس الشركة.",
                }
            )
        period_start = attrs.get("period_start", getattr(self.instance, "period_start", None))
        period_end = attrs.get("period_end", getattr(self.instance, "period_end", None))
        # إنشاء دورة: لا بد من مجموعة قواعد نشطة تغطي كامل الفترة —
        # تُختار السارية تلقائيًا إن لم تُرسل، وغيابها رفض عربي واضح
        # الآن لا عند الاحتساب.
        if self.instance is None and company is not None and period_start and period_end:
            covering = PayrollRuleSet.objects.filter(
                company=company,
                country=company.country,
                is_active=True,
                effective_from__lte=period_start,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=period_end))
            if rule_set is None:
                rule_set = covering.order_by("-effective_from").first()
                if rule_set is None:
                    raise serializers.ValidationError(
                        {
                            "rule_set": "لا توجد مجموعة قواعد مرتبات نشطة تغطي فترة الدورة؛ "
                            "أنشئ مجموعة قواعد سارية على الفترة أولًا."
                        }
                    )
                attrs["rule_set"] = rule_set
            elif not covering.filter(pk=rule_set.pk).exists():
                raise serializers.ValidationError(
                    {"rule_set": "مجموعة القواعد المختارة لا تغطي كامل فترة الدورة أو غير نشطة."}
                )
        # فترة الدورة ومجموعتها تُجمَّدان فور الاحتساب: تعديل الفترة بعده
        # ينقل مرتبات شهر إلى شهر آخر فيُدفع شهر مرتين (دورة معدّلة + دورة
        # صحيحة). تاريخ الصرف يبقى قابلًا للتعديل حتى الترحيل (سياسة HR-10).
        if self.instance is not None and self.instance.status != PayrollCycle.Status.DRAFT:
            _reject_frozen_changes(
                attrs,
                self.instance,
                ("period_start", "period_end", "rule_set"),
                "لا يمكن تعديل فترة الدورة أو قواعدها بعد الاحتساب؛ هذه البيانات أساس النتائج "
                "والقيود. أنشئ دورة جديدة بالفترة الصحيحة.",
            )
        if self.instance is not None and self.instance.status not in (
            PayrollCycle.Status.DRAFT,
            PayrollCycle.Status.CALCULATED,
        ):
            _reject_frozen_changes(
                attrs,
                self.instance,
                ("payment_date",),
                "لا يمكن تعديل تاريخ صرف الدورة بعد إرسالها للمراجعة أو اعتمادها أو ترحيلها؛ "
                "هذه البيانات أساس القيود المرحّلة.",
            )
        # فترتان متداخلتان لشركة واحدة = الشهر المتداخل يُحتسب ويُدفع مرتين.
        if company is not None and period_start and period_end:
            overlap = PayrollCycle.objects.filter(
                company=company,
                period_start__lte=period_end,
                period_end__gte=period_start,
            )
            if self.instance is not None:
                overlap = overlap.exclude(pk=self.instance.pk)
            clash = overlap.order_by("period_start", "pk").first()
            if clash is not None:
                raise serializers.ValidationError(
                    {
                        "period_start": "الفترة تتداخل مع دورة مرتبات أخرى "
                        f"({clash.period_start} — {clash.period_end})؛ الشهر المتداخل يُدفع مرتين."
                    }
                )
        return attrs


class InsuranceAuthoritySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = InsuranceAuthority
        fields = ["id", "company", "name", "code", "is_default", "is_active", "created_at"]
        read_only_fields = ["company", "created_at"]


class InsuranceSettlementPaymentSerializer(serializers.ModelSerializer):
    """الدفعة تُقرأ فقط: تُنشأ بالسداد وتُلغى بالعكس، لا تُحرَّر يدويًا."""

    class Meta:
        model = InsuranceSettlementPayment
        fields = [
            "id",
            "settlement",
            "amount",
            "payment_date",
            "treasury_account",
            "treasury_transaction",
            "liability_settlement",
            "reversal_transaction",
            "cancelled_at",
            "cancelled_by",
            "cancel_reason",
            "note",
            "created_by",
            "created_at",
        ]
        read_only_fields = fields


class InsuranceSettlementSerializer(serializers.ModelSerializer):
    authority_name = serializers.CharField(source="authority.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payments = InsuranceSettlementPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = InsuranceSettlement
        fields = [
            "id",
            "company",
            "authority",
            "authority_name",
            "period_key",
            "period_start",
            "period_end",
            "total_employee",
            "total_employer",
            "total_amount",
            "amount_paid",
            "remaining_amount",
            "status",
            "status_display",
            "treasury_account",
            "treasury_transaction",
            "journal_entry",
            "notes",
            "settled_at",
            "cancelled_at",
            "cancelled_by",
            "cancel_reason",
            "created_by",
            "created_at",
            "payments",
        ]
        read_only_fields = [
            "company",
            "period_start",
            "period_end",
            "total_employee",
            "total_employer",
            "total_amount",
            "amount_paid",
            "status",
            "treasury_account",
            "treasury_transaction",
            "journal_entry",
            "settled_at",
            "cancelled_at",
            "cancelled_by",
            "cancel_reason",
            "created_by",
            "created_at",
        ]


class PayrollLiabilitySettlementSerializer(ValidatedModelSerializer):
    class Meta:
        model = PayrollLiabilitySettlement
        fields = [
            "id",
            "company",
            "cycle",
            "treasury_account",
            "amount",
            "settlement_date",
            "description",
            "status",
            "treasury_transaction",
            "reversal_transaction",
            "created_by",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "treasury_transaction",
            "reversal_transaction",
            "created_by",
            "created_at",
        ]


class LeavePolicySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = LeavePolicy
        fields = [
            "id",
            "company",
            "effective_from",
            "annual_days",
            "sick_days",
            "emergency_days",
            # M-053: تصاعد الاستحقاق السنوي مع الخدمة/السن.
            "long_service_years",
            "long_service_annual_days",
            "long_service_age",
            # M-057 (HR-13): حقلا الترحيل كانا في النموذج والخدمة وحدهما،
            # وغائبين عن الـAPI — فترحيل الإجازة كان مستحيل التفعيل من
            # الشاشة (الافتراضي صفر = لا ترحيل) ويبقى ميزة ميتة.
            "carryover_max_days",
            "carryover_start_year",
            "cap_applies_to_settlement",
            # بند ١٦: سقف المرضية يُطبَّق عند الاعتماد — والمفتاح من الشاشة.
            "enforce_sick_cap",
            # HR-19أ: شرائح أجر الإجازة المرضية (٧٥٪ / ٨٥٪ / بلا أجر).
            "sick_paid_days_first",
            "sick_first_rate",
            "sick_paid_days_second",
            "sick_second_rate",
        ]
        read_only_fields = ["company", "effective_from"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        for field in (
            "annual_days",
            "sick_days",
            "emergency_days",
            "long_service_annual_days",
            "sick_first_rate",
            "sick_second_rate",
        ):
            value = attrs.get(field, getattr(self.instance, field, None))
            if value is not None and value < 0:
                raise serializers.ValidationError({field: "أيام الإجازة في السياسة لا يمكن أن تكون سالبة."})
        # إجازات-7: نسبة مرضية فوق 100٪ استقطاعها سالب يزيد الصافي.
        for field in ("sick_first_rate", "sick_second_rate"):
            value = attrs.get(field, getattr(self.instance, field, None))
            if value is not None and value > 100:
                raise serializers.ValidationError({field: "نسبة أجر الإجازة المرضية لا تتجاوز 100٪ من الأجر."})
        # M-053: استحقاق التصاعد لا يقل عن الاستحقاق الأساسي — سياسة تُخفّض
        # الاستحقاق بعد عشر سنوات خدمة ليست تصاعدًا بل خطأ إدخال.
        # HR-13: سقف الترحيل لا يكون سالبًا، وسنة البداية داخل نطاق معقول.
        carryover = attrs.get("carryover_max_days", getattr(self.instance, "carryover_max_days", None))
        if carryover is not None and carryover < 0:
            raise serializers.ValidationError({"carryover_max_days": "سقف الترحيل لا يكون سالبًا."})
        start_year = attrs.get("carryover_start_year", getattr(self.instance, "carryover_start_year", None))
        if start_year is not None and not (2000 <= start_year <= 2100):
            raise serializers.ValidationError({"carryover_start_year": "سنة بدء الترحيل غير منطقية."})
        base = attrs.get("annual_days", getattr(self.instance, "annual_days", None))
        higher = attrs.get("long_service_annual_days", getattr(self.instance, "long_service_annual_days", None))
        if base is not None and higher is not None and higher < base:
            raise serializers.ValidationError(
                {"long_service_annual_days": "الاستحقاق بعد سنوات الخدمة لا يقل عن الاستحقاق السنوي الأساسي."}
            )
        return attrs


class EmployeeBonusSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = EmployeeBonus
        # الشركة عبر الموظف — لا حقل company في النموذج.
        fields = ["id", "employee", "bonus_date", "amount", "reason", "created_by", "created_at"]
        read_only_fields = ["created_by", "created_at"]

    def validate_amount(self, value):
        # S5-02: المكافأة السالبة أو الصفرية لا معنى لها، وقيد النموذج
        # كان يردّها بخطأ قاعدة بيانات (500) بدل رسالة تحقق واضحة.
        if value is None or value <= 0:
            raise serializers.ValidationError("مبلغ المكافأة يجب أن يكون أكبر من صفر.")
        return value

    def validate(self, attrs):
        company = self.context.get("company")
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        if company and employee and employee.company_id != company.id:
            raise serializers.ValidationError("الموظف يجب أن يتبع نفس الشركة.")
        return attrs


class DeductionRuleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    component_code = serializers.CharField(source="component.code", read_only=True)
    component_name = serializers.CharField(source="component.name_ar", read_only=True)

    class Meta:
        model = DeductionRule
        fields = [
            "id",
            "company",
            "component",
            "component_code",
            "component_name",
            "name_ar",
            "source",
            "method",
            "value",
            "is_system",
            "insured_only",
            "contract_type",
            "department",
            "grade",
            "position",
            "branch",
            "is_active",
        ]
        read_only_fields = ["company"]

    def validate(self, attrs):
        component = attrs.get("component") or getattr(self.instance, "component", None)
        if component is not None and component.kind != PayrollComponent.Kind.DEDUCTION:
            raise serializers.ValidationError({"component": "قاعدة الاستقطاع تُبنى على بند من نوع «استقطاع موظف» فقط."})
        source = attrs.get("source", getattr(self.instance, "source", "manual"))
        is_system = attrs.get("is_system", getattr(self.instance, "is_system", False))
        if is_system and source != "auto":
            raise serializers.ValidationError({"source": "القاعدة النظامية تلقائية بالضرورة."})
        # القاعدة النظامية لا تُوقف: تأمينات/ضريبة/قسط سلفة تُحسب دايمًا، وإيقافها
        # يخرّب حسابًا قانونيًا. الإيقاف يخص القواعد اليدوية وحدها.
        if is_system and attrs.get("is_active") is False:
            raise serializers.ValidationError(
                {"is_active": "القاعدة النظامية لا تُوقف — التأمينات والضريبة وقسط السلفة تُحسب دائمًا."}
            )
        return attrs


class EmployeeDisciplinarySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = EmployeeDisciplinary
        # الشركة عبر الموظف — لا حقل company في النموذج.
        fields = [
            "id",
            "employee",
            "action_date",
            "action",
            "description",
            "deduction_amount",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["created_by", "created_at"]

    def validate_deduction_amount(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("خصم الجزاء لا يمكن أن يكون سالبًا — الجزاء يُخصم لا يُضاف.")
        return value

    def validate(self, attrs):
        company = self.context.get("company")
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        if company and employee and employee.company_id != company.id:
            raise serializers.ValidationError("الموظف يجب أن يتبع نفس الشركة.")
        return attrs


# --- فجوات HR (5–11) ---------------------------------------------------------


class _CompanyEmployeeValidatedSerializer(ValidatedModelSerializer):
    """يتحقق أن موظف السجل يتبع شركة الطلب (للنماذج بلا حقل company)."""

    def validate(self, attrs):
        company = self.context.get("company")
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        if company and employee and employee.company_id != company.id:
            raise serializers.ValidationError("الموظف يجب أن يتبع نفس الشركة.")
        return attrs


class RecruitmentRequestSerializer(ValidatedModelSerializer):
    position_name = serializers.CharField(source="position.name_ar", read_only=True)
    department_name = serializers.CharField(source="department.name_ar", read_only=True)
    hired_count = serializers.SerializerMethodField()

    class Meta:
        model = RecruitmentRequest
        fields = [
            "id",
            "company",
            "title",
            "position",
            "position_name",
            "department",
            "department_name",
            "headcount",
            "hired_count",
            "justification",
            "status",
            "requested_by",
            "approved_by",
            "approved_at",
            "created_at",
        ]
        read_only_fields = ["company", "status", "requested_by", "approved_by", "approved_at", "created_at"]

    def get_hired_count(self, obj):
        return obj.candidates.filter(status="hired").count()


class RecruitmentCandidateSerializer(ValidatedModelSerializer):
    request_title = serializers.CharField(source="request.title", read_only=True)

    class Meta:
        model = RecruitmentCandidate
        fields = [
            "id",
            "request",
            "request_title",
            "full_name",
            "email",
            "phone",
            "status",
            "notes",
            "employee",
            "created_at",
        ]
        read_only_fields = ["status", "employee", "created_at"]

    def validate(self, attrs):
        company = self.context.get("company")
        request = attrs.get("request", getattr(self.instance, "request", None))
        if company and request and request.company_id != company.id:
            raise serializers.ValidationError("طلب التوظيف يجب أن يتبع نفس الشركة.")
        if request and self.instance is None and request.status in ("filled", "cancelled"):
            raise serializers.ValidationError("طلب التوظيف تم شغله أو أُلغي؛ لا مرشحين جدد.")
        return attrs


class RecruitmentInterviewSerializer(ValidatedModelSerializer):
    candidate_name = serializers.CharField(source="candidate.full_name", read_only=True)

    class Meta:
        model = RecruitmentInterview
        fields = [
            "id",
            "candidate",
            "candidate_name",
            "scheduled_at",
            "interviewer_name",
            "location",
            "evaluation",
            "score",
            "result",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class RecruitmentOfferSerializer(PayrollFieldsHiddenMixin, ValidatedModelSerializer):
    candidate_name = serializers.CharField(source="candidate.full_name", read_only=True)
    # الراتب المعروض للمرشح رقم أجر: يُعرض لمشاهدي المرتبات وحدهم.
    PAYROLL_ONLY_FIELDS = ("salary",)

    class Meta:
        model = RecruitmentOffer
        fields = [
            "id",
            "candidate",
            "candidate_name",
            "salary",
            "start_date",
            "branch",
            "contract_type",
            "expires_on",
            "status",
            "employee",
            "created_at",
            "decided_at",
        ]
        read_only_fields = ["status", "employee", "created_at", "decided_at"]


class SalaryIncreaseLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)

    class Meta:
        model = SalaryIncreaseLine
        fields = [
            "id",
            "decision",
            "employee",
            "employee_name",
            "employee_code",
            "contract_type",
            "previous_salary",
            "new_salary",
            "history",
        ]
        read_only_fields = fields


class ComponentApplicationSerializer(serializers.ModelSerializer):
    """مستند تطبيق بند: البند والشهر والعدد والإجمالي والمستبعدين."""

    component_name = serializers.CharField(source="component.name_ar", read_only=True)
    component_kind = serializers.CharField(source="component.kind", read_only=True)
    period_label = serializers.CharField(read_only=True)
    created_by_name = serializers.CharField(source="created_by.full_name_ar", read_only=True, default="")

    class Meta:
        model = ComponentApplication
        fields = [
            "id",
            "component",
            "component_name",
            "component_kind",
            "year",
            "month",
            "period_label",
            "mode",
            "value",
            "scope",
            "department",
            "grade",
            "position",
            "branch",
            "contract_type",
            "effective_from",
            "effective_to",
            "payout_mode",
            "status",
            "payment_transaction",
            "payment_reversal_transaction",
            "paid_at",
            "applied_count",
            "total_amount",
            "tax_amount",
            "net_amount",
            "tax_journal",
            "rows",
            "skipped",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = fields


class SalaryIncreaseSkipSerializer(serializers.ModelSerializer):
    """موظف استُثني من التطبيق: الاسم والكود لقطة وقت التطبيق."""

    class Meta:
        model = SalaryIncreaseSkip
        fields = ["id", "decision", "employee", "code", "name", "reason"]
        read_only_fields = fields


class SalaryIncreaseDecisionSerializer(ValidatedModelSerializer):
    lines = SalaryIncreaseLineSerializer(many=True, read_only=True)
    skips = SalaryIncreaseSkipSerializer(many=True, read_only=True)
    effective_date = serializers.DateField(read_only=True)

    class Meta:
        model = SalaryIncreaseDecision
        fields = [
            "id",
            "company",
            "title",
            "increase_type",
            "value",
            # قيمة لكل موظف لوحده: {"<employee_id>": {"type": "percent|fixed", "value": "..."}}
            "employee_values",
            "scope",
            "apply_mode",
            "component_name",
            "contract_type",
            "department",
            "grade",
            "position",
            "branch",
            "employees",
            "excluded_employees",
            "min_value",
            "min_type",
            "max_value",
            "max_type",
            "effective_year",
            "effective_month",
            "effective_date",
            "status",
            "created_by",
            "approved_by",
            "approved_at",
            "applied_by",
            "applied_at",
            "lines",
            "skips",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "created_by",
            "approved_by",
            "approved_at",
            "applied_by",
            "applied_at",
            "created_at",
        ]

    def validate(self, attrs):
        company = self.context.get("company") or getattr(self.instance, "company", None)
        if company:
            for field in ("employees", "excluded_employees"):
                for employee in attrs.get(field, []) or []:
                    if employee.company_id != company.id:
                        raise serializers.ValidationError({field: "كل الموظفين يجب أن يتبعوا نفس الشركة."})
        if self.instance and self.instance.status != "draft":
            raise serializers.ValidationError("قرار الزيادة لا يُعدَّل بعد اعتماده.")
        employee_values = attrs.get("employee_values")
        if employee_values not in (None, ""):
            from django.core.exceptions import ValidationError as DjangoValidationError

            from .services import normalise_increase_values

            try:
                attrs["employee_values"] = normalise_increase_values(employee_values)
            except DjangoValidationError as exc:
                raise serializers.ValidationError(
                    getattr(exc, "message_dict", None) or {"employee_values": exc.messages}
                ) from None
        if company:
            self._validate_contract_type(attrs, company)
        apply_mode = attrs.get("apply_mode", getattr(self.instance, "apply_mode", "merge_basic"))
        name = (attrs.get("component_name") or getattr(self.instance, "component_name", "") or "").strip()
        if apply_mode == "standalone" and not name:
            raise serializers.ValidationError(
                {"component_name": "اختر بند مستقل واكتب اسمه، أو اجعل التطبيق على الأساسي."}
            )
        if apply_mode == "merge_basic" and name:
            attrs["component_name"] = ""
        return attrs

    def _validate_contract_type(self, attrs, company):
        """نوع العقد يخص بلد الشركة، و«أخرى» اختيار يدوي لا فلتر تلقائي."""
        contract_type = attrs.get("contract_type")
        if contract_type is None:
            contract_type = getattr(self.instance, "contract_type", "")
        scope = attrs.get("scope") or getattr(self.instance, "scope", SalaryIncreaseDecision.Scope.ALL)
        code, manual = resolve_contract_type_filter(company, contract_type)
        if not code:
            return
        if manual and scope != SalaryIncreaseDecision.Scope.LIST:
            raise serializers.ValidationError(
                {"contract_type": "نوع العقد «أخرى» اختيار يدوي للموظفين؛ اختر النطاق «قائمة موظفين»."}
            )
        if scope != SalaryIncreaseDecision.Scope.LIST:
            return
        listed = attrs.get("employees")
        if listed is None:
            listed = list(self.instance.employees.all()) if self.instance else []
        outside = [employee for employee in listed if not contract_type_matches(company, employee, code, manual)]
        if outside:
            names = "، ".join(f"{employee.code} {employee.full_name_ar}" for employee in outside[:5])
            more = " وآخرون" if len(outside) > 5 else ""
            raise serializers.ValidationError(
                {"employees": f"موظفون خارج نوع العقد المختار: {names}{more}؛ راجع القائمة أو غيّر نوع العقد."}
            )


class SalaryIncreasePreviewSerializer(SalaryIncreaseDecisionSerializer):
    """معاينة أثر قرار الزيادة: نفس حقول القرار بلا عنوان — لا مستند يُحفظ.

    الحقول المحسوبة وحالة المستند لا معنى لها في معاينة، وغياب العنوان هنا
    مقصود: المستخدم يعاين قبل أن يسمّي القرار.
    """

    title = serializers.CharField(required=False, allow_blank=True)


class EndOfServiceSettlementSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)
    # HR-14: «المتاح للاستخدام» (بعد سقف الترحيل) بجانب «المدفوع» —
    # الرقمان قد يختلفان، والفرق مقصود ومعروض لا مخفي.
    available_leave_days = serializers.SerializerMethodField()

    def get_available_leave_days(self, obj):
        from .services import eos_settlement_snapshot

        try:
            snapshot = eos_settlement_snapshot(
                obj.employee,
                termination_date=obj.termination_date,
                reason=obj.reason,
                unused_leave_days=obj.unused_leave_days,
            )
        except Exception:  # لقطة للعرض فقط: فشلها لا يُسقط المستند
            return None
        return str(snapshot["available_leave_days"])

    # HR-02: تغيير أي مدخل للمبلغ يعيد احتسابه من الخدمة نفسها.
    RECALC_FIELDS = ("employee", "termination_date", "reason", "article_85_basis", "unused_leave_days")

    class Meta:
        model = EndOfServiceSettlement
        fields = [
            "id",
            "company",
            "employee",
            "employee_name",
            "employee_code",
            "termination_date",
            "reason",
            "article_85_basis",
            "status",
            "years_of_service",
            "months_due",
            "salary_snapshot",
            "eos_amount",
            "unused_leave_days",
            "available_leave_days",
            "unused_leave_amount",
            "loan_deduction",
            "loan_carryover",
            "net_amount",
            "expense_account",
            "journal_entry",
            "reversal_journal_entry",
            "payment_transaction",
            "notes",
            "created_by",
            "posted_by",
            "posted_at",
            "paid_at",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "years_of_service",
            "months_due",
            "salary_snapshot",
            "eos_amount",
            "unused_leave_amount",
            "loan_deduction",
            "loan_carryover",
            "net_amount",
            "journal_entry",
            "reversal_journal_entry",
            "payment_transaction",
            "created_by",
            "posted_by",
            "posted_at",
            "paid_at",
            "created_at",
        ]

    # حساب المصروف وحده يبقى مجمّدًا بعد الإنشاء: المبلغ لا يعتمد عليه،
    # لكن تغييره يصرف التسوية على حساب آخر، ولا يعيد recalculate_eos_settlement
    # احتسابه، فيُرفض صراحة بدل تغيير صامت. باقي مدخلات المبلغ تُعاد حسابها.
    FROZEN_AFTER_CREATE = ("expense_account",)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        _reject_frozen_changes(
            attrs,
            self.instance,
            self.FROZEN_AFTER_CREATE,
            "حساب مصروف التسوية مجمّد بعد إنشائها لأن الترحيل يتم عليه؛ احذف المسودة وأنشئ تسوية جديدة بالحساب الصحيح.",
        )
        return attrs

    def update(self, instance, validated_data):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from .services import recalculate_eos_settlement

        if instance.status != EndOfServiceSettlement.Status.DRAFT:
            raise serializers.ValidationError("لا تُعدَّل تسوية نهاية الخدمة بعد ترحيلها؛ اعكسها أولًا.")
        touched = {name: validated_data.pop(name) for name in self.RECALC_FIELDS if name in validated_data}
        instance = super().update(instance, validated_data)
        if touched:
            try:
                instance = recalculate_eos_settlement(instance, **touched)
            except DjangoValidationError as exc:
                raise serializers.ValidationError(
                    exc.message_dict if hasattr(exc, "message_dict") else str(exc)
                ) from exc
        return instance


class BonusLineSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)

    class Meta:
        model = BonusLine
        fields = [
            "id",
            "run",
            "employee",
            "employee_name",
            "employee_code",
            "amount",
            "days",
            "daily_rate",
            "included_cycle",
            "included_at",
        ]
        read_only_fields = ["included_cycle", "included_at"]

    def validate(self, attrs):
        run = attrs.get("run", getattr(self.instance, "run", None))
        if run and run.status != "draft":
            raise serializers.ValidationError("سطور المكافآت تُعدَّل في المسودة فقط.")
        return attrs


class BonusRunSerializer(ValidatedModelSerializer):
    lines = BonusLineSerializer(many=True, read_only=True)
    # مبالغ السطور من الشاشة: سطر لكل موظف بمبلغه، بدل قيمة واحدة للدورة
    # كلها. اختياري — الدورة التي تُرسل قيمة ونطاقًا تُولّد سطورها عند
    # الاعتماد كما كانت، فلا ينكسر أي مسار قديم.
    lines_input = serializers.ListField(child=serializers.DictField(), required=False, write_only=True)
    component_name = serializers.CharField(source="component.name_ar", read_only=True)
    total_amount = serializers.SerializerMethodField()
    # دورة المكافآت لا تُقيَّد في الدفاتر بنفسها: تُسحب في دورة مرتبات، والقيد
    # يُرحَّل معها. الشاشة تحتاج حالة تلك الدورة لتعرض لينك «قيود اليومية»
    # بعد الترحيل فقط (قرار أحمد ٢٧/١٢)، فلا تفتح رابطًا بلا قيود.
    # SerializerMethodField لا CharField(source=...): الحقل المصدر بمصدر متداخل
    # **يُحذف المفتاح** من الـJSON لما تكون الدورة None، فتتوقع الواجهة مفتاحًا
    # موجودًا وتقع. الطريقة ترجّع None صريحة فيبقى شكل الاستجابة ثابتًا.
    payroll_cycle_status = serializers.SerializerMethodField()
    payroll_cycle_period = serializers.SerializerMethodField()
    # «2026-12 — دورة 42»: نفس عنوان الدورة الذي تحمله القسيمة وكشف المرتبات،
    # فيجدها المستخدم بالرقم نفسه في شاشة المرتبات (قرار ٢٧/١٢).
    payroll_cycle_label = serializers.SerializerMethodField()

    class Meta:
        model = BonusRun
        fields = [
            "id",
            "company",
            "title",
            "component",
            "component_name",
            "scope",
            "department",
            "employees",
            "calculation",
            "value",
            "days",
            # حدود المكافأة الاختيارية (قرار أحمد ٢٨/١٢): الشاشة بتبعتها،
            # وبلاها كانت تُهمَل بصمت فيبقى الاعتماد بلا قيد.
            "min_value",
            "min_type",
            "max_value",
            "max_type",
            "status",
            "payroll_cycle",
            "payroll_cycle_status",
            "payroll_cycle_period",
            "payroll_cycle_label",
            "target_period_start",
            "target_period_end",
            "created_by",
            "approved_by",
            "approved_at",
            "total_amount",
            "lines",
            "lines_input",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "payroll_cycle",
            "created_by",
            "approved_by",
            "approved_at",
            "created_at",
        ]

    def _apply_lines(self, run, rows):
        """سطور المكافآت المرسلة من الشاشة: سطر واحد لكل موظف بمبلغه.

        الشاشة ترسل قائمة الموظفين ومبالغهم؛ الموظف المكرر أو المبلغ غير
        الموجب مرفوض برسالة عربية بدل إنشاء سطرين لموظف واحد يُصرف له ضعف
        المكافأة. التعديل على المسودة فقط، كما في شاشة السطور.
        """
        from hr.models import Employee

        if run.status != BonusRun.Status.DRAFT:
            raise serializers.ValidationError({"lines_input": "سطور المكافآت تُعدَّل في المسودة فقط."})
        existing = {line.employee_id: line for line in run.lines.all()}
        seen = set()
        for row in rows:
            try:
                employee_id = int(row.get("employee") or 0)
            except (TypeError, ValueError):
                raise serializers.ValidationError({"lines_input": "سطر بلا موظف صحيح."}) from None
            if not employee_id:
                raise serializers.ValidationError({"lines_input": "سطر بلا موظف صحيح."})
            if employee_id in seen:
                raise serializers.ValidationError({"lines_input": "الموظف مكرر في السطور — سطر واحد لكل موظف."})
            seen.add(employee_id)
            try:
                amount = Decimal(str(row.get("amount") or "0"))
            except (TypeError, ValueError):
                raise serializers.ValidationError({"lines_input": "مبلغ غير صحيح في أحد السطور."}) from None
            if amount <= 0:
                raise serializers.ValidationError({"lines_input": "مبلغ المكافأة يجب أن يكون أكبر من صفر."})
            employee = Employee.objects.filter(company=run.company_id, pk=employee_id).first()
            if employee is None:
                raise serializers.ValidationError({"lines_input": "الموظف لا يتبع نفس الشركة."})
            line = existing.get(employee_id)
            if line is None:
                BonusLine.objects.create(run=run, employee=employee, amount=amount)
            else:
                line.amount = amount
                line.save(update_fields=("amount",))

    def create(self, validated_data):
        rows = validated_data.pop("lines_input", None)
        run = super().create(validated_data)
        if rows:
            self._apply_lines(run, rows)
        return run

    def update(self, instance, validated_data):
        rows = validated_data.pop("lines_input", None)
        run = super().update(instance, validated_data)
        if rows:
            self._apply_lines(run, rows)
        return run

    def get_total_amount(self, obj):
        return str(sum((line.amount for line in obj.lines.all()), Decimal("0")))

    def get_payroll_cycle_status(self, obj):
        """حالة دورة المرتبات التي ضمّت المكافأة، أو None قبل الإدراج."""
        return obj.payroll_cycle.status if obj.payroll_cycle_id else None

    def get_payroll_cycle_period(self, obj):
        """فترة دورة المرتبات التي ضمّت المكافأة، لعرضها في اللينك والتنبيه."""
        cycle = obj.payroll_cycle
        if cycle is None:
            return None
        return f"{cycle.period_start} — {cycle.period_end}"

    def get_payroll_cycle_label(self, obj):
        """عنوان الدورة برقمها — نفس صيغة القسيمة وكشف المرتبات."""
        from .payslips import cycle_label

        if obj.payroll_cycle is None:
            return None
        return cycle_label(obj.payroll_cycle)

    def validate(self, attrs):
        company = self.context.get("company") or getattr(self.instance, "company", None)
        if company:
            for employee in attrs.get("employees", []) or []:
                if employee.company_id != company.id:
                    raise serializers.ValidationError({"employees": "كل الموظفين يجب أن يتبعوا نفس الشركة."})
        if self.instance and self.instance.status != "draft":
            raise serializers.ValidationError("دورة المكافآت لا تُعدَّل بعد اعتمادها.")
        # الفترة المستهدفة بطرفيها معًا: القيد في قاعدة البيانات يرفض الطرف
        # الواحد بـIntegrityError (خطأ 500)، فالرفض هنا 400 برسالة واضحة.
        start = attrs.get("target_period_start", getattr(self.instance, "target_period_start", None))
        end = attrs.get("target_period_end", getattr(self.instance, "target_period_end", None))
        if (start is None) != (end is None):
            raise serializers.ValidationError(
                {"target_period_start": "الفترة المستهدفة تُحدَّد بطرفيها معًا (بداية ونهاية)."}
            )
        if start is not None and end is not None and end < start:
            raise serializers.ValidationError({"target_period_end": "نهاية الفترة المستهدفة قبل بدايتها."})
        return attrs


class BusinessTripSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    days = serializers.IntegerField(read_only=True)
    allowance_total = serializers.SerializerMethodField()
    allowance_total_base = serializers.SerializerMethodField()
    # رقم قيد التسوية: الشاشة كانت بتعرض الحالة بس (قاعدة ٢٧ ديسمبر).
    settlement_journal_number = serializers.SerializerMethodField()

    def get_settlement_journal_number(self, obj):
        entry = obj.settlement_journal_entry
        return entry.number if entry else None

    class Meta:
        model = BusinessTrip
        fields = [
            "id",
            "company",
            "employee",
            "employee_name",
            "destination",
            "purpose",
            "start_date",
            "end_date",
            "days",
            "daily_allowance",
            "currency",
            "currency_code",
            "exchange_rate",
            "allowance_total",
            "allowance_total_base",
            "advance_amount",
            "status",
            "payable_account",
            "expense_account",
            "advance_transaction",
            "settlement_journal_entry",
            "settlement_journal_number",
            "difference_transaction",
            "actual_amount",
            "actual_amount_base",
            "difference_amount",
            "settled_at",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "advance_transaction",
            "settlement_journal_entry",
            "difference_transaction",
            "actual_amount",
            "actual_amount_base",
            "difference_amount",
            "settled_at",
            "created_at",
        ]

    def get_allowance_total(self, obj):
        return str((Decimal(obj.days) * obj.daily_allowance).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def get_allowance_total_base(self, obj):
        return str(
            (Decimal(obj.days) * obj.daily_allowance * obj.exchange_rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )

    def validate(self, attrs):
        if self.instance and self.instance.status not in ("draft",):
            raise serializers.ValidationError("المهمة لا تُعدَّل بعد صرف السلفة أو التسوية.")
        return attrs


class EmployeeFamilyMemberSerializer(PayrollFieldsHiddenMixin, _CompanyEmployeeValidatedSerializer):
    # الرقم القومي لفرادى الأسرة بيانات هوية شخصية: لا يُعرض ولا يُكتب بلا
    # صلاحية مشاهدة المرتبات، مثل رقم الموظف نفسه (قرار مراجعة 18/12).
    PAYROLL_ONLY_FIELDS = ("national_id",)
    PAYROLL_WRITE_FIELDS = ("national_id",)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        self.assert_payroll_writable(attrs, self.instance)
        return attrs

    class Meta:
        model = EmployeeFamilyMember
        fields = [
            "id",
            "employee",
            "full_name",
            "relationship",
            "birth_date",
            "is_dependent",
            "national_id",
            "notes",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class EmployeeInsuranceEventSerializer(PayrollFieldsHiddenMixin, _CompanyEmployeeValidatedSerializer):
    # لقطة أجر التأمين رقم أجر: تُعرض لمشاهدي المرتبات وحدهم.
    PAYROLL_ONLY_FIELDS = ("insurance_wage_snapshot",)

    class Meta:
        model = EmployeeInsuranceEvent
        fields = [
            "id",
            "employee",
            "action",
            "event_date",
            "insurance_wage_snapshot",
            "notes",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["created_by", "created_at"]


class EmployeeBenefitSerializer(_CompanyEmployeeValidatedSerializer):
    class Meta:
        model = EmployeeBenefit
        fields = [
            "id",
            "employee",
            "benefit_type",
            "provider",
            "monthly_cost",
            "employee_share",
            "start_date",
            "end_date",
            "is_active",
            "notes",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class PublicHolidaySerializer(ValidatedModelSerializer):
    """عطلة رسمية: تاريخ · اسم · مدفوعة/لا."""

    class Meta:
        model = PublicHoliday
        fields = ["id", "company", "date", "name_ar", "is_paid", "notes", "is_active"]
        read_only_fields = ["company"]


class HolidayAllowanceLineSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)

    class Meta:
        model = HolidayAllowanceLine
        fields = [
            "id",
            "run",
            "employee",
            "employee_name",
            "employee_code",
            "holiday_days",
            "basic_salary_snapshot",
            "daily_rate",
            "amount",
            "included_cycle",
            "included_at",
        ]
        read_only_fields = ["run", "included_cycle", "included_at"]


class HolidayAllowanceRunSerializer(ValidatedModelSerializer):
    lines = HolidayAllowanceLineSerializer(many=True, read_only=True)
    component_name = serializers.CharField(source="component.name_ar", read_only=True)
    total_amount = serializers.SerializerMethodField()
    payroll_cycle_status = serializers.SerializerMethodField()
    payroll_cycle_label = serializers.SerializerMethodField()

    class Meta:
        model = HolidayAllowanceRun
        fields = [
            "id",
            "company",
            "title",
            "component",
            "component_name",
            "period_start",
            "period_end",
            "status",
            "payroll_cycle",
            "payroll_cycle_status",
            "payroll_cycle_label",
            "created_by",
            "approved_by",
            "approved_at",
            "total_amount",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "payroll_cycle",
            "created_by",
            "approved_by",
            "approved_at",
            "created_at",
        ]

    def get_total_amount(self, obj):
        return str(sum((line.amount for line in obj.lines.all()), Decimal("0")))

    def get_payroll_cycle_status(self, obj):
        return obj.payroll_cycle.status if obj.payroll_cycle_id else None

    def get_payroll_cycle_label(self, obj):
        from .payslips import cycle_label

        if obj.payroll_cycle is None:
            return None
        return cycle_label(obj.payroll_cycle)
