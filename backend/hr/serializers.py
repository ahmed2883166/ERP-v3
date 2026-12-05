"""مسلسلات الموارد البشرية — مع تحقق نموذج كامل (full_clean) لكل كتابة،
فتتحول أخطاء النماذج إلى 400 واضحة بدل 500."""

from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from .models import (
    AttendanceRecord,
    Department,
    Employee,
    EmployeeBonus,
    EmployeeComponent,
    EmployeeContract,
    EmployeeDisciplinary,
    EmployeeLoan,
    EmployeeSalaryHistory,
    JobGrade,
    JobPosition,
    LeavePolicy,
    LeaveRequest,
    LoanInstallment,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollPosting,
    PayrollResult,
    PayrollResultLine,
    PayrollRuleSet,
    TaxTable,
    TaxTableVersion,
)


class ValidatedModelSerializer(serializers.ModelSerializer):
    """ModelSerializer يستدعي full_clean() قبل الحفظ — تحقق النموذج
    (بما فيه القيود الفريدة) يصل للعميل كـ 400."""

    def create(self, validated_data):
        instance = self.Meta.model(**validated_data)
        instance.full_clean()
        return super().create(validated_data)

    def update(self, instance, validated_data):
        for attr, value in validated_data.items():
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


class EmployeeSerializer(ValidatedModelSerializer):
    department_name = serializers.CharField(source="department.name_ar", read_only=True)
    position_name = serializers.CharField(source="position.name_ar", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Employee
        fields = [
            "id",
            "company",
            "user",
            "code",
            "full_name_ar",
            "full_name_en",
            "birth_date",
            "national_id",
            "is_insured",
            "insurance_wage",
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
            "position",
            "position_name",
            "manager",
            "contract_type",
            "hire_date",
            "contract_end_date",
            "termination_date",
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


class EmployeeContractSerializer(ValidatedModelSerializer):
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


class EmployeeSalaryHistorySerializer(serializers.ModelSerializer):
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
    class Meta:
        model = PayrollComponent
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "kind",
            "method",
            "default_value",
            "affects_taxable_base",
            "affects_insurance_base",
            "pay_during_unpaid_leave",
            "is_active",
            "expense_account",
            "payable_account",
        ]
        read_only_fields = ["company"]


class EmployeeComponentSerializer(ValidatedModelSerializer):
    component_name = serializers.CharField(source="component.name_ar", read_only=True)

    class Meta:
        model = EmployeeComponent
        fields = [
            "id",
            "employee",
            "component",
            "component_name",
            "value",
            "effective_from",
            "effective_to",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class AttendanceSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)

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
        ]


class LeaveRequestSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)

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
            "created_at",
        ]
        read_only_fields = ["status", "approved_by", "approved_at", "created_at"]


class LoanInstallmentSerializer(serializers.ModelSerializer):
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
        ]
        read_only_fields = ["paid_amount", "paid_date", "status", "payroll_cycle"]


class EmployeeLoanSerializer(ValidatedModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    installments = LoanInstallmentSerializer(many=True, read_only=True)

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
            "notes",
            "installments",
        ]
        read_only_fields = [
            "company",
            "disbursement_transaction",
            "disbursed_at",
            "disbursed_by",
            "outstanding_balance",
            "status",
        ]

    def create(self, validated_data):
        validated_data["outstanding_balance"] = validated_data["principal"]
        return super().create(validated_data)


class TaxTableSerializer(serializers.ModelSerializer):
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
        return attrs


class PayrollRuleSetSerializer(ValidatedModelSerializer):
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
        ]
        read_only_fields = ["company", "created_at"]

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
            numeric(divisor, "monthly_daily_divisor", minimum=Decimal("0.0001"))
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


class PayrollResultLineSerializer(serializers.ModelSerializer):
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


class PayrollResultSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    employee_code = serializers.CharField(source="employee.code", read_only=True)
    lines = PayrollResultLineSerializer(many=True, read_only=True)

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
            "lines",
        ]


class PayrollPostingSerializer(serializers.ModelSerializer):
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
        if rule_set and company and rule_set.company_id != company.pk:
            raise serializers.ValidationError(
                {
                    "rule_set": "مجموعة القواعد يجب أن تتبع نفس الشركة.",
                }
            )
        return attrs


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


class LeavePolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = LeavePolicy
        fields = ["id", "company", "annual_days", "sick_days", "emergency_days"]
        read_only_fields = ["company"]


class EmployeeBonusSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeBonus
        # الشركة عبر الموظف — لا حقل company في النموذج.
        fields = ["id", "employee", "bonus_date", "amount", "reason", "created_by", "created_at"]
        read_only_fields = ["created_by", "created_at"]

    def validate(self, attrs):
        company = self.context.get("company")
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        if company and employee and employee.company_id != company.id:
            raise serializers.ValidationError("الموظف يجب أن يتبع نفس الشركة.")
        return attrs


class EmployeeDisciplinarySerializer(serializers.ModelSerializer):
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

    def validate(self, attrs):
        company = self.context.get("company")
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        if company and employee and employee.company_id != company.id:
            raise serializers.ValidationError("الموظف يجب أن يتبع نفس الشركة.")
        return attrs
