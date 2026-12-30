"""واجهات الموارد البشرية — كل ViewSet مقيد بشركة المستخدم وصلاحيات HR."""

import functools
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.history import DocumentHistoryMixin
from audit.services import audit_values, log_action, log_model_change
from core.country_features import CountryFeatureError, assert_item_country
from core.confirmations import coerce_confirm_flag
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_from_request,
    can_view_all_branches,
    company_from_request,
    fill_branch,
)
from permissions.permissions import ModulePermission
from permissions.services import user_has_permission_in_request

from .audit_trail import HrAuditMixin, hr_audit_fields
from .models import (
    AttendanceRecord,
    BonusLine,
    BonusRun,
    BusinessTrip,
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
    HolidayAllowanceRun,
    InsuranceAuthority,
    InsuranceSettlement,
    JobGrade,
    JobPosition,
    LeaveRequest,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollRuleSet,
    PublicHoliday,
    RecruitmentCandidate,
    RecruitmentInterview,
    RecruitmentOffer,
    RecruitmentRequest,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
    TaxTable,
    TaxTableVersion,
)
from .payslips import (
    mask_account,
    BANK_FILE_STATUSES,
    bank_csv,
    bank_transfer_rows,
    bank_workbook,
    bonus_run_sheet,
    payslips_payload,
    salary_increase_workbook,
)
from .serializers import (
    AttendanceSerializer,
    BonusLineSerializer,
    BonusRunSerializer,
    BusinessTripSerializer,
    DeductionRuleSerializer,
    DepartmentSerializer,
    EmployeeBenefitSerializer,
    EmployeeBonusSerializer,
    EmployeeComponentSerializer,
    EmployeeContractSerializer,
    EmployeeDisciplinarySerializer,
    EmployeeFamilyMemberSerializer,
    EmployeeInsuranceEventSerializer,
    EmployeeLoanSerializer,
    EmployeeSalaryHistorySerializer,
    EmployeeSerializer,
    EndOfServiceSettlementSerializer,
    HolidayAllowanceRunSerializer,
    InsuranceAuthoritySerializer,
    InsuranceSettlementSerializer,
    JobGradeSerializer,
    JobPositionSerializer,
    LeavePolicySerializer,
    LeaveRequestSerializer,
    LoanRepaymentSerializer,
    PayrollComponentSerializer,
    PayrollCycleSerializer,
    PayrollLiabilitySettlementSerializer,
    PayrollRuleSetSerializer,
    PublicHolidaySerializer,
    RecruitmentCandidateSerializer,
    RecruitmentInterviewSerializer,
    RecruitmentOfferSerializer,
    RecruitmentRequestSerializer,
    SalaryIncreaseDecisionSerializer,
    SalaryIncreasePreviewSerializer,
    TaxTableSerializer,
    TaxTableVersionSerializer,
)
from countries.services import contract_types_for_country, insurance_uses_live_pack
from .insurance_settlement import (
    cancel_insurance_settlement,
    cancel_insurance_settlement_payment,
    create_insurance_settlement,
    insurance_settlement_dues,
    pay_insurance_settlement,
    preview_insurance_settlement,
)
from .services import (
    apply_salary_increase,
    approve_bonus_run,
    approve_cycle,
    approve_holiday_allowance_run,
    approve_salary_increase,
    assign_default_components,
    auto_assign_components,
    available_liability_balance,
    calculate_payroll_cycle,
    cancel_loan_disbursement,
    change_employee_salary,
    change_installment_amount,
    company_needs_component_sync,
    component_is_statutory,
    create_eos_settlement,
    create_recruitment_offer,
    decide_recruitment_offer,
    disburse_loan,
    due_leave_provision,
    employee_annual_ledger,
    end_of_service_amount,
    eos_provision_target,
    evaluate_interview,
    freeze_loan,
    insurance_wage_gap,
    leave_balance,
    leave_policy_for,
    pay_eos_settlement,
    pay_payroll_cycle,
    pay_trip_advance,
    payroll_cycle_due,
    payroll_cycle_paid_total,
    payroll_cycle_remaining,
    payroll_debt_aging,
    payroll_entity_dues,
    post_eos_provision,
    post_eos_settlement,
    post_leave_provision,
    post_payroll_cycle,
    posted_eos_provision,
    preview_eos_settlement,
    preview_payroll_cycle,
    preview_salary_increase,
    record_insurance_event,
    record_loan_repayment,
    rehire_employee,
    reject_candidate,
    release_bonus_run,
    release_holiday_allowance_run,
    reverse_business_trip,
    reverse_eos_settlement,
    reverse_liability_settlement,
    reverse_loan_repayment,
    reverse_payroll_payment,
    reverse_payroll_posting,
    schedule_interview,
    send_cycle_to_review,
    set_installment_override,
    settle_business_trip,
    settle_entity_liability,
    settle_payroll_liability,
    settle_trip_difference,
    sync_company_employee_components,
    sync_insurance_assignments_on_flag_change,
    transition_recruitment_request,
    unfreeze_loan,
)
from core.clock import today as clock_today

HR_READ = ("hr", "view")
# شاشة المرتبات صلاحية مستقلة عن بقية الموارد البشرية (قرار 16/12):
# من يملك hr:view وحده لا يرى المرتبات، ومن يملك مشاهدة المرتبات لا يفتح النسخ.
HR_PAYROLL_READ = ("hr", "view_payroll")

# حقول تُسجَّل في سجل التدقيق عند تغييرها — قيم قديمة ← جديدة، والفاعل
# والوقت من الحدث نفسه. كل نوع له نوع مستند مستقل ليُقرأ السجل وحده.
_PAYROLL_CYCLE_AUDIT_FIELDS = ("period_start", "period_end", "payment_date", "status", "rule_set")
_ATTENDANCE_AUDIT_FIELDS = (
    "employee",
    "work_date",
    "status",
    "worked_hours",
    "overtime_hours",
    "friday_worked",
    "late_minutes",
    "notes",
    "manual_override",
)
_LEAVE_AUDIT_FIELDS = ("employee", "kind", "start_date", "end_date", "days", "reason", "status")


def _payroll_cycle_label(cycle) -> str:
    return f"دورة مرتبات {cycle.period_start} — {cycle.period_end}"


def _attendance_label(record) -> str:
    return f"{record.employee.code} — {record.work_date}"


def _leave_label(leave) -> str:
    return f"{leave.employee.code} — إجازة {leave.start_date} إلى {leave.end_date}"


def _optional_date(value, label):
    """تاريخ اختياري من الحمولة — None يعني «اترك الافتراضي»."""
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise DRFValidationError(f"{label} غير صحيح (YYYY-MM-DD).") from exc


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


def _assert_company_document_in_branch(viewset, attrs, *, document):
    """مستند على مستوى الشركة (دورة مكافآت/قرار زيادة): مستخدم محدود
    بفرع لا ينشئه ولا يعدّله بنطاق يمس فروعًا أخرى.

    النطاق «كل الموظفين» قرار شركة كاملة (branch:all)، وإدارة أو قائمة
    من فرع آخر مرفوضة. مدير الشركة يمر كما هو (الترويسة تُضيّق الرؤية
    لا السلطة).
    """
    if can_view_all_branches(viewset.request.user, viewset.get_company()):
        return
    branch = branch_from_request(viewset.request)
    if branch is None:
        return
    scope = attrs.get("scope")
    if scope == "all":
        raise DRFValidationError(
            {"scope": f"{document} بنطاق «كل الموظفين» تخص الشركة كلها؛ أنشئها بنطاق إدارة أو قائمة داخل فرعك."}
        )
    department = attrs.get("department")
    if department is not None and department.branch_id != branch.pk:
        raise DRFValidationError({"department": "الإدارة خارج نطاق فرعك (أو إدارة مركزية تخص الشركة كلها)."})
    for employee in attrs.get("employees") or []:
        if employee.branch_id != branch.pk:
            raise DRFValidationError({"employees": "القائمة تضم موظفًا من فرع آخر خارج نطاقك."})


def _document_branch(request, company):
    """الفرع الذي يُقيَّد به مستند شركة (مكافآت/زيادة): فرع المستخدم
    المحدود وحده؛ صاحب branch:all يعمل على الشركة كلها."""
    if can_view_all_branches(getattr(request, "user", None), company):
        return None
    return branch_from_request(request)


def _assert_branch_path(viewset, obj, path, *, label):
    """حارس فرع على كائن مرتبط: مستخدم محدود بفرع لا يكتب على مستند
    يخص فرعًا آخر، ولا على مستند بلا فرع (مستوى الشركة) — يبقى هذا
    لمدير الشركة أو حامل صلاحية كل الفروع. ترويسة الفرع تُضيّق
    الرؤية لا السلطة، فصاحب branch:all يمر هنا دائمًا."""
    branch = _document_branch(viewset.request, viewset.get_company())
    if branch is None:
        return
    value = obj
    for part in path.split("__"):
        value = getattr(value, part, None)
        if value is None:
            raise DRFValidationError(
                {"detail": f"{label} بلا فرع (مستوى الشركة)؛ يتولاه مدير الشركة أو حامل صلاحية كل الفروع."}
            )
    if value != branch:
        raise DRFValidationError({"detail": f"{label} خارج نطاق فرعك."})


class _EmployeeRecordBranchMixin(BranchScopedMixin):
    """سجل يتبع موظفًا: يُصفّى ويُكتب داخل فرع الموظف.

    الفرع من الموظف نفسه (employee__branch) لأن سجلاته التابعة (عقد،
    راتب، مكوّن، حضور، إجازة، سلفة، مكافأة، جزاء، نهاية خدمة، مهمة،
    أسرة/تأمين/مزايا) بلا حقل فرع خاص بها. الفرع النشط None («كل
    الفروع» لمدير الشركة/branch:all) يمر كما في بقية التطبيقات،
    ومستخدم محدود بفرع لا يقرأ ولا يكتب سجل موظف في فرع آخر.
    """

    branch_field = "employee__branch"
    # L-013: سجلات الموظف التابعة (عقد، راتب، مكوّن، حضور، إجازة...) تتبع
    # فرع الموظف نفسه — فلا تظهر لمستخدم مقيّد بفرع لموظف في فرع آخر.
    # وهذا يشمل الصف بلا فرع لو وُجد: بيانات فرد ليست مستندًا، فلا تنطبق
    # عليها قاعدة «الصف بلا فرع يظهر في كل الفروع». (Employee.branch
    # إلزامي اليوم، فالعلم حزام أمان.)
    branch_scope_include_null = False

    def assert_employee_in_branch(self, employee):
        """كتابة سجل على موظف فرع آخر مرفوضة لمستخدم محدود بفرع.

        ترويسة الفرع تُضيّق ما تراه، لا ما تملكه: صاحب branch:all يكتب
        في أي فرع ولو كان له فرع نشط — كـ fill_branch تمامًا.
        """
        if employee is None or can_view_all_branches(self.request.user, self.get_company()):
            return
        branch = self.get_active_branch()
        if branch is not None and employee.branch_id != branch.pk:
            raise DRFValidationError({"employee": "الموظف تابع لفرع آخر خارج نطاقك."})

    def perform_create(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee", serializer.instance.employee))
        super().perform_update(serializer)


def assert_company_wide_hr_config(viewset, verb, what):
    """حارس بيانات HR على مستوى الشركة: مستخدم مقيّد بفرع لا يكتبها.

    الدرجات والوظائف وقواعد المرتبات ودوراتها وإدارات الهيكل بيانات شركة
    واحدة: تعديلها من مستخدم فرعي (دوره مسند على فرع) يغيّر رواتب/تأمينات
    كل الفروع وهو لا يراها أصلًا. القراءة تبقى كما هي، والكتابة لصاحب
    صلاحية كل الفروع (نفس قاعدة دورة المرتبات: can_view_all_branches).
    """
    company = viewset.get_company() if hasattr(viewset, "get_company") else None
    user = getattr(viewset.request, "user", None)
    if not can_view_all_branches(user, company):
        raise PermissionDenied(f"{verb} {what} يحتاج صلاحية كل الفروع — البيانات على مستوى الشركة لا الفرع.")


class DepartmentViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "department"
    audit_fields = hr_audit_fields(Department)
    audit_label_field = "name"
    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_destroy(self, instance):
        """حذف إدارة مركزية (بلا فرع) يحتاج صلاحية كل الفروع، كتعديلها."""
        if instance.branch_id is None:
            assert_company_wide_hr_config(self, "حذف", "إدارة على مستوى الشركة")
        super().perform_destroy(instance)

    def perform_update(self, serializer):
        """لا نقل إدارة إلى فرع آخر ولا ربطها بإدارة فرع آخر لمستخدم فرعي.

        الإدارة تظهر في فرعها وحده؛ نقلها يعني إخراجها من نطاق من أنشأها
        وإدخالها في هيكل فرع لا يملكه. صاحب كل الفروع ينقل كما يشاء.
        وإدارة بلا فرع (هيكل الشركة كلها) لا تُعدَّل ولا تُعطَّل إلا بصلاحية
        كل الفروع — نفس قاعدة الدرجات والوظائف وقواعد المرتبات.
        """
        company = self.get_company()
        if not can_view_all_branches(self.request.user, company):
            new_branch = serializer.validated_data.get("branch", serializer.instance.branch)
            if serializer.instance.branch_id is None or new_branch is None:
                assert_company_wide_hr_config(self, "تعديل", "إدارة على مستوى الشركة")
            new_branch = serializer.validated_data.get("branch")
            if new_branch is not None and new_branch.pk != serializer.instance.branch_id:
                raise PermissionDenied("نقل إدارة إلى فرع آخر يحتاج صلاحية كل الفروع.")
            new_parent = serializer.validated_data.get("parent")
            if (
                new_parent is not None
                and new_parent.branch_id is not None
                and new_parent.branch_id != serializer.instance.branch_id
            ):
                raise PermissionDenied("ربط إدارة بإدارة فرع آخر يحتاج صلاحية كل الفروع.")
        super().perform_update(serializer)


class JobGradeViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "job_grade"
    audit_fields = hr_audit_fields(JobGrade)
    audit_label_field = "name"
    queryset = JobGrade.objects.all()
    serializer_class = JobGradeSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def perform_create(self, serializer):
        assert_company_wide_hr_config(self, "إضافة", "درجة وظيفية")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        assert_company_wide_hr_config(self, "تعديل", "درجة وظيفية")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_company_wide_hr_config(self, "حذف", "درجة وظيفية")
        super().perform_destroy(instance)


class JobPositionViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "job_position"
    audit_fields = hr_audit_fields(JobPosition)
    audit_label_field = "name"
    queryset = JobPosition.objects.all()
    serializer_class = JobPositionSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def perform_create(self, serializer):
        assert_company_wide_hr_config(self, "إضافة", "وظيفة")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        assert_company_wide_hr_config(self, "تعديل", "وظيفة")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_company_wide_hr_config(self, "حذف", "وظيفة")
        super().perform_destroy(instance)


# أسباب منع حذف الموظف: الرسالة تقول السبب وعدده، لا «لا يمكن الحذف» فقط.
# المفاتيح أسماء الموديلات؛ ما ليس فيها يُسمّى بـ verbose_name من الموديل.
_EMPLOYEE_DELETE_BLOCKERS = {
    "PayrollResult": "دورة مرتبات محسوبة",
    "EmployeeLoan": "سلفة",
    "LoanInstallment": "قسط سلفة",
    "LoanRepayment": "سداد سلفة",
    "EmployeeDisciplinary": "جزاء",
    "EmployeeBonus": "مكافأة",
    "BonusLine": "سطر دورة مكافآت",
    "EmployeeSalaryHistory": "تغيير راتب/علاوة",
    "SalaryIncreaseLine": "سطر قرار زيادة",
    "SalaryIncreaseSkip": "استبعاد من قرار زيادة",
    "EmployeeContract": "عقد",
    "AttendanceRecord": "سجل حضور",
    "LeaveRequest": "طلب إجازة",
    "EmployeeInsuranceEvent": "حدث تأميني",
    "EndOfServiceSettlement": "تسوية نهاية خدمة",
    "BusinessTrip": "مهمة عمل",
    "EmployeeFamilyMember": "فرد أسرة",
    "EmployeeBenefit": "ميزة",
    "RecruitmentCandidate": "ملف توظيف",
    "RecruitmentOffer": "عرض توظيف",
    "AssetMovement": "حركة أصل",
    "Custody": "عهدة",
    "Employee": "سجل إعادة تعيين",
}


def _employee_delete_blocked_message(employee_label, exc):
    """رسالة رفض حذف الموظف: كل مانع باسمه وعدده.

    تجميع بـ `ProtectedError.protected_objects` يعني أن أي ارتباط جديد
    في أي موديول يُحسب تلقائيًا بدل أن يُنسى من قائمة يدوية.
    """
    counts = {}
    representative = {}
    for obj in exc.protected_objects:
        name = type(obj).__name__
        counts[name] = counts.get(name, 0) + 1
        representative.setdefault(name, obj)
    reasons = []
    for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        label = _EMPLOYEE_DELETE_BLOCKERS.get(name) or str(representative[name]._meta.verbose_name)
        reasons.append(f"{label} ({count})")
    return (
        f"لا يمكن حذف الموظف {employee_label}: له تعامل مسجّل — "
        + "، ".join(reasons)
        + ". الحذف مسموح للموظف بلا أي تعامل فقط؛ ومن عليه أثر استخدم «إنهاء الخدمة» أو الإيقاف بدل الحذف."
    )


class EmployeeViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "employee"
    audit_fields = hr_audit_fields(Employee)

    def audit_label(self, instance):
        """الاسم والكود في سجل التدقيق — مقطوعًا على حد العمود (١٢٠)."""
        return f"{instance.full_name_ar} ({instance.code})"[:120]

    # L-013: عزل فرع ملف الموظف. `Employee.branch` إلزامي اليوم (NOT NULL)
    # فلا يوجد موظف بلا فرع؛ لكن القاعدة العامة `branch_scope_q` تعرض الصف
    # بلا فرع في كل الفروع، فلو صار الفرع اختياريًا يومًا ما يعود راتب
    # الموظف وسجله يظهران لكل مستخدم موارد بشرية في أي فرع. هنا صفوف
    # الفرع النشط وحدها، ومن لا فرع له يبقى لصاحب «كل الفروع».
    branch_scope_include_null = False
    queryset = Employee.objects.select_related("branch", "department", "position", "currency").all()
    serializer_class = EmployeeSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "edit"),
        "change_salary": ("hr", "edit"),
        "rehire": ("hr", "create"),
        # رصيد الإجازات بالأيام بيانات موارد بشرية؛ أما مكافأة نهاية الخدمة
        # والكشف السنوي فأرقام مالية مشتقة من الراتب — صلاحية مشاهدة المرتبات
        # (بند 18/12 LM-003).
        "leave_balance": HR_READ,
        # ورقة دورة الحياة تحمل الأساسي والأجر التأميني: صلاحية المرتبات.
        "lifecycle_print": HR_PAYROLL_READ,
        "end_of_service": HR_PAYROLL_READ,
        "annual_ledger": HR_PAYROLL_READ,
        "payroll_debt_aging": HR_PAYROLL_READ,
        # ترحيل مخصص الإجازات حركة مالية: صلاحية الترحيل لا العرض.
        "leave_provision": ("hr", "post"),
        "eos_provision": ("hr", "post"),
        "export": HR_READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        status_param = self.request.query_params.get("status")
        if status_param:
            # بعض السجلات القديمة محفوظة بحروف كبيرة ("ACTIVE")؛ المقارنة
            # غير حساسة للحالة حتى يعمل الفلتر مع كل الصفوف.
            qs = qs.filter(status__iexact=status_param)
        qs = self.apply_branch_filter(qs)
        # بند ٥١ (طبي): تبويب «الأطباء» في شاشة الموظفين — نفس السجلات
        # بنفس الصلاحيات، مفلترة بعلامة الطبيب لا بجدول منفصل.
        doctors_param = (self.request.query_params.get("is_doctor") or "").strip().lower()
        if doctors_param in ("1", "true", "yes"):
            qs = qs.filter(is_doctor=True)
        elif doctors_param in ("0", "false", "no"):
            qs = qs.filter(is_doctor=False)
        search = self.request.query_params.get("search")
        if search:
            term = search.strip()
            matches = (
                Q(code__icontains=term)
                | Q(full_name_ar__icontains=term)
                | Q(full_name_en__icontains=term)
                | Q(phone__icontains=term)
            )
            # الرقم القومي مشفَّر عند التخزين (Fernet — core/fields.py):
            # icontains على العمود يقارن النص المشفر فيرجع صفرًا دائمًا، وكان
            # البديل فك تشفير كل صفوف الشركة في كل بحث. الآن مطابقة تامة على
            # بصمة الرقم (national_id_bidx) — صفر فك تشفير في البحث.
            if any(char.isdigit() for char in term):
                from core.fields import blind_index

                matches |= Q(national_id_bidx=blind_index(term))
            qs = qs.filter(matches)
        return qs

    def list(self, request, *args, **kwargs):
        """فتح قائمة الموظفين يزامن إسنادات بنود المرتبات الناقصة.

        كل بند نشط ينزل على كل الموظفين تلقائيًا (قرار أحمد ٢٦/١٢)، فالموظف
        الموجود قبل إنشاء بند أو اللي أُضيف من استيراد كان يفضل بلا البند
        حتّى يُسند يدويًا. الفحص رخيص: بعد أول مزامنة كل موظف له صف لكل
        بند، فلا كتابة في الطلبات التالية.
        """
        company = self.get_company()
        if company is not None and company_needs_component_sync(company):
            sync_company_employee_components(company, actor=request.user)
        return super().list(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """تصدير قائمة الموظفين (بنفس البحث وفلتر الحالة) إلى ملف Excel.

        الملف يُبنى من نفس استعلام القائمة، فيحترم صلاحية القراءة ونطاق
        الفرع والبحث تمامًا كما تعرضه الشاشة — لا أرقام محسوبة هنا.
        """
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
        from openpyxl.utils import get_column_letter

        queryset = self.get_queryset().order_by("code")
        # عمود الراتب يخص مشاهدي المرتبات وحدهم (بند 18/12 LM-003): تصدير
        # قائمة الموظفين يبقى متاحًا بصلاحية العرض، بلا أرقام أجور.
        include_salary = user_has_permission_in_request(request, self.get_company(), "hr", "view_payroll")
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "الموظفون"
        sheet.sheet_view.rightToLeft = True
        headers = ["الكود", "الاسم", "الإدارة", "المسمى الوظيفي", "الفرع", "تاريخ التعيين"]
        if include_salary:
            headers.append("الراتب الأساسي")
        headers.append("الحالة")
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        from core.excel import neutralise_formula_cells

        status_labels = {value: label for value, label in Employee.Status.choices}
        exported = 0
        for employee in queryset:
            row = [
                employee.code,
                employee.full_name_ar,
                employee.department.name_ar if employee.department_id else "—",
                employee.position.name_ar if employee.position_id else "—",
                employee.branch.name if employee.branch_id else "—",
                employee.hire_date.isoformat() if employee.hire_date else "—",
            ]
            if include_salary:
                row.append(float(employee.basic_salary or 0))
            row.append(status_labels.get((employee.status or "").lower(), employee.status or "—"))
            sheet.append(row)
            # أسماء الموظفين والأكواد بيانات مستخدم: خلية تبدأ بـ«=» أو «+»
            # تُثبَّت نصًا حتى لا تُنفَّذ كصيغة عند فتح الملف.
            neutralise_formula_cells(sheet[sheet.max_row])
            exported += 1
        widths = [14, 34, 22, 24, 20, 14]
        if include_salary:
            widths.append(16)
        widths.append(14)
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        if include_salary:
            for row in sheet.iter_rows(min_row=2, min_col=7, max_col=7):
                for cell in row:
                    cell.number_format = "#,##0.00"
        buffer = io.BytesIO()
        # تصدير الموظفين يحمل رواتبهم: حدث تدقيق واحد للطلب كله (من نزّل،
        # ومتى، وكام صفًا، وفي أي نطاق) — مثل تصدير import_export وملف البنك.
        log_action(
            user=request.user,
            company=self.get_company(),
            action="export",
            resource_type="employee_export",
            label=f"تصدير {queryset.count()} موظفًا إلى Excel",
            branch=self.get_active_branch(),
            details={
                "rows": queryset.count(),
                "search": request.query_params.get("search", ""),
                "status": request.query_params.get("status", ""),
                # هل حمل الملف عمود الراتب؟ يُسجَّل في الحدث حتى يُعرف من
                # نزّل رواتب الموظفين لا مجرد من نزّل قائمة أسماء.
                "includes_salary": include_salary,
            },
        )
        workbook.save(buffer)
        response = HttpResponse(
            buffer.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="employees-{clock_today().isoformat()}.xlsx"'
        return response

    def perform_create(self, serializer):
        # فرع الإنشاء: فرع المستخدم، ورفض فرع آخر لمستخدم محدود بفرع.
        fill_branch(serializer, self)
        company = self.get_company()
        if company is not None and "company" in serializer.fields:
            employee = serializer.save(company=company)
        else:
            employee = serializer.save()
        # العناصر القانونية تُسند تلقائيًا للموظف الجديد، ثم كل بنود المرتبات
        # النشطة (قرار أحمد ٢٦/١٢): البند ينزل على الكل، واللي مش خاضع له
        # يوقفه من عنده هو وحده.
        assign_default_components(employee)
        auto_assign_components(employee, actor=self.request.user)
        self.log_audit("create", employee)

    def perform_update(self, serializer):
        # علامة «خاضع للتأمينات» تُقارن بقيمتها **قبل** الحفظ: تغييرها هو
        # الحدث الذي يسند حصتي التأمين أو يوقفهما (sync_insurance_...).
        was_insured = serializer.instance.is_insured
        was_insurance_wage = serializer.instance.insurance_wage
        before = audit_values(serializer.instance, self.audit_fields)
        branch = self.get_active_branch()
        new_branch = serializer.validated_data.get("branch")
        if (
            branch is not None
            and new_branch is not None
            and new_branch.pk != branch.pk
            and not can_view_all_branches(self.request.user, self.get_company())
        ):
            raise DRFValidationError({"branch": "لا يمكن نقل الموظف إلى فرع آخر خارج نطاقك."})
        # الحفظ والحدث التأميني ومزامنة الحصص معاملة واحدة: قبل كده كان
        # الحفظ يقع أولًا، فلو رفع أي منهما خطأ كان الموظف محفوظًا بأجر
        # جديد وبلا حدث ولا حصص، والـAPI يرجّع خطأ للمستخدم — حالة نصفية
        # لا تُصلح من الشاشة.
        try:
            with transaction.atomic():
                employee = serializer.save()
                self.log_audit("update", employee, before=before)
                # تغيير العلامة يسند حصتي التأمين أو يوقفهما بآخر يوم في شهر
                # التغيير (idempotent، وبلا أثر رجعي).
                sync_insurance_assignments_on_flag_change(employee, was_insured=was_insured, actor=self.request.user)
                # الأجر التأميني و«مؤمّن عليه» يُدخلان يدويًا من كارت الموظف
                # (قرار أحمد ٢٦/١٢)، فتعديلهما يسجّل حدثًا تأمينيًا مؤرخًا
                # تلقائيًا — بلا خطوة إضافية على المستخدم. ده مصدر تقرير
                # دورة الحياة، وبه يتقسم الشهر عند منتصفه.
                self._record_manual_insurance_change(employee, was_insured=was_insured, was_wage=was_insurance_wage)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc

    def destroy(self, request, *args, **kwargs):
        """حذف الموظف — مسموح فقط لمن لا تعامل له.

        صفوف بنود المرتبات (`compensation_items`) مشتقة من تعريف البنود
        وتُسند تلقائيًا لكل موظف (قرار ٢٦/١٢)، فليست تعاملًا: تُحذف معه.
        أي ارتباط آخر — دورة مرتبات، سلفة، جزاء، علاوة، عقد، حضور، إجازة،
        حدث تأميني، مكافأة، تسوية نهاية خدمة، مهمة عمل، عهدة، حركة أصل… —
        يمنع الحذف ويُسمّى في الرسالة بعدده. الموظف الذي عليه أثر يُمشى
        بمسار «إنهاء الخدمة» أو الإيقاف، لا الحذف.
        """
        employee = self.get_object()
        label = f"{employee.full_name_ar} ({employee.code})"
        try:
            with transaction.atomic():
                # المشتق أولًا: بلا هذا السطر كل موظف جديد يُمنع من الحذف
                # لأن الإسناد التلقائي ينشئ له صفوف بنود فور إنشائه.
                employee.compensation_items.all().delete()
                # الحذف نفسه يسجّل حدث التدقيق قبل التنفيذ (HrAuditMixin).
                self.perform_destroy(employee)
        except ProtectedError as exc:
            raise DRFValidationError({"detail": _employee_delete_blocked_message(label, exc)}) from exc
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _record_manual_insurance_change(self, employee, *, was_insured, was_wage):
        """حدث تأميني واحد لكل حفظ يغيّر الأجر أو العلامة — وصفر بلا تغيير.

        `record_insurance_event` يقرأ «الأجر السابق» من ملف الموظف ثم يقلب
        الحقول بنفسه؛ والحفظ هنا وقع بالفعل، فبلا إرجاع القيم لقبلها تطلع
        اللقطة السابقة مساوية للجديدة. لذلك نُرجع الحقلين أولًا في نفس
        المعاملة ثم نسلّم للخدمة، فلا كتابة مزدوجة ولا لقطة خاطئة.
        """
        from .models import Employee as EmployeeModel
        from .models import EmployeeInsuranceEvent
        from .services import record_insurance_event

        insured_now = bool(employee.is_insured)
        wage_now = employee.insurance_wage
        flag_changed = bool(was_insured) != insured_now
        # أول أجر تأميني على موظف مؤمَّن (كان None ثم صار رقمًا) تغيير فعلي
        # لازم يتسجّل كحدث مؤرخ، وإلا قرأ حساب الشرائح الأجر الحالي على
        # شهور سابقة وطبّق أثرًا رجعيًا على فترات مقفولة.
        wage_changed = (was_wage or 0) != (wage_now or 0)
        if not flag_changed and not wage_changed:
            return None
        if not flag_changed and not insured_now:
            # غير مؤمّن وتعديل أجر تأميني بلا تغيير في العلامة: مفيش حدث.
            # حدث WAGE_CHANGE في الخدمة بيفتح التأمين (is_insured=True)،
            # فتمريره هنا كان بيسجّل اشتراكًا صامتًا ويبدأ خصم تأمينات في
            # المرتب من غير ما المستخدم يلمس علامة «مؤمّن عليه».
            return None
        if flag_changed:
            action = EmployeeInsuranceEvent.Action.ENROLL if insured_now else EmployeeInsuranceEvent.Action.TERMINATE
        else:
            action = EmployeeInsuranceEvent.Action.WAGE_CHANGE
        with transaction.atomic():
            EmployeeModel.objects.filter(pk=employee.pk).update(insurance_wage=was_wage, is_insured=was_insured)
            employee.refresh_from_db(fields=["insurance_wage", "is_insured"])
            event = record_insurance_event(
                employee,
                action=action,
                event_date=clock_today(),
                insurance_wage=wage_now,
                notes="من تعديل كارت الموظف",
                actor=self.request.user,
            )
            # إنهاء الاشتراك لا يقلب الأجر في الخدمة: نُبقي الأجر الذي كتبه
            # المستخدم كما هو، فالحدث لقطة والسجل هو اللي يقلب الحالة.
            if action == EmployeeInsuranceEvent.Action.TERMINATE and employee.insurance_wage != wage_now:
                EmployeeModel.objects.filter(pk=employee.pk).update(insurance_wage=wage_now)
                employee.insurance_wage = wage_now
        return event

    @action(detail=True, methods=["get"], url_path="lifecycle-print")
    def lifecycle_print(self, request, pk=None):
        """ورقة دورة حياة الموظف للطباعة/الحفظ PDF.

        نفس ورقة الطباعة الموحّدة (A4 · RTL · أرقام مصفوفة)، والأرقام من
        السجلات المؤرخة لا من الحالة الحالية. الصلاحية `hr:view_payroll`،
        ونطاق الفرع محترم عبر `get_object` (الكويريسيت مفلتر بالفرع).
        """
        from .lifecycle import employee_lifecycle_sheet

        employee = self.get_object()
        html = render_to_string("hr/employee_lifecycle_print.html", employee_lifecycle_sheet(employee), request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @_service_error
    @action(detail=True, methods=["post"])
    def change_salary(self, request, pk=None):
        """تغيير الراتب الأساسي عبر سجل تاريخي موثّق."""
        employee = self.get_object()
        # تغيير الراتب قرار أجر: يحتاج مشاهدة المرتبات لا تعديل ملف الموظف
        # وحده (بند 18/12 LM-003) — والرد يعيد الراتب القديم والجديد.
        if not user_has_permission_in_request(request, employee.company, "hr", "view_payroll"):
            raise PermissionDenied("تغيير الراتب يحتاج صلاحية مشاهدة المرتبات (hr:view_payroll).")
        new_salary = request.data.get("new_salary")
        effective_date = request.data.get("effective_date")
        change_type = request.data.get("change_type") or "adjustment"
        reason = request.data.get("reason") or ""
        if new_salary is None or effective_date is None:
            raise DRFValidationError("new_salary و effective_date مطلوبان.")
        history = change_employee_salary(
            employee,
            Decimal(str(new_salary)),
            effective_date,
            change_type,
            reason,
            actor=request.user,
        )
        return Response(
            EmployeeSalaryHistorySerializer(history).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def rehire(self, request, pk=None):
        """إعادة تعيين موظف منتهي: سجل جديد بفترة خدمة جديدة لا تعديل للقديم."""
        employee = self.get_object()
        hire_date = request.data.get("hire_date")
        if not hire_date:
            raise DRFValidationError("hire_date مطلوب.")
        try:
            successor = rehire_employee(
                employee,
                hire_date=hire_date,
                basic_salary=request.data.get("basic_salary"),
                actor=request.user,
                code=request.data.get("code") or None,
            )
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "messages", [str(exc)]))
        except ValueError:
            # تاريخ غير صالح أو طابع زمني كامل: 400 لا 500.
            raise DRFValidationError("hire_date غير صحيح (YYYY-MM-DD).")
        return Response(EmployeeSerializer(successor).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def leave_balance(self, request, pk=None):
        """رصيد إجازات الموظف في سنة (استحقاق − معتمد) لكل نوع."""
        employee = self.get_object()
        year = request.query_params.get("year")
        return Response(leave_balance(employee, year=int(year) if year else None))

    @_service_error
    @action(detail=True, methods=["get"])
    def end_of_service(self, request, pk=None):
        """مكافأة نهاية الخدمة التقديرية حتى تاريخ معيّن (?end_date=)."""
        employee = self.get_object()
        end_date = request.query_params.get("end_date")
        if end_date:
            try:
                end_date = date.fromisoformat(end_date)
            except ValueError:
                return Response(
                    {"detail": "صيغة تاريخ نهاية الخدمة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST
                )
        # الأجر الأخير = الأساسي + البدلات الثابتة (لا الأساسي وحده).
        from .services import last_wage_for_eos

        target = end_date or clock_today()
        return Response(
            end_of_service_amount(
                employee,
                end_date=end_date,
                salary=last_wage_for_eos(employee, target),
                reason=request.query_params.get("reason"),
            )
        )

    @_service_error
    @action(detail=False, methods=["get", "post"], url_path="leave-provision")
    def leave_provision(self, request):
        """مخصص الإجازات حتى تاريخ: GET معاينة (الفرق لكل موظف)، POST ترحيل.

        الشاشة تحتاج الرقم **قبل** الترحيل (من عليه فرق وكم)، وإلا فتح
        المستخدم زرًا لا يعرف ما سيقيّده. نفس مصدر مانع الإقفال.
        """
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        raw = request.query_params.get("as_of") if request.method == "GET" else request.data.get("as_of")
        try:
            as_of = date.fromisoformat(raw) if raw else None
        except ValueError:
            raise DRFValidationError("as_of غير صالح.") from None
        if request.method == "GET":
            target = as_of or clock_today()
            rows = due_leave_provision(company, target)
            return Response(
                {
                    "as_of": str(target),
                    "rows": rows,
                    "total_delta": str(sum((Decimal(row["delta"]) for row in rows), Decimal("0"))),
                }
            )
        return Response(post_leave_provision(company, as_of=as_of, actor=request.user))

    @_service_error
    @action(detail=False, methods=["get", "post"], url_path="eos-provision")
    def eos_provision(self, request):
        """مخصص نهاية الخدمة: GET معاينة (الهدف والمرحَّل والفرق)، POST ترحيل.

        الشاشة تحتاج الرقم قبل الترحيل — نفس نمط مخصص الإجازات.
        """
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        raw = request.query_params.get("as_of") if request.method == "GET" else request.data.get("as_of")
        try:
            as_of = date.fromisoformat(raw) if raw else None
        except ValueError:
            raise DRFValidationError("as_of غير صالح.") from None
        if request.method == "GET":
            target_date = as_of or clock_today()
            target, rows = eos_provision_target(company, target_date)
            # المعاينة للعرض: ربط الحسابات مطلوب للترحيل لا للقراءة، فغيابه
            # يُرجع رسالة صريحة بدل 400 يمنع فتح الشاشة أصلًا.
            try:
                posted = posted_eos_provision(company)
                accounts_linked = True
                accounts_message = ""
            except (DjangoValidationError, ValueError) as exc:
                posted = Decimal("0.00")
                accounts_linked = False
                accounts_message = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            return Response(
                {
                    "as_of": str(target_date),
                    "target": str(target),
                    "posted": str(posted),
                    "delta": str(target - posted),
                    "rows": rows,
                    "accounts_linked": accounts_linked,
                    "accounts_message": accounts_message,
                }
            )
        return Response(post_eos_provision(company, as_of=as_of, actor=request.user))

    @_service_error
    @action(detail=False, methods=["get"], url_path="payroll-debt-aging")
    def payroll_debt_aging(self, request):
        """HR-17: أعمار مديونيات صافي المرتب السالب على الموظفين (1157)."""
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        as_of = request.query_params.get("as_of")
        try:
            as_of_date = date.fromisoformat(as_of) if as_of else None
        except ValueError:
            raise DRFValidationError("as_of غير صالح.") from None
        return Response(payroll_debt_aging(company, as_of=as_of_date))

    @_service_error
    @action(detail=True, methods=["get"], url_path="annual-ledger")
    def annual_ledger(self, request, pk=None):
        """الكشف السنوي المجمّع للموظف (?year=)."""
        employee = self.get_object()
        year = request.query_params.get("year")
        return Response(employee_annual_ledger(employee, year=int(year) if year else None))


class EmployeeContractViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "employee_contract"
    audit_fields = hr_audit_fields(EmployeeContract)
    audit_branch_path = "employee__branch"
    queryset = EmployeeContract.objects.select_related("employee").all()
    serializer_class = EmployeeContractSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return self.apply_branch_filter(qs)


class EmployeeSalaryHistoryViewSet(_EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = EmployeeSalaryHistory.objects.select_related("employee").all()
    serializer_class = EmployeeSalaryHistorySerializer
    company_field = "employee__company"
    permission_map = {"list": HR_PAYROLL_READ, "retrieve": HR_PAYROLL_READ}

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return self.apply_branch_filter(qs)


class PayrollComponentViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "payroll_component"
    audit_fields = hr_audit_fields(PayrollComponent)
    audit_label_field = "name"
    queryset = PayrollComponent.objects.all()
    serializer_class = PayrollComponentSerializer
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "tax_exempt_review": HR_PAYROLL_READ,
    }

    @action(detail=False, methods=["get"], url_path="tax-exempt-review")
    def tax_exempt_review(self, request):
        """بنود استحقاق غير خاضعة للضريبة وبلا سند إعفاء — تُعرض للعين.

        migration 0055 بتصحّح الافتراضي للأمام ولا تعيد كتابة صفوف قائمة
        (مفيش backfill: الدورات المحسوبة والمصروفة تفضل كما هي). فالصفوف
        القديمة اللي اتولدت بـFalse بلا سند تفضل معفاة، ولازم تظهر للمحاسب
        بدل ما تفضل مدفونة وتنقص وعاء الضريبة بصمت.
        """
        company = self.get_company()
        if company is None:
            return Response({"count": 0, "components": []})
        queryset = (
            PayrollComponent.objects.filter(
                company=company,
                kind=PayrollComponent.Kind.EARNING,
                affects_taxable_base=False,
            )
            .exclude(tax_exemption_reference__gt="")
            .order_by("code")
        )
        rows = [
            {
                "id": component.pk,
                "code": component.code,
                "name_ar": component.name_ar,
                "is_active": component.is_active,
            }
            for component in queryset
        ]
        return Response({"count": len(rows), "components": rows})

    def _assert_company_wide(self, verb):
        """بنود المرتبات إعداد على مستوى الشركة كلها — لا يعدّلها دور فرعي."""
        from permissions.services import permission_is_company_wide

        if not permission_is_company_wide(self.request.user, self.get_company(), "hr", verb):
            raise PermissionDenied(
                "بنود المرتبات إعداد على مستوى الشركة كلها — يحتاج صلاحية hr من دور عام غير مقيّد بفرع، لا من دور فرعي."
            )

    def perform_create(self, serializer):
        self._assert_company_wide("edit")
        super().perform_create(serializer)
        # بند جديد ينزل على كل الموظفين فورًا (قرار أحمد ٢٦/١٢): مفيش إسناد
        # يدوي لكل موظف. المزامنة لا تمس صفًا موجودًا ولا تعيد ما أُوقف.
        sync_company_employee_components(self.get_company(), actor=self.request.user)

    def perform_update(self, serializer):
        self._assert_company_wide("edit")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self._assert_company_wide("delete")
        return super().perform_destroy(instance)

    def destroy(self, request, *args, **kwargs):
        """بند مسند لموظفين لا يُحذف (حماية المراجع في قاعدة البيانات) —
        يُوقف من الحالة بدل الحذف، فلا تضيع حركات مرتب سابقة."""
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError as exc:
            raise DRFValidationError({"detail": "البند مسند لموظفين ولا يمكن حذفه؛ أوقفه من الحالة بدل حذفه."}) from exc


def _branch_or_none(company, value):
    """الفرع المطلوب كفلتر لتطبيق بند — بلا استيراد الموديل في أعلى الملف."""
    if not value:
        return None
    from core.models import Branch

    return Branch.objects.filter(company=company, pk=value).first()


class EmployeeComponentViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "employee_component"
    audit_fields = hr_audit_fields(EmployeeComponent)
    audit_branch_path = "employee__branch"
    queryset = EmployeeComponent.objects.select_related("employee", "component").all()
    serializer_class = EmployeeComponentSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "bulk": ("hr", "create"),
        # تطبيق بند: إنشاء إسنادات، والمعاينة تحمل رواتب — نفس صلاحية المرتبات.
        "apply_preview": ("hr", "create"),
        "apply": ("hr", "create"),
        "applications": HR_PAYROLL_READ,
        "application_export": HR_PAYROLL_READ,
        # صرف كشف منفصل يخرج نقدًا من الخزينة: صلاحية خزينة لا صلاحية مرتبات،
        # وعكسه صلاحية عكس خزينة — نفس قواعد حركات الخزينة.
        "application_pay": ("treasury", "post"),
        # تحديث ضريبة الكشف على الوعاء التراكمي قبل عرض الصرف: يكتب ضريبة
        # وصافي المستند (لا يحرّك خزينة) — نفس صلاحية من سيدفع.
        "application_refresh_tax": ("treasury", "post"),
        "application_cancel_payment": ("treasury", "reverse"),
        # اعتماد كشف البند المنفصل (يُرحّل قيد الاستحقاق) وإلغاء اعتماده:
        # قرار مالي على الشركة — بصلاحية الاعتماد، زى باقى مستندات HR.
        "application_approve": ("hr", "approve"),
        "application_cancel_approval": ("hr", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        # إسنادات بند معيّن: الشاشة بتعلّم الموظف اللي عنده البند أصلًا
        # وتقدر تفك ارتباطه بدل ما تكرّره (قرار أحمد ٢٨/١٢/٢٠٢٦).
        component = self.request.query_params.get("component")
        if component:
            qs = qs.filter(component_id=component)
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        """نطاق الفرع أولًا، ثم منع إسناد البند المحسوب بقواعد، ثم الحفظ.

        `_EmployeeRecordBranchMixin.perform_create` بيفحص فرع الموظف
        (`assert_employee_in_branch`) و`AuditLogMixin` بيسجّل الحدث — أي
        تجاوز لهما بيضيّع حارس الفرع وأثر التدقيق. فالفحص هنا صريح بنفس
        الترتيب، والحفظ والتدقيق يمرّان من `super()`.
        """
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        component = serializer.validated_data.get("component")
        if component_is_statutory(component):
            raise DRFValidationError(
                "هذا البند يُحسب بالقواعد من علامة الموظف (مؤمّن عليه / خاضع للضريبة) — لا يُسند يدويًا."
            )
        super().perform_create(serializer)
        serializer.instance.created_by = self.request.user
        serializer.instance.save(update_fields=["created_by"])

    def perform_update(self, serializer):
        """تعديل المبلغ أو إيقاف البند عند الموظف — بتواريخ ومن فعل.

        الإيقاف إيقاف لا حذف: الصف الباقي بتاريخه هو ما يمنع المزامنة
        التلقائية من إعادة البند الذي أوقفه إنسان.
        """
        instance = serializer.instance
        # نفس فحص الفرع الذي يفرضه `_EmployeeRecordBranchMixin.perform_update`:
        # نقل الإسناد لموظف فرع آخر مرفوض لمستخدم محدود بفرع.
        self.assert_employee_in_branch(serializer.validated_data.get("employee", instance.employee))
        if component_is_statutory(instance.component):
            raise DRFValidationError("هذا البند يُحسب بالقواعد — لا تعديل مبلغ ولا إيقاف يدوي.")
        before = audit_values(instance, self.audit_fields)
        was_active = instance.is_active
        is_active = serializer.validated_data.get("is_active", was_active)
        if is_active and not was_active:
            obj = serializer.save(is_active=True, deactivated_at=None, deactivated_by=None)
        elif not is_active and was_active:
            obj = serializer.save(is_active=False, deactivated_at=timezone.now(), deactivated_by=self.request.user)
        else:
            obj = serializer.save()
        self.log_audit("update", obj, before=before)

    def perform_destroy(self, instance):
        """حذف الإسناد من الواجهة = إيقاف مؤرخ (لا حذف صف)."""
        if component_is_statutory(instance.component):
            raise DRFValidationError("هذا البند يُحسب بالقواعد — لا يُوقف يدويًا.")
        before = audit_values(instance, self.audit_fields)
        instance.is_active = False
        instance.deactivated_at = timezone.now()
        instance.deactivated_by = self.request.user
        instance.save(update_fields=["is_active", "deactivated_at", "deactivated_by"])
        self.log_audit("update", instance, before=before)

    @action(detail=False, methods=["post"], url_path="apply-preview")
    def apply_preview(self, request):
        """معاينة «تطبيق بند» في شهر: من هياخد، بكام، والأثر على الصافي.

        نفس دالة التطبيق، بلا كتابة. المتعارض يظهر في «المستبعدين» بسببه
        بدل أن يسقط بصمت.
        """
        return Response(self._component_application(request, commit=False))

    @action(detail=False, methods=["post"], url_path="apply")
    def apply(self, request):
        """تطبيق البند: إسنادات سارية في الشهر المختار + مستند تطبيق موثّق."""
        result = self._component_application(request, commit=True)
        return Response(result)

    def _component_application(self, request, *, commit):
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import (
            apply_component_application,
            normalise_employee_values,
            preview_component_application,
        )

        company = self.get_company()
        data = request.data
        component = PayrollComponent.objects.filter(company=company, pk=data.get("component")).first()
        if component is None:
            raise DRFValidationError({"component": "اختر بندًا من الشركة."})
        scope = (data.get("scope") or ComponentApplication.Scope.ALL).lower()
        if scope not in ComponentApplication.Scope.values:
            raise DRFValidationError({"scope": "نطاق غير معروف."})
        try:
            year = int(data.get("year"))
            month = int(data.get("month"))
        except (TypeError, ValueError):
            raise DRFValidationError({"month": "اختر شهر التطبيق."}) from None
        raw_value = data.get("value")
        try:
            value = Decimal(str(raw_value)) if raw_value not in (None, "") else None
        except (InvalidOperation, TypeError, ValueError):
            raise DRFValidationError({"value": "أدخل رقمًا صحيحًا."}) from None
        if value is not None and value < 0:
            raise DRFValidationError({"value": "القيمة لا يمكن أن تكون سالبة."})
        # قيمة لكل موظف لوحده (قرار أحمد ٢٨/١٢/٢٠٢٦): [{employee, value}].
        try:
            values_by_employee = normalise_employee_values(data.get("values"))
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", None) or {"values": exc.messages}) from None
        listed = []
        if scope == ComponentApplication.Scope.LIST:
            listed = Employee.objects.filter(company=company, pk__in=data.get("employees") or [])
        branch_filter = data.get("branch") or None
        active_branch = None if can_view_all_branches(request.user, company) else self.get_active_branch()
        kwargs = dict(
            component=component,
            year=year,
            month=month,
            value=value,
            values_by_employee=values_by_employee,
            scope=scope,
            department=Department.objects.filter(company=company, pk=data.get("department")).first()
            if data.get("department")
            else None,
            listed=listed,
            grade=JobGrade.objects.filter(company=company, pk=data.get("grade")).first() if data.get("grade") else None,
            position=JobPosition.objects.filter(company=company, pk=data.get("position")).first()
            if data.get("position")
            else None,
            branch=_branch_or_none(company, branch_filter),
            contract_type=(data.get("contract_type") or "").strip(),
            active_branch=active_branch,
            from_date=data.get("from_date") or None,
            to_date=data.get("to_date") or None,
        )
        if not commit:
            return preview_component_application(company, **kwargs)
        mode = (data.get("mode") or ComponentApplication.Mode.ONCE).lower()
        if mode not in ComponentApplication.Mode.values:
            raise DRFValidationError({"mode": "طريقة إسناد غير معروفة."})
        application = apply_component_application(company, mode=mode, actor=request.user, **kwargs)
        payload = ComponentApplicationSerializer(application).data
        payload["preview"] = {
            "rows": application.rows,
            "excluded": application.skipped,
            "totals": {
                "count": application.applied_count,
                "amount": str(application.total_amount),
                "excluded": len(application.skipped),
            },
        }
        return payload

    @action(detail=False, methods=["post"], url_path=r"applications/(?P<application_id>\d+)/approve")
    def application_approve(self, request, application_id=None):
        """اعتماد كشف بند منفصل: يُثبت الاستحقاق (مصروف/التزام) قبل الصرف."""
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import approve_component_application

        application = ComponentApplication.objects.filter(company=self.get_company(), pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "الكشف غير موجود."})
        branch = None if can_view_all_branches(request.user, self.get_company()) else self.get_active_branch()
        application = approve_component_application(application.pk, actor=request.user, branch=branch)
        return Response(ComponentApplicationSerializer(application).data)

    @action(detail=False, methods=["post"], url_path=r"applications/(?P<application_id>\d+)/cancel-approval")
    def application_cancel_approval(self, request, application_id=None):
        """إلغاء اعتماد كشف لم يُصرف: يُعكس قيد الاستحقاق ويعود «مُطبَّق»."""
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import cancel_component_application_approval

        application = ComponentApplication.objects.filter(company=self.get_company(), pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "الكشف غير موجود."})
        application = cancel_component_application_approval(
            application.pk,
            actor=request.user,
            confirm_negative_treasury=coerce_confirm_flag(request.data.get("confirm_negative_treasury")) is True,
        )
        return Response(ComponentApplicationSerializer(application).data)

    @action(detail=False, methods=["post"], url_path=r"applications/(?P<application_id>\d+)/pay")
    def application_pay(self, request, application_id=None):
        """صرف كشف بند منفصل من الخزينة/البنك — حركة خزينة بقواعدها الكاملة."""
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import pay_component_application

        company = self.get_company()
        application = ComponentApplication.objects.filter(company=company, pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "الكشف غير موجود."})
        account_id = request.data.get("treasury_account")
        if not account_id:
            raise DRFValidationError({"treasury_account": "اختر حساب الخزينة أو البنك للصرف."})
        from treasury.models import TreasuryAccount

        account = TreasuryAccount.objects.filter(company=company, pk=account_id).first()
        if account is None:
            raise DRFValidationError({"treasury_account": "حساب الخزينة غير موجود في هذه الشركة."})
        branch = None if can_view_all_branches(request.user, company) else self.get_active_branch()
        application = pay_component_application(
            application.pk,
            treasury_account=account,
            actor=request.user,
            payment_date=request.data.get("payment_date") or None,
            branch=branch,
            confirm_tax_correction=coerce_confirm_flag(request.data.get("confirm_tax_correction")) is True,
        )
        return Response(ComponentApplicationSerializer(application).data)

    @action(detail=False, methods=["post"], url_path=r"applications/(?P<application_id>\d+)/refresh-tax")
    def application_refresh_tax(self, request, application_id=None):
        """تحديث ضريبة الكشف وصافيه على الوعاء التراكمي قبل عرض نافذة الصرف.

        الرقم اللي المستخدم بيشوفه هو الرقم اللي هيتدفع: الشاشة تنادي هنا
        وهي بتفتح نافذة الصرف، والفرق (لو حصل) يرجع في `tax_refresh` ليُعرض
        على الشاشة ويُسجَّل في التدقيق.
        """
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import refresh_component_application_tax

        application = ComponentApplication.objects.filter(company=self.get_company(), pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "الكشف غير موجود."})
        application = refresh_component_application_tax(
            application.pk,
            actor=request.user,
            payment_date=request.data.get("payment_date") or None,
        )
        payload = ComponentApplicationSerializer(application).data
        payload["tax_refresh"] = getattr(application, "tax_refresh", None)
        return Response(payload)

    @action(detail=False, methods=["post"], url_path=r"applications/(?P<application_id>\d+)/cancel-payment")
    def application_cancel_payment(self, request, application_id=None):
        """عكس صرف الكشف: حركة الخزينة تُعكس والكشف يرجع «بانتظار الصرف»."""
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer
        from .services import cancel_component_application_payment

        application = ComponentApplication.objects.filter(company=self.get_company(), pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "الكشف غير موجود."})
        application = cancel_component_application_payment(
            application.pk,
            actor=request.user,
            confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
        )
        return Response(ComponentApplicationSerializer(application).data)

    @action(detail=False, methods=["get"], url_path="applications")
    def applications(self, request):
        """آخر تطبيقات البنود: مين طبّق إيه على مين وإمتى وبكام."""
        from .models import ComponentApplication
        from .serializers import ComponentApplicationSerializer

        qs = ComponentApplication.objects.filter(company=self.get_company()).select_related(
            "component", "department", "created_by"
        )
        if not can_view_all_branches(request.user, self.get_company()):
            qs = qs.filter(created_by=request.user)
        component = request.query_params.get("component")
        if component:
            qs = qs.filter(component_id=component)
        return Response(ComponentApplicationSerializer(qs[:200], many=True).data)

    @action(detail=False, methods=["get"], url_path=r"applications/(?P<application_id>\d+)/export")
    def application_export(self, request, application_id=None):
        """تصدير تطبيق محفوظ Excel — من اللقطة المحفوظة، لا حساب جديد."""
        from .models import ComponentApplication
        from .payslips import component_application_workbook

        application = ComponentApplication.objects.filter(company=self.get_company(), pk=application_id).first()
        if application is None:
            raise DRFValidationError({"detail": "التطبيق غير موجود."})
        part = "excluded" if request.query_params.get("part") == "excluded" else "rows"
        buf = component_application_workbook(application, part=part)
        response = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="component-application.xlsx"'
        return response

    @action(detail=False, methods=["post"], url_path="bulk")
    def bulk(self, request):
        """إسناد بند لمجموعة موظفين — بمعاينة على الخادم قبل الحفظ.

        body: {component, scope: employee|list|department|all, employees: [], department,
               value?, effective_from, effective_to?, commit: bool}
        المعاينة (commit=false) تحسب مبلغ كل موظف بنفس دالة المحرك ولا تكتب
        شيئًا؛ والتنفيذ (commit=true) ينشئ الإسناد ويتخطى من له إسناد سارٍ
        للبند نفسه حتى لا يتكرر البند مرتين في المرتب.
        """
        from .services import calculate_component, component_base_amount

        company = self.get_company()
        data = request.data
        component = PayrollComponent.objects.filter(company=company, pk=data.get("component")).first()
        if component is None:
            raise DRFValidationError({"component": "اختر بندًا من الشركة."})
        if component.method in (
            PayrollComponent.Method.EMPLOYEE_INSURANCE,
            PayrollComponent.Method.EMPLOYER_INSURANCE,
            PayrollComponent.Method.PROGRESSIVE_TAX,
        ):
            raise DRFValidationError({"component": "بند يُحسب من قواعد التأمينات والضرائب يُسند تلقائيًا؛ لا يُسند يدويًا."})
        scope = (data.get("scope") or "list").lower()
        if scope not in ("employee", "list", "department", "grade", "position", "branch", "all"):
            raise DRFValidationError({"scope": "نطاق غير معروف."})
        effective_from = data.get("effective_from")
        if not effective_from:
            raise DRFValidationError({"effective_from": "تاريخ بداية السريان مطلوب."})
        effective_to = data.get("effective_to") or None
        if effective_to and effective_to < effective_from:
            raise DRFValidationError({"effective_to": "تاريخ النهاية يسبق البداية."})
        try:
            override_value = data.get("value")
            override_value = Decimal(str(override_value)) if override_value not in (None, "") else None
        except (InvalidOperation, TypeError, ValueError):
            raise DRFValidationError({"value": "أدخل رقمًا صحيحًا."}) from None
        if override_value is not None and override_value < 0:
            raise DRFValidationError({"value": "القيمة لا يمكن أن تكون سالبة."})

        employees = Employee.objects.filter(company=company).exclude(
            status__in=(Employee.Status.RESIGNED, Employee.Status.RETIRED)
        )
        if scope == "employee":
            employees = employees.filter(pk=data.get("employee"))
        elif scope == "list":
            ids = data.get("employees") or []
            if not ids:
                raise DRFValidationError({"employees": "اختر موظفًا واحدًا على الأقل."})
            employees = employees.filter(pk__in=ids)
        elif scope == "department":
            department = data.get("department")
            if not department:
                raise DRFValidationError({"department": "اختر الإدارة."})
            employees = employees.filter(department_id=department)
        elif scope == "grade":
            # الدرجة تُقرأ من المسمى الوظيفي (Employee.position.grade): الموظف
            # بلا مسمى لا درجة له، فلا يدخل نطاق درجة أصلًا — لا تخمين.
            grade = data.get("grade")
            if not grade:
                raise DRFValidationError({"grade": "اختر الدرجة الوظيفية."})
            employees = employees.filter(position__grade_id=grade)
        elif scope == "position":
            position = data.get("position")
            if not position:
                raise DRFValidationError({"position": "اختر المسمى الوظيفي."})
            employees = employees.filter(position_id=position)
        elif scope == "branch":
            branch = data.get("branch")
            if not branch:
                raise DRFValidationError({"branch": "اختر الفرع."})
            employees = employees.filter(branch_id=branch)
        if not can_view_all_branches(request.user, company):
            # get_active_branch يرفع «حسابك غير مرتبط بفرع» بدل «لا موظفين
            # في هذا النطاق» لمستخدم بلا فرع (L-013).
            employees = employees.filter(branch=self.get_active_branch())
        employees = employees.order_by("code")
        if not employees.exists():
            raise DRFValidationError({"detail": "لا موظفين في هذا النطاق."})

        ruleset = (
            PayrollRuleSet.objects.filter(company=company, is_active=True)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from))
            .order_by("-effective_from")
            .first()
        )
        insurance = (ruleset.configuration or {}).get("insurance") if ruleset else {}
        rule_configuration = {"insurance": insurance or {}}

        rows = []
        for employee in employees:
            base_amount = component_base_amount(
                component,
                basic_salary=employee.basic_salary,
                earnings=employee.basic_salary,
                insurance_wage=employee.insurance_wage if employee.is_insured else Decimal("0"),
                rule_configuration=rule_configuration,
            )
            try:
                amount = calculate_component(
                    component,
                    override_value,
                    employee.basic_salary,
                    0,
                    0,
                    1,
                    0,
                    rule_configuration,
                    None,
                    employee.insurance_wage if employee.is_insured else Decimal("0"),
                    base_amount,
                    {"gross": employee.basic_salary},
                )
            except DjangoValidationError as exc:
                raise DRFValidationError({"detail": "; ".join(exc.messages)}) from None
            existing = EmployeeComponent.objects.filter(
                employee=employee,
                component=component,
                is_active=True,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from))
            rows.append(
                {
                    "employee": employee.pk,
                    "code": employee.code,
                    "name": employee.full_name_ar,
                    "department": employee.department.name_ar if employee.department_id else "",
                    "basic_salary": str(employee.basic_salary),
                    "amount": str(amount),
                    "skipped": existing.exists(),
                    "reason": "له إسناد سارٍ لنفس البند" if existing.exists() else "",
                }
            )

        commit = bool(data.get("commit"))
        created = 0
        if commit:
            with transaction.atomic():
                for row in rows:
                    if row["skipped"]:
                        continue
                    EmployeeComponent.objects.create(
                        employee_id=row["employee"],
                        component=component,
                        value=override_value,
                        effective_from=effective_from,
                        effective_to=effective_to,
                        is_active=True,
                    )
                    created += 1
            from audit.services import log_action

            log_action(
                user=request.user,
                company=company,
                action="create",
                resource_type="employee_component_bulk",
                object_id=component.pk,
                label=component.name_ar,
                details={
                    "scope": scope,
                    "created": created,
                    "effective_from": str(effective_from),
                    "value": str(override_value) if override_value is not None else "",
                },
            )
        return Response(
            {
                "component": component.pk,
                "component_name": component.name_ar,
                "scope": scope,
                "committed": commit,
                "created": created,
                "rows": rows,
                "total": str(sum((Decimal(row["amount"]) for row in rows if not row["skipped"]), Decimal("0"))),
            }
        )


class AttendanceViewSet(_EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AttendanceRecord.objects.select_related("employee").all()
    serializer_class = AttendanceSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "release_override": ("hr", "edit"),
    }

    @action(detail=True, methods=["post"], url_path="release-override")
    def release_override(self, request, pk=None):
        """إرجاع اليوم لمزوّج البصمات: يُلغي وسم التصحيح اليدوي (بسبب مدوَّن)."""
        record = self.get_object()
        reason = str(request.data.get("reason") or "").strip()
        if not reason:
            raise DRFValidationError({"reason": "سبب الإرجاع مطلوب."})
        if AttendanceRecord._is_locked_by_paid_payroll(record.employee_id, record.work_date):
            raise DRFValidationError(AttendanceRecord.POSTED_PERIOD_MESSAGE)
        self.assert_employee_in_branch(record.employee)
        if not record.manual_override:
            return Response({"id": record.pk, "manual_override": False})
        before = audit_values(record, _ATTENDANCE_AUDIT_FIELDS)
        record.manual_override = False
        record.save(update_fields=["manual_override"])
        log_model_change(
            instance=record,
            fields=_ATTENDANCE_AUDIT_FIELDS,
            action="update",
            resource_type="attendance",
            user=request.user,
            company=record.employee.company,
            label=_attendance_label(record),
            before=before,
            details={"reason": reason, "release_override": True},
        )
        return Response({"id": record.pk, "manual_override": False})

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(work_date__gte=date_from)
        if date_to:
            qs = qs.filter(work_date__lte=date_to)
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        try:
            record = serializer.save(entered_by=self.request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages) from exc
        log_model_change(
            instance=record,
            fields=_ATTENDANCE_AUDIT_FIELDS,
            action="create",
            resource_type="attendance",
            user=self.request.user,
            company=record.employee.company,
            label=_attendance_label(record),
        )

    def perform_update(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee", serializer.instance.employee))
        before = audit_values(serializer.instance, _ATTENDANCE_AUDIT_FIELDS)
        try:
            record = serializer.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages) from exc
        log_model_change(
            instance=record,
            fields=_ATTENDANCE_AUDIT_FIELDS,
            action="update",
            resource_type="attendance",
            user=self.request.user,
            company=record.employee.company,
            label=_attendance_label(record),
            before=before,
        )

    def perform_destroy(self, instance):
        # يوم له بصمات لا يُحذف: المزوّج يعيد إنشاءه حاضرًا عند أول استيراد
        # تالٍ، فيُمحى الحذف وكأنه لم يكن. التصحيح يكون بتغيير الحالة.
        if instance.has_punches():
            raise DRFValidationError(AttendanceRecord.PUNCH_DAY_VACATE_MESSAGE)
        record_id, company, label = instance.pk, instance.employee.company, _attendance_label(instance)
        try:
            instance.delete()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages) from exc
        # بعد الحذف لا يبقى من السجل إلا حدث التدقيق: الفاعل واللقطة.
        log_model_change(
            instance=instance,
            fields=_ATTENDANCE_AUDIT_FIELDS,
            action="delete",
            resource_type="attendance",
            user=self.request.user,
            company=company,
            object_id=record_id,
            label=label,
        )


def _assert_leave_balance(leave):
    """يمنع اعتماد طلب أكبر من رصيد الموظف المتاح.

    الرصيد يُحسب للسنة كاملة (المعتمد محجوز ولو كان في المستقبل). لا
    يُطبَّق على الإجازة بدون أجر (بلا رصيد) ولا على المرضية حتى تُعتمد
    سياسة المرض في قانون العمل المصري.
    """
    from decimal import Decimal, InvalidOperation

    from hr.services import leave_balance

    if leave.kind == LeaveRequest.Kind.UNPAID:
        return
    # بند ١٦ (HR-19): المرضية ليها سقف = الاستحقاق السنوي في سياسة الشركة
    # (`sick_days`)، والاعتماد اللي يتعداه يُرفض برسالة تقول السقف والمعتمد
    # والمطلوب. المفتاح `enforce_sick_cap` يسمح بشركة استحقاقها مفتوح.
    if leave.kind == LeaveRequest.Kind.SICK:
        from hr.services import leave_policy_for

        policy = leave_policy_for(leave.employee.company, on_date=leave.start_date)
        if policy is None or not getattr(policy, "enforce_sick_cap", True):
            return
    try:
        requested = Decimal(str(leave.days))
    except (InvalidOperation, TypeError, ValueError):
        return
    from hr.services import _leave_working_days

    total_working = _leave_working_days(leave.employee, leave.start_date, leave.end_date)
    if total_working <= 0:
        return
    daily = requested / total_working
    # كل سنوات المدى لا الطرفين فقط: إجازة 2025–2027 كانت لا تُفحص
    # سنة 2026 الوسطى فيمرّ نصيبها فوق رصيدها/سقفها صامتًا (إجازات-7).
    years = range(leave.start_date.year, leave.end_date.year + 1)
    for year in sorted(years):
        balances = leave_balance(leave.employee, year=year)["balances"]
        entry = balances.get(leave.kind)
        if not entry:
            continue
        # نصيب السنة من الطلب وحده: إجازة 15 يومًا عابرة لنهاية السنة
        # برصيد 10 لكل سنة كانت تُرفض بمقارنة الطلب كله بكل سنة.
        seg_start = max(leave.start_date, date(year, 1, 1))
        seg_end = min(leave.end_date, date(year, 12, 31))
        portion = _leave_working_days(leave.employee, seg_start, seg_end) * daily
        available = Decimal(entry["remaining"])
        if portion > available:
            if leave.kind == LeaveRequest.Kind.SICK:
                cap = Decimal(entry["entitlement"])
                used = Decimal(entry["used"])
                raise DRFValidationError(
                    f"سقف الإجازة المرضية السنوي في {year} هو {cap} يوم، المعتمد {used} يوم، "
                    f"ونصيب الطلب من السنة {portion.quantize(Decimal('0.01'))} يوم — "
                    "تعدّى السقف. عدّل عدد الأيام أو ارفض الطلب."
                )
            raise DRFValidationError(
                f"رصيد الإجازة المتاح في {year} هو {available} يوم، ونصيب الطلب من السنة "
                f"{portion.quantize(Decimal('0.01'))} يوم. عدّل عدد الأيام أو ارفض الطلب."
            )


def _assert_leave_outside_posted_payroll(leave):
    """لا تُعتمد إجازة داخل فترة مرتبات مرحّلة أو مصروفة.

    المرتبات المرحّلة حسبت خصم الغياب/الإجازة على أيامها؛ اعتماد إجازة
    بعدها يغيّر رصيد الإجازة وأثرها على مرتب صُرف فعلًا بلا أي تسوية —
    فيختلف كشف الموظف عن الدفاتر بصمت.
    """
    cycle = (
        PayrollCycle.objects.filter(
            company=leave.employee.company,
            status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
            period_start__lte=leave.end_date,
            period_end__gte=leave.start_date,
        )
        .order_by("period_start")
        .first()
    )
    if cycle is not None:
        raise DRFValidationError(
            f"فترة المرتبات {cycle.period_start} — {cycle.period_end} "
            f"({'مصروفة' if cycle.status == PayrollCycle.Status.PAID else 'مرحّلة'}) — "
            "لا تُعتمد إجازة داخلها بأثر رجعي. اعكس ترحيل المرتبات أو سجّل التسوية يدويًا."
        )


class LeaveRequestViewSet(_EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = LeaveRequest.objects.select_related("employee").all()
    serializer_class = LeaveRequestSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "approve": ("hr", "approve"),
        "reject": ("hr", "approve"),
        "cancel": ("hr", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        leave = serializer.save(created_by=self.request.user)
        log_model_change(
            instance=leave,
            fields=_LEAVE_AUDIT_FIELDS,
            action="create",
            resource_type="leave_request",
            user=self.request.user,
            company=leave.employee.company,
            label=_leave_label(leave),
        )

    def perform_update(self, serializer):
        self.assert_employee_in_branch(serializer.validated_data.get("employee", serializer.instance.employee))
        before = audit_values(serializer.instance, _LEAVE_AUDIT_FIELDS)
        leave = serializer.save()
        log_model_change(
            instance=leave,
            fields=_LEAVE_AUDIT_FIELDS,
            action="update",
            resource_type="leave_request",
            user=self.request.user,
            company=leave.employee.company,
            label=_leave_label(leave),
            before=before,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء إجازة (M-058) — بديل حذف الإجازة المعتمدة.

        المعتمدة تُلغى لا تُحذف: أثر الاعتماد يبقى في السجل (مَن ألغى
        ومتى ولماذا)، والرصيد يرجع لأن الحساب على المعتمد وحده. داخل فترة
        مرتبات مرحّلة أو مصروفة لا إلغاء ولا حذف — الأرقام دُفعت على أساسها.
        """
        leave = self.get_object()
        # قفل الصف وإعادة الفحص داخل المعاملة: اعتماد متزامن كان يقرأ
        # PENDING هنا ثم يُكتب CANCELLED فوقه بعد الاعتماد، فيمرّ الإلغاء
        # بلا حارس الرصيد ولا حارس الدورة المرحّلة.
        with transaction.atomic():
            LeaveRequest.objects.select_for_update().filter(pk=leave.pk).first()
            leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
            return self._cancel_locked(request, leave)

    def _cancel_locked(self, request, leave):
        if leave.status not in (LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED):
            raise DRFValidationError("لا تُلغى إلا إجازة قيد المراجعة أو معتمدة.")
        if leave.status == LeaveRequest.Status.APPROVED:
            _assert_leave_outside_posted_payroll(leave)
        from_status = leave.status
        leave.status = LeaveRequest.Status.CANCELLED
        leave.cancelled_by = request.user
        leave.cancelled_at = timezone.now()
        leave.cancellation_reason = str(request.data.get("reason") or "").strip()
        leave.save(update_fields=("status", "cancelled_by", "cancelled_at", "cancellation_reason"))
        log_model_change(
            instance=leave,
            fields=_LEAVE_AUDIT_FIELDS,
            action="cancel",
            resource_type="leave_request",
            user=request.user,
            company=leave.employee.company,
            label=_leave_label(leave),
            details={
                "from_status": from_status,
                "to_status": leave.status,
                "reason": leave.cancellation_reason,
            },
        )
        return Response(self.get_serializer(leave).data)

    def perform_destroy(self, instance):
        """الإجازة المعتمدة داخل فترة مرتبات مرحّلة/مصروفة لا تُحذف.

        حذفها يغيّر رصيد الإجازات وبدل نهاية الخدمة بعد أن دُفع المرتب
        على أساسها؛ التصحيح بعكس الدورة أو بطلب جديد.
        """
        if (
            instance.status == LeaveRequest.Status.APPROVED
            and PayrollCycle.objects.filter(
                company=instance.employee.company,
                status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
                period_start__lte=instance.end_date,
                period_end__gte=instance.start_date,
            ).exists()
        ):
            raise DRFValidationError("لا تُحذف إجازة معتمدة تمس فترة مرتبات مرحّلة أو مصروفة — اعكس الدورة أولًا.")
        leave_id, company, label = instance.pk, instance.employee.company, _leave_label(instance)
        instance.delete()
        log_model_change(
            instance=instance,
            fields=_LEAVE_AUDIT_FIELDS,
            action="delete",
            resource_type="leave_request",
            user=self.request.user,
            company=company,
            object_id=leave_id,
            label=label,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        leave = self.get_object()
        # قفل صف الموظف قبل الفحص: اعتمادان متزامنان لإجازتين متداخلتين
        # كانا يمرّان فحص التداخل معًا قبل أن يحفظ أيٌّ منهما، فتُعتمد
        # الاثنتان ويتجاوز مجموعهما الرصيد. القفل يجعل الثاني ينتظر حتى
        # يثبت الأول، ثم يقرأ الإجازة المعتمدة فيرفض.
        with transaction.atomic():
            Employee.objects.select_for_update().filter(pk=leave.employee_id).first()
            leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
            return self._approve_locked(request, leave)

    def _approve_locked(self, request, leave):
        if leave.status != LeaveRequest.Status.PENDING:
            raise DRFValidationError("طلب الإجازة ليس قيد المراجعة.")
        if (
            LeaveRequest.objects.filter(
                employee=leave.employee,
                status=LeaveRequest.Status.APPROVED,
                start_date__lte=leave.end_date,
                end_date__gte=leave.start_date,
            )
            .exclude(pk=leave.pk)
            .exists()
        ):
            raise DRFValidationError("توجد إجازة معتمدة متداخلة مع هذه الفترة لنفس الموظف.")
        _assert_leave_outside_posted_payroll(leave)
        _assert_leave_balance(leave)
        from_status = leave.status
        leave.status = LeaveRequest.Status.APPROVED
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
        leave.save(update_fields=("status", "approved_by", "approved_at"))
        log_model_change(
            instance=leave,
            fields=_LEAVE_AUDIT_FIELDS,
            action="approve",
            resource_type="leave_request",
            user=request.user,
            company=leave.employee.company,
            label=_leave_label(leave),
            details={"from_status": from_status, "to_status": leave.status},
        )
        return Response(self.get_serializer(leave).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        leave = self.get_object()
        if leave.status != LeaveRequest.Status.PENDING:
            raise DRFValidationError("طلب الإجازة ليس قيد المراجعة.")
        from_status = leave.status
        leave.status = LeaveRequest.Status.REJECTED
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
        leave.save(update_fields=("status", "approved_by", "approved_at"))
        log_model_change(
            instance=leave,
            fields=_LEAVE_AUDIT_FIELDS,
            action="reject",
            resource_type="leave_request",
            user=request.user,
            company=leave.employee.company,
            label=_leave_label(leave),
            details={"from_status": from_status, "to_status": leave.status},
        )
        return Response(self.get_serializer(leave).data)


class EmployeeLoanViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "employee_loan"
    audit_fields = hr_audit_fields(EmployeeLoan)
    audit_branch_path = "employee__branch"
    queryset = EmployeeLoan.objects.select_related("employee").all()
    serializer_class = EmployeeLoanSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "disburse": ("hr", "post"),
        "cancel_disbursement": ("hr", "post"),
        "freeze": ("hr", "edit"),
        "unfreeze": ("hr", "edit"),
        "repay": ("hr", "post"),
        "reverse_repayment": ("hr", "post"),
        "installment_plan": ("hr", "edit"),
        "cycle_override": ("hr", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return self.apply_branch_filter(qs)

    @_service_error
    @action(detail=True, methods=["post"])
    def disburse(self, request, pk=None):
        """صرف السلفة من الخزينة + إنشاء أقساطها."""
        loan = self.get_object()
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("treasury_account مطلوب.")
        treasury_account = _scoped_treasury_account(self.get_company(), treasury_account_id)
        txn, installments = disburse_loan(
            loan,
            treasury_account,
            actor=request.user,
            disbursement_date=request.data.get("disbursement_date") or None,
            branch=branch_from_request(request),
        )
        # الخدمة تعيد قراءة السلفة بقفل صف؛ نسخة الـview قديمة — بدون التحديث
        # يرجّع الرد سلفة كأنها لم تُصرف (disbursement_transaction فارغ ورصيد صفر).
        loan.refresh_from_db()
        return Response(
            {
                "treasury_transaction_id": txn.pk,
                "installments_created": len(installments),
                "loan": self.get_serializer(loan).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=True, methods=["post"], url_path="cancel-disbursement")
    def cancel_disbursement(self, request, pk=None):
        """إلغاء صرف السلفة: عكس حركة الخزينة وقيدها وإلغاء الأقساط غير المخصومة."""
        loan = cancel_loan_disbursement(self.get_object(), actor=request.user)
        return Response({"loan": self.get_serializer(loan).data})

    @_service_error
    @action(detail=True, methods=["post"])
    def freeze(self, request, pk=None):
        """تجميد خصم السلفة من المرتب (الموظف يسددها خارج المرتب)."""
        loan = freeze_loan(
            self.get_object(),
            reason=request.data.get("reason"),
            frozen_at=request.data.get("frozen_at"),
            actor=request.user,
        )
        return Response({"loan": self.get_serializer(loan).data})

    @_service_error
    @action(detail=True, methods=["post"])
    def unfreeze(self, request, pk=None):
        """فك التجميد: الخصم يعود من الشهر التالي بأقساط معاد جدولتها."""
        loan = unfreeze_loan(
            self.get_object(),
            unfrozen_at=request.data.get("unfrozen_at"),
            actor=request.user,
        )
        return Response({"loan": self.get_serializer(loan).data})

    @_service_error
    @action(detail=True, methods=["post"])
    def repay(self, request, pk=None):
        """سداد مباشر من الخزينة/البنك: يقفل من رصيد السلفة لا إيرادًا."""
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("treasury_account مطلوب.")
        treasury_account = _scoped_treasury_account(self.get_company(), treasury_account_id)
        repayment = record_loan_repayment(
            self.get_object(),
            treasury_account=treasury_account,
            amount=request.data.get("amount"),
            payment_date=request.data.get("payment_date") or None,
            notes=request.data.get("notes"),
            actor=request.user,
            branch=branch_from_request(request),
            confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
        )
        loan = EmployeeLoan.objects.select_related("employee").get(pk=repayment.loan_id)
        return Response(
            {
                "repayment": LoanRepaymentSerializer(repayment).data,
                "treasury_transaction_id": repayment.treasury_transaction_id,
                "loan": self.get_serializer(loan).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=True, methods=["post"], url_path="installment-plan")
    def installment_plan(self, request, pk=None):
        """تعديل قيمة القسط الشهري — يسري من الشهر التالي لا بأثر رجعي."""
        loan = change_installment_amount(
            self.get_object(),
            new_amount=request.data.get("amount"),
            effective_from=request.data.get("effective_from"),
            reason=request.data.get("reason"),
            actor=request.user,
        )
        loan.refresh_from_db()
        return Response({"loan": self.get_serializer(loan).data})

    @_service_error
    @action(detail=True, methods=["post"], url_path="cycle-override")
    def cycle_override(self, request, pk=None):
        """تعديل قسط دورة واحدة بسقف الرصيد الباقي."""
        loan = self.get_object()
        installment_id = request.data.get("installment")
        if not installment_id:
            raise DRFValidationError("installment مطلوب.")
        set_installment_override(
            loan,
            installment=installment_id,
            amount=request.data.get("amount"),
            reason=request.data.get("reason"),
            actor=request.user,
        )
        loan.refresh_from_db()
        return Response({"loan": self.get_serializer(loan).data})

    @_service_error
    @action(detail=True, methods=["post"], url_path="reverse-repayment")
    def reverse_repayment(self, request, pk=None):
        """عكس سداد مباشر: الحركة والقيد والأقساط والرصيد معًا."""
        loan = self.get_object()
        repayment_id = request.data.get("repayment")
        if not repayment_id:
            raise DRFValidationError("repayment مطلوب.")
        repayment = loan.repayments.filter(pk=repayment_id).first()
        if repayment is None:
            raise DRFValidationError("السداد غير موجود على هذه السلفة.")
        repayment = reverse_loan_repayment(
            repayment,
            actor=request.user,
            confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
        )
        loan.refresh_from_db()
        return Response(
            {
                "repayment": LoanRepaymentSerializer(repayment).data,
                "loan": self.get_serializer(loan).data,
            }
        )


def _company_country_or_none(request):
    company = company_from_request(request)
    return company.country if company is not None else None


class TaxTableViewSet(viewsets.ReadOnlyModelViewSet):
    """جداول الضرائب — كل شركة ترى جداول بلدها وحده.

    جدول ضريبة الدخل المصري بند مصري، وجدول GOSI سعودي: القاعدة في
    core/country_features (assert_item_country). القائمة تُفلتر (200 بلا
    خطأ)، وجلب جدول بلد آخر بالمعرّف مرفوض 403 برسالة عربية.
    """

    queryset = TaxTable.objects.all()
    serializer_class = TaxTableSerializer
    permission_map = {"list": HR_READ, "retrieve": HR_READ}

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        country = _company_country_or_none(request)
        if country is not None:
            queryset = queryset.filter(country=country)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        country = _company_country_or_none(request)
        if country is not None:
            try:
                assert_item_country(country, instance.country, "هذا الجدول الضريبي")
            except CountryFeatureError as exc:
                from rest_framework.exceptions import PermissionDenied

                raise PermissionDenied(str(exc)) from None
        return super().retrieve(request, *args, **kwargs)


class TaxTableVersionViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "tax_table_version"
    audit_fields = hr_audit_fields(TaxTableVersion)
    """إصدارات الجداول الضريبية — إضافة إصدار جديد فقط؛ لا حذف ولا تعديل
    جوهري على إصدار قائم."""

    queryset = TaxTableVersion.objects.select_related("tax_table").all()
    serializer_class = TaxTableVersionSerializer
    # لا تصفية بلد في الـqueryset: الكائن يُقرأ ثم يُفحص بلده (403 لا 404)،
    # والقائمة وحدها تُفلتر ببلد الشركة.
    company_field = "tax_table__country"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_company(self):
        # شركة الطلب — لتدقيق التغييرات وفحص البلد (لا لتصفية الـqueryset).
        return company_from_request(self.request)

    def get_queryset(self):
        # كل الإصدارات: الفحص بالبلد يقع على الكائن نفسه (403 لا 404).
        return TaxTableVersion.objects.select_related("tax_table").all()

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        country = _company_country_or_none(request)
        if country is not None:
            queryset = queryset.filter(tax_table__country=country)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def _assert_version_country(self, instance):
        country = _company_country_or_none(self.request)
        if country is None:
            return
        try:
            assert_item_country(country, instance.tax_table.country, "هذا الجدول الضريبي")
        except CountryFeatureError as exc:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(str(exc)) from None

    def retrieve(self, request, *args, **kwargs):
        self._assert_version_country(self.get_object())
        return super().retrieve(request, *args, **kwargs)

    def _assert_system_table_admin(self, verb):
        """جداول الضرائب عامة على كل الشركات (بلا شركة) — إدارتها للمشرف العام.

        الرسالة تشرح **لماذا** وماذا يفعل مدير الشركة، لأن أهم استخدام لها هو
        مرتبات ما قبل مارس ٢٠٢٤: جدول مارس ٢٠٢٤ لا يصلح لدورة أقدم (يخرج
        باستقطاع خاطئ لا يظهر)، والشركة لا تستطيع إضافة إصدار تاريخي بنفسها.
        """
        user = getattr(self.request, "user", None)
        if not (user and user.is_authenticated and user.is_superuser):
            raise PermissionDenied(
                f"جداول الضرائب عامة على كل الشركات، و{verb} إصدار ضريبي من صلاحية مشرف البرنامج وحده. "
                "مرتبات ما قبل مارس ٢٠٢٤ تحتاج إصدار جدول ضريبي تاريخي يغطي تلك الفترات: "
                "اطلب من مشرف البرنامج إضافته (بشرائحه وإعفائه القانوني وتاريخ سريانه)، "
                "لأن استخدام جدول مارس ٢٠٢٤ لدورة أقدم يُخرج استقطاعًا خاطئًا بلا رسالة خطأ."
            )

    def perform_create(self, serializer):
        self._assert_system_table_admin("إضافة")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        """الإصدار الضريبي غير قابل للتعديل: تمديده فوق إصدار لاحق يُنشئ
        تداخلًا، وتقصيره يفتح فجوة، والحذف يكسر إعادة احتساب فترة تاريخية."""
        self._assert_version_country(serializer.instance)
        raise DRFValidationError("إصدار الجدول الضريبي لا يُعدَّل بعد إنشائه — أضف إصدارًا جديدًا بتاريخ سريان.")

    def perform_destroy(self, instance):
        self._assert_version_country(instance)
        used = PayrollCycle.objects.filter(
            period_start__lte=instance.valid_to or date.max,
            period_end__gte=instance.valid_from,
        ).exists()
        if used:
            raise DRFValidationError("الإصدار مستخدم في دورة مرتبات — لا يُحذف؛ أضف إصدارًا جديدًا بدلًا منه.")
        # حذف إصدار عام يمسّ حساب مرتبات كل الشركات: مستخدم شركة واحدة
        # يحذفه فيختفي من إعادة احتساب فترة تاريخية لشركة أخرى.
        self._assert_system_table_admin("حذف")
        super().perform_destroy(instance)


class PayrollRuleSetViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "payroll_rule_set"
    audit_fields = hr_audit_fields(PayrollRuleSet)
    audit_label_field = "name"
    queryset = PayrollRuleSet.objects.all()
    serializer_class = PayrollRuleSetSerializer
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        country = self.request.query_params.get("country")
        if country:
            qs = qs.filter(country=country)
        return qs

    # قواعد المرتبات تحمل نسب التأمينات وحدودها لكل مرتبات الشركة:
    # تعديلها من مستخدم فرع يغيّر صافي كل الموظفين في كل الفروع.
    def perform_create(self, serializer):
        assert_company_wide_hr_config(self, "إضافة", "قواعد مرتبات")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        assert_company_wide_hr_config(self, "تعديل", "قواعد مرتبات")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_company_wide_hr_config(self, "حذف", "قواعد مرتبات")
        super().perform_destroy(instance)


# المفاتيح الأساسية مطلوبة؛ مفاتيح الأخطار اختيارية (حزم قديمة بلا أخطار).
REQUIRED_INSURANCE_KEYS = ("min_base", "max_base", "employee_rate", "employer_rate")
INSURANCE_KEYS = (
    "min_base",
    "max_base",
    "employee_rate",
    "employer_rate",
    "hazard_rate",
    "hazard_min_base",
    "hazard_max_base",
)


def _insurance_numbers(source, *, with_hazard=True):
    """أرقام التأمينات من إعدادات مجموعة القواعد كنصوص بمنزلتين عشريتين.

    مفاتيح الأخطار المهنية تُعرض لبلد له فرع أخطار منفصل (السعودية) فقط؛
    عرضها فارغة في شاشة مصر يوحي بفرع غير موجود في قانونها.
    """
    source = source if isinstance(source, dict) else {}
    numbers = {}
    for key in INSURANCE_KEYS if with_hazard else REQUIRED_INSURANCE_KEYS:
        raw = source.get(key)
        if raw in (None, ""):
            numbers[key] = ""
            continue
        try:
            numbers[key] = str(Decimal(str(raw)).quantize(Decimal("0.01")))
        except (InvalidOperation, TypeError, ValueError):
            numbers[key] = str(raw)
    return numbers


def _insurance_period_payload(ruleset, company):
    """فترة تأمينات واحدة كما تعرضها الشاشة — من نفس إعدادات المحرك."""
    configuration = ruleset.configuration if isinstance(ruleset.configuration, dict) else {}
    linked = ruleset.payrollcycle_set.count()
    components = PayrollComponent.objects.filter(
        company=company,
        method__in=(
            PayrollComponent.Method.EMPLOYEE_INSURANCE,
            PayrollComponent.Method.EMPLOYER_INSURANCE,
        ),
    ).values("id", "code", "name_ar", "method", "is_active")
    return {
        "id": ruleset.pk,
        "name": ruleset.name,
        "country": ruleset.country,
        "effective_from": ruleset.effective_from,
        "effective_to": ruleset.effective_to,
        "retirement_age": ruleset.retirement_age,
        "is_active": ruleset.is_active,
        "insurance": _insurance_numbers(
            configuration.get("insurance"), with_hazard=insurance_uses_live_pack(company.country)
        ),
        "insurance_expat": _insurance_numbers(
            configuration.get("insurance_expat"), with_hazard=insurance_uses_live_pack(company.country)
        ),
        "linked_cycles": linked,
        "locked": linked > 0,
        "components": list(components),
    }


class InsuranceSettingsView(APIView):
    """إعدادات التأمينات الاجتماعية كفترات سريان مؤرخة.

    الفترة هي PayrollRuleSet نفسه — نفس المصدر الذي يقرأه محرك الاحتساب
    (services._insurance_configuration_for)، فلا نسختان من الأرقام. حدود
    الأجر التأميني ونسبتا الموظف وصاحب العمل تُحفظ في configuration،
    والاحتساب يقرأ الفترة التي تقع فيها نهاية فترة الدورة لا آخر قيم.
    """

    permission_classes = [ModulePermission]
    permission_map = {
        "get": ("hr", "view"),
        "post": ("hr", "create"),
        "patch": ("hr", "edit"),
    }

    def _company(self, request):
        company = company_from_request(request)
        if company is None:
            raise DRFValidationError({"detail": "الشركة مطلوبة."})
        return company

    def _assert_company_wide(self, request, company, verb):
        from permissions.services import permission_is_company_wide

        if not permission_is_company_wide(request.user, company, "hr", verb):
            raise PermissionDenied(
                "إعدادات التأمينات على مستوى الشركة كلها — تحتاج صلاحية hr من دور عام غير مقيّد بفرع."
            )

    def _numbers_from(self, data, *, required):
        """تحقق من أرقام الفترة: غير سالبة، والحد الأقصى ≥ الأدنى، والنسب 0–100."""
        numbers = {}
        for key in INSURANCE_KEYS:
            raw = data.get(key)
            if raw in (None, ""):
                if required and key in REQUIRED_INSURANCE_KEYS:
                    raise DRFValidationError({key: "هذا الحقل مطلوب."})
                continue
            try:
                value = Decimal(str(raw))
            except (InvalidOperation, TypeError, ValueError):
                raise DRFValidationError({key: "أدخل رقمًا صحيحًا."}) from None
            if value < 0:
                raise DRFValidationError({key: "القيمة لا يمكن أن تكون سالبة."})
            numbers[key] = str(value)
        if "employee_rate" in numbers and Decimal(numbers["employee_rate"]) > 100:
            raise DRFValidationError({"employee_rate": "نسبة الموظف لا تزيد عن 100%."})
        if "employer_rate" in numbers and Decimal(numbers["employer_rate"]) > 100:
            raise DRFValidationError({"employer_rate": "نسبة صاحب العمل لا تزيد عن 100%."})
        if "min_base" in numbers and "max_base" in numbers:
            if Decimal(numbers["max_base"]) < Decimal(numbers["min_base"]):
                raise DRFValidationError({"max_base": "الحد الأقصى للأجر التأميني لا يقل عن الحد الأدنى."})
        # الأخطار المهنية: نسبة لا تزيد عن نسبة صاحب العمل، وحد أدنى لا يزيد عن الأقصى.
        if "hazard_rate" in numbers and "employer_rate" in numbers:
            if Decimal(numbers["hazard_rate"]) > Decimal(numbers["employer_rate"]):
                raise DRFValidationError({"hazard_rate": "نسبة الأخطار المهنية لا تزيد عن نسبة صاحب العمل الكلية."})
        if "hazard_min_base" in numbers and "hazard_max_base" in numbers:
            if Decimal(numbers["hazard_max_base"]) < Decimal(numbers["hazard_min_base"]):
                raise DRFValidationError({"hazard_max_base": "الحد الأقصى لأجر الأخطار لا يقل عن الحد الأدنى."})
        return numbers

    def _preview(self, request, company):
        """معاينة حصة الموظف والشركة لموظف في تاريخ — بنفس دالة المحرك."""
        from .services import calculate_component, insurance_config_for

        employee_id = request.query_params.get("employee")
        on = request.query_params.get("on") or clock_today()
        employee = Employee.objects.filter(company=company, pk=employee_id).first()
        if employee is None:
            return Response({"detail": "اختر موظفًا من الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        ruleset = (
            PayrollRuleSet.objects.filter(company=company, is_active=True, effective_from__lte=on)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on))
            .order_by("-effective_from")
            .first()
        )
        if ruleset is None:
            return Response(
                {"detail": "لا توجد فترة تأمينات سارية في هذا التاريخ."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        configuration = ruleset.configuration if isinstance(ruleset.configuration, dict) else {}
        # نفس مصدر المحرك: الحزمة الحية حيث تكون هي المرجع (السعودية)، وإلا
        # إعدادات الفترة المخزنة — وإلا عرضت الشاشة رقمًا يخالف القسيمة.
        insurance = insurance_config_for(company, employee, on_date=on, stored=configuration)
        components = {
            component.method: component
            for component in PayrollComponent.objects.filter(
                company=company,
                method__in=(
                    PayrollComponent.Method.EMPLOYEE_INSURANCE,
                    PayrollComponent.Method.EMPLOYER_INSURANCE,
                ),
            )
        }
        employee_component = components.get(PayrollComponent.Method.EMPLOYEE_INSURANCE)
        employer_component = components.get(PayrollComponent.Method.EMPLOYER_INSURANCE)
        if employee_component is None:
            return Response({"detail": "بند تأمينات الموظف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        rule_configuration = {"insurance": insurance}
        wage = employee.insurance_wage if employee.is_insured else Decimal("0")
        employee_share = calculate_component(
            employee_component, None, employee.basic_salary, 0, 0, 1, 0, rule_configuration, None, wage
        )
        employer_share = (
            calculate_component(
                employer_component, None, employee.basic_salary, 0, 0, 1, 0, rule_configuration, None, wage
            )
            if employer_component
            else Decimal("0")
        )
        minimum = Decimal(str(insurance.get("min_base") or 0))
        maximum = Decimal(str(insurance.get("max_base") or 0))
        base = min(max(wage, minimum), maximum) if wage > 0 else Decimal("0")

        def two_places(value):
            return str(Decimal(str(value)).quantize(Decimal("0.01")))

        return Response(
            {
                "employee": employee.pk,
                "employee_name": employee.full_name_ar,
                "on": on,
                "period_id": ruleset.pk,
                "insurance_wage": two_places(wage),
                "base": two_places(base),
                "min_base": two_places(minimum),
                "max_base": two_places(maximum),
                "employee_rate": two_places(insurance.get("employee_rate") or 0),
                "employer_rate": two_places(insurance.get("employer_rate") or 0),
                "employee_share": two_places(employee_share),
                "employer_share": two_places(employer_share),
                **(
                    {"hazard_rate": two_places(insurance.get("hazard_rate") or 0)}
                    if insurance.get("hazard_rate") not in (None, "")
                    else {}
                ),
                # بند ١١: تحذير فرق البدلات المستمرة خارج أجر الاشتراك. كان
                # محسوبًا في الخدمة ويظهر على ملف الموظف وحده، فشاشة معاينة
                # التأمينات تعرض قسطًا ناقصًا بلا أي إشارة.
                "wage_warning": insurance_wage_gap(
                    employee,
                    on_date=date.fromisoformat(on) if isinstance(on, str) else on,
                ),
            }
        )

    def get(self, request):
        company = self._company(request)
        if request.query_params.get("employee"):
            return self._preview(request, company)
        periods = [
            _insurance_period_payload(ruleset, company)
            for ruleset in PayrollRuleSet.objects.filter(company=company).order_by("-effective_from", "-id")
        ]
        today = clock_today()
        current = next(
            (
                period
                for period in periods
                if period["effective_from"] <= today
                and (period["effective_to"] is None or period["effective_to"] >= today)
            ),
            None,
        )
        return Response(
            {
                "company": company.pk,
                "country": company.country,
                "country_name_ar": "مصر" if company.country == "EG" else "السعودية",
                "current_id": current["id"] if current else None,
                "periods": periods,
            }
        )

    def post(self, request):
        company = self._company(request)
        self._assert_company_wide(request, company, "edit")
        data = request.data
        effective_from = data.get("effective_from")
        if not effective_from:
            raise DRFValidationError({"effective_from": "تاريخ بداية السريان مطلوب."})
        numbers = self._numbers_from(data, required=True)
        configuration = {"insurance": numbers}
        expat = data.get("insurance_expat")
        if isinstance(expat, dict) and any(str(expat.get(key) or "") != "" for key in INSURANCE_KEYS):
            configuration["insurance_expat"] = self._numbers_from(expat, required=False)
        name = (data.get("name") or "").strip() or f"تأمينات سارية من {effective_from}"
        ruleset = PayrollRuleSet(
            company=company,
            country=company.country,
            name=name,
            effective_from=effective_from,
            effective_to=data.get("effective_to") or None,
            retirement_age=int(data.get("retirement_age") or 60),
            configuration=configuration,
            is_active=True,
        )
        try:
            ruleset.full_clean()
            ruleset.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", None) or exc.messages) from None
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="create",
            resource_type="insurance_settings",
            object_id=ruleset.pk,
            label=ruleset.name,
            details={"effective_from": str(ruleset.effective_from), **numbers},
        )
        return Response(_insurance_period_payload(ruleset, company), status=status.HTTP_201_CREATED)

    def patch(self, request, period_id):
        company = self._company(request)
        self._assert_company_wide(request, company, "edit")
        ruleset = PayrollRuleSet.objects.filter(company=company, pk=period_id).first()
        if ruleset is None:
            return Response({"detail": "فترة التأمينات غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        locked = ruleset.payrollcycle_set.exists()
        if locked:
            # فترة استُخدمت في دورة: أرقامها تاريخ. يُسمح فقط بإغلاقها
            # (أو تقصير سريانها) حتى تُضاف فترة جديدة بعدها.
            changes_numbers = any(key in request.data for key in INSURANCE_KEYS) or any(
                key in request.data for key in ("effective_from", "retirement_age", "insurance_expat")
            )
            if changes_numbers:
                return Response(
                    {
                        "detail": "هذه الفترة مستخدمة في دورة مرتبات؛ أرقامها لا تُعدَّل بأثر رجعي. "
                        "أغلقها بتاريخ نهاية ثم أضف فترة جديدة بالنسب الجديدة."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        configuration = dict(ruleset.configuration) if isinstance(ruleset.configuration, dict) else {}
        numbers = dict(configuration.get("insurance") or {})
        numbers.update(self._numbers_from(request.data, required=False))
        configuration["insurance"] = numbers
        expat = request.data.get("insurance_expat")
        if isinstance(expat, dict) and any(str(expat.get(key) or "") != "" for key in INSURANCE_KEYS):
            merged = dict(configuration.get("insurance_expat") or {})
            merged.update(self._numbers_from(expat, required=False))
            configuration["insurance_expat"] = merged
        before = {
            "effective_from": ruleset.effective_from,
            "effective_to": ruleset.effective_to,
            "configuration": ruleset.configuration,
        }
        ruleset.configuration = configuration
        if request.data.get("effective_from"):
            ruleset.effective_from = request.data["effective_from"]
        if "effective_to" in request.data:
            ruleset.effective_to = request.data.get("effective_to") or None
        if request.data.get("retirement_age"):
            ruleset.retirement_age = int(request.data["retirement_age"])
        if request.data.get("name"):
            ruleset.name = request.data["name"]
        try:
            ruleset.full_clean()
            ruleset.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", None) or exc.messages) from None
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="insurance_settings",
            object_id=ruleset.pk,
            label=ruleset.name,
            details={
                "before": {key: str(value) for key, value in before.items()},
                "after": {
                    "effective_from": str(ruleset.effective_from),
                    "effective_to": str(ruleset.effective_to),
                    "insurance": configuration.get("insurance"),
                },
            },
        )
        return Response(_insurance_period_payload(ruleset, company))


TAX_BRACKET_LIMIT = 60


def _clean_bracket_groups(raw):
    """تحقق من مجموعات شرائح الضريبة القادمة من الشاشة.

    كل مجموعة: {"income_max": رقم أو null, "brackets": [{"up_to": رقم أو null, "rate": رقم}]}
    الشروط: النسب 0–100، حدود تصاعدية متزايدة، آخر شريحة مفتوحة، وحدود
    المجموعات تصاعدية وآخرها مفتوحة — وإلا رفض عربي واضح.
    """
    if not isinstance(raw, list) or not raw:
        raise DRFValidationError({"bracket_groups": "أضف شريحة واحدة على الأقل."})
    if len(raw) > TAX_BRACKET_LIMIT:
        raise DRFValidationError({"bracket_groups": "عدد الشرائح كبير جدًا."})
    groups = []
    previous_income_max = Decimal("-1")
    for index, group in enumerate(raw, start=1):
        if not isinstance(group, dict):
            raise DRFValidationError({"bracket_groups": f"المجموعة {index} غير صحيحة."})
        income_max = group.get("income_max")
        if income_max in (None, ""):
            income_max_value = None
        else:
            try:
                income_max_value = Decimal(str(income_max))
            except (InvalidOperation, TypeError, ValueError):
                raise DRFValidationError({"bracket_groups": f"حد الدخل في المجموعة {index} غير صحيح."}) from None
            if income_max_value <= 0 or income_max_value <= previous_income_max:
                raise DRFValidationError(
                    {"bracket_groups": f"حدود الدخل في المجموعات يجب أن تكون تصاعدية (المجموعة {index})."}
                )
            previous_income_max = income_max_value
        brackets = group.get("brackets")
        if not isinstance(brackets, list) or not brackets:
            raise DRFValidationError({"bracket_groups": f"المجموعة {index} بلا شرائح."})
        cleaned = []
        previous_up_to = Decimal("0")
        for position, bracket in enumerate(brackets, start=1):
            if not isinstance(bracket, dict):
                raise DRFValidationError({"bracket_groups": f"شريحة {position} في المجموعة {index} غير صحيحة."})
            try:
                rate = Decimal(str(bracket.get("rate")))
            except (InvalidOperation, TypeError, ValueError):
                raise DRFValidationError({"bracket_groups": f"نسبة شريحة {position} غير صحيحة."}) from None
            if rate < 0 or rate > 100:
                raise DRFValidationError({"bracket_groups": "نسبة الشريحة يجب أن تكون بين صفر و100."})
            up_to = bracket.get("up_to")
            if up_to in (None, ""):
                up_to_value = None
            else:
                try:
                    up_to_value = Decimal(str(up_to))
                except (InvalidOperation, TypeError, ValueError):
                    raise DRFValidationError({"bracket_groups": f"حد شريحة {position} غير صحيح."}) from None
                if up_to_value <= previous_up_to:
                    raise DRFValidationError({"bracket_groups": "حدود الشرائح يجب أن تكون تصاعدية."})
                previous_up_to = up_to_value
            cleaned.append({"up_to": None if up_to_value is None else str(up_to_value), "rate": str(rate)})
        if cleaned[-1]["up_to"] is not None:
            raise DRFValidationError(
                {"bracket_groups": f"آخر شريحة في المجموعة {index} يجب أن تكون مفتوحة (بلا حد أعلى)."}
            )
        groups.append(
            {
                "income_max": None if income_max_value is None else str(income_max_value),
                "brackets": cleaned,
            }
        )
    if groups[-1]["income_max"] is not None:
        raise DRFValidationError({"bracket_groups": "آخر مجموعة يجب أن تكون مفتوحة (بلا حد دخل أعلى)."})
    return groups


def _tax_version_payload(version, *, company, used_periods):
    """إصدار جدول ضريبي كما تعرضه الشاشة."""
    scoped = version.company_id is not None
    return {
        "id": version.pk,
        "scope": "company" if scoped else "global",
        "name_ar": version.tax_table.name_ar,
        "law_reference": version.tax_table.law_reference,
        "valid_from": version.valid_from,
        "valid_to": version.valid_to,
        "annual_personal_exemption": str(version.annual_personal_exemption),
        "bracket_groups": version.bracket_groups,
        "locked": bool(scoped and used_periods),
        "linked_cycles": used_periods,
    }


class TaxSettingsView(APIView):
    """إعدادات ضريبة المرتبات: إصدارات مؤرخة بشرائح قابلة للتعديل.

    الإصدارات العامة (المبذورة من حزمة البلد) مرجع لكل الشركات ولا
    يعدّلها إلا المشرف العام؛ وإصدار الشركة يتقدّم عليها ويعدّله مالك
    الشركة بتاريخ سريان جديد — والمحرك يقرأ إصدار الشركة إن وُجد.
    """

    permission_classes = [ModulePermission]
    permission_map = {
        "get": ("hr", "view"),
        "post": ("hr", "create"),
        "patch": ("hr", "edit"),
    }

    def _company(self, request):
        company = company_from_request(request)
        if company is None:
            raise DRFValidationError({"detail": "الشركة مطلوبة."})
        return company

    def _assert_company_wide(self, request, company, verb):
        from permissions.services import permission_is_company_wide

        if not permission_is_company_wide(request.user, company, "hr", verb):
            raise PermissionDenied("إعدادات الضريبة على مستوى الشركة كلها — تحتاج صلاحية hr من دور عام غير مقيّد بفرع.")

    def _table_for(self, company):
        from countries.services import get_tax_pack

        pack = get_tax_pack(company.country)
        if not pack["has_income_tax"]:
            raise DRFValidationError({"detail": "لا توجد ضريبة دخل على الرواتب في بلد الشركة."})
        table = TaxTable.objects.filter(code=pack["tax_table_code"], country=company.country).first()
        if table is None:
            raise DRFValidationError({"detail": "جدول الضريبة المبذور غير موجود؛ راجع إعداد الشركة."})
        return table

    def _used_periods(self, company, version):
        """هل يقع أي احتساب مرتبات للشركة داخل فترة الإصدار؟"""
        cycles = PayrollCycle.objects.filter(company=company)
        if version.valid_to:
            cycles = cycles.filter(period_end__gte=version.valid_from, period_end__lte=version.valid_to)
        else:
            cycles = cycles.filter(period_end__gte=version.valid_from)
        return cycles.count()

    def get(self, request):
        company = self._company(request)
        if request.query_params.get("employee"):
            return self._preview(request, company)
        table = self._table_for(company)
        versions = (
            TaxTableVersion.objects.filter(tax_table=table)
            .filter(Q(company__isnull=True) | Q(company=company))
            .order_by("-valid_from", "-id")
        )
        today = clock_today()
        payload = []
        current_id = None
        for version in versions:
            used = self._used_periods(company, version)
            item = _tax_version_payload(version, company=company, used_periods=used)
            payload.append(item)
            if (
                current_id is None
                and item["scope"] == "company"
                and version.valid_from <= today
                and (version.valid_to is None or version.valid_to >= today)
            ):
                current_id = version.pk
        if current_id is None:
            for item in payload:
                if (
                    item["scope"] == "global"
                    and item["valid_from"] <= today
                    and (item["valid_to"] is None or item["valid_to"] >= today)
                ):
                    current_id = item["id"]
                    break
        components = PayrollComponent.objects.filter(
            company=company, method=PayrollComponent.Method.PROGRESSIVE_TAX
        ).values("id", "code", "name_ar", "method", "is_active")
        return Response(
            {
                "company": company.pk,
                "country": company.country,
                "country_name_ar": "مصر" if company.country == "EG" else "السعودية",
                "current_id": current_id,
                "versions": payload,
                "components": list(components),
            }
        )

    def _preview(self, request, company):
        """ضريبة شهرية لموظف في تاريخ: تأمينات الموظف ثم الشرائح — بنفس المحرك."""
        from . import services as hr_services

        employee = Employee.objects.filter(company=company, pk=request.query_params.get("employee")).first()
        if employee is None:
            raise DRFValidationError({"detail": "اختر موظفًا من الشركة."})
        on = request.query_params.get("on") or clock_today()
        cycle = PayrollCycle.objects.filter(company=company, period_end=on).first()
        if cycle is None:
            cycle = (
                PayrollCycle.objects.filter(company=company, period_end__lte=on).order_by("-period_end").first()
                or PayrollCycle.objects.filter(company=company).order_by("period_end").first()
            )
        if cycle is None or cycle.rule_set_id is None:
            raise DRFValidationError({"detail": "أنشئ دورة مرتبات أولًا حتى تُحسب المعاينة بنفس قواعدها."})
        version = TaxTableVersion.effective_for(company.country, on, company=company)
        tax_config = version.tax_config()
        insurance = hr_services._insurance_configuration_for(cycle, employee)
        employee_component = PayrollComponent.objects.filter(
            company=company, method=PayrollComponent.Method.EMPLOYEE_INSURANCE
        ).first()
        insurance_share = Decimal("0")
        if employee_component is not None and employee.is_insured:
            insurance_share = hr_services.calculate_component(
                employee_component,
                None,
                employee.basic_salary,
                0,
                0,
                1,
                0,
                {"insurance": insurance},
                None,
                employee.insurance_wage,
            )
        monthly_base = max(Decimal("0"), employee.basic_salary - insurance_share)
        exemption = hr_services._config_decimal(tax_config, "annual_personal_exemption")
        annual_taxable = hr_services.annual_taxable_base(monthly_base, exemption)
        monthly_tax = hr_services.money(hr_services.annual_income_tax(annual_taxable, tax_config) / Decimal("12"))
        return Response(
            {
                "employee": employee.pk,
                "employee_name": employee.full_name_ar,
                "on": on,
                "version_id": version.pk,
                "scope": "company" if version.company_id else "global",
                "basic_salary": str(employee.basic_salary),
                "insurance_share": str(insurance_share),
                "monthly_taxable": str(monthly_base),
                "annual_taxable": str(annual_taxable),
                "annual_personal_exemption": str(exemption),
                "monthly_tax": str(monthly_tax),
            }
        )

    def post(self, request):
        company = self._company(request)
        self._assert_company_wide(request, company, "edit")
        table = self._table_for(company)
        data = request.data
        valid_from = data.get("valid_from")
        if not valid_from:
            raise DRFValidationError({"valid_from": "تاريخ بداية السريان مطلوب."})
        try:
            exemption = Decimal(str(data.get("annual_personal_exemption") or 0))
        except (InvalidOperation, TypeError, ValueError):
            raise DRFValidationError({"annual_personal_exemption": "أدخل رقمًا صحيحًا."}) from None
        if exemption < 0:
            raise DRFValidationError({"annual_personal_exemption": "الإعفاء لا يمكن أن يكون سالبًا."})
        version = TaxTableVersion(
            tax_table=table,
            company=company,
            valid_from=valid_from,
            valid_to=data.get("valid_to") or None,
            annual_personal_exemption=exemption,
            bracket_groups=_clean_bracket_groups(data.get("bracket_groups")),
        )
        try:
            version.full_clean()
            version.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", None) or exc.messages) from None
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="create",
            resource_type="tax_settings",
            object_id=version.pk,
            label=f"{table.name_ar} من {version.valid_from}",
            details={
                "valid_from": str(version.valid_from),
                "valid_to": str(version.valid_to),
                "exemption": str(version.annual_personal_exemption),
                "groups": len(version.bracket_groups or []),
            },
        )
        return Response(_tax_version_payload(version, company=company, used_periods=0), status=status.HTTP_201_CREATED)

    def patch(self, request, version_id):
        company = self._company(request)
        self._assert_company_wide(request, company, "edit")
        version = TaxTableVersion.objects.filter(pk=version_id).first()
        if version is None:
            return Response({"detail": "الإصدار غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        if version.company_id != company.pk:
            if version.company_id is None:
                return Response(
                    {"detail": "هذا إصدار عام مشترك بين الشركات؛ لا يُعدَّل من شاشة الشركة. أضف إصدارًا خاصًا بشركتك."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # 404 لا 403: «يخص شركة أخرى» يكشف وجود الإصدار لمن لا يملكه.
            return Response({"detail": "الإصدار غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        used = self._used_periods(company, version)
        if used:
            return Response(
                {
                    "detail": "هذا الإصدار مستخدم في احتساب مرتبات؛ لا تُعدَّل شرائحه بأثر رجعي. "
                    "أغلق سريانه وأضف إصدارًا جديدًا."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        before = {
            "valid_from": str(version.valid_from),
            "valid_to": str(version.valid_to),
            "exemption": str(version.annual_personal_exemption),
        }
        if request.data.get("valid_from"):
            version.valid_from = request.data["valid_from"]
        if "valid_to" in request.data:
            version.valid_to = request.data.get("valid_to") or None
        if request.data.get("annual_personal_exemption") not in (None, ""):
            try:
                exemption = Decimal(str(request.data["annual_personal_exemption"]))
            except (InvalidOperation, TypeError, ValueError):
                raise DRFValidationError({"annual_personal_exemption": "أدخل رقمًا صحيحًا."}) from None
            if exemption < 0:
                raise DRFValidationError({"annual_personal_exemption": "الإعفاء لا يمكن أن يكون سالبًا."})
            version.annual_personal_exemption = exemption
        if request.data.get("bracket_groups") is not None:
            version.bracket_groups = _clean_bracket_groups(request.data.get("bracket_groups"))
        try:
            version.full_clean()
            version.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(getattr(exc, "message_dict", None) or exc.messages) from None
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="tax_settings",
            object_id=version.pk,
            label=f"{version.tax_table.name_ar} من {version.valid_from}",
            details={
                "before": before,
                "after": {"valid_from": str(version.valid_from), "valid_to": str(version.valid_to)},
            },
        )
        return Response(_tax_version_payload(version, company=company, used_periods=0))


class PayrollCycleViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = PayrollCycle.objects.select_related("rule_set").all()
    serializer_class = PayrollCycleSerializer
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "calculate": ("hr", "post"),
        # معاينة الدورة ترجع صافي كل موظف: بيانات مرتّبات لا عرض موارد بشرية.
        "preview": HR_PAYROLL_READ,
        "send_to_review": ("hr", "post"),
        "approve": ("hr", "approve"),
        "post": ("hr", "post"),
        "pay": ("hr", "post"),
        # حالة الصرف (مستحق/مدفوع/متبقي) أرقام مرتّبات — قراءة فقط.
        "payment_status": HR_PAYROLL_READ,
        # الرجوع لمسودة يحتاج نفس صلاحية الاحتساب — لا صلاحية أعلى (قرار ٢٨/١٢).
        "revert_to_draft": ("hr", "post"),
        "reverse_payment": ("hr", "reverse"),
        "reverse_posting": ("hr", "reverse"),
        "payslips": HR_PAYROLL_READ,
        "payslips_print": HR_PAYROLL_READ,
        "payslips_register": HR_PAYROLL_READ,
        "bank_file": HR_PAYROLL_READ,
        # إلغاء خصم جزاء من الدورة يعدّل مرتبات الدورة قبل الصرف — كالاحتساب.
        "dismiss_disciplinary": ("hr", "post"),
    }

    def _assert_company_wide_cycle(self, verb):
        """الدورة مستند شركة لا فرع: تُرحَّل لكل فروع الشركة قيودًا منفصلة.

        مستخدم مقيّد بفرع يشغّلها يعني احتساب/اعتماد/ترحيل مرتبات فرع آخر
        إلى الدفتر وصرفها من خزينته. يراها في القائمة كما هو مقصود،
        ويشغّلها صاحب صلاحية كل الفروع.
        """
        if not can_view_all_branches(self.request.user, self.get_company()):
            raise PermissionDenied(f"{verb} دورة المرتبات يحتاج صلاحية كل الفروع — الدورة مستند على مستوى الشركة.")

    def perform_create(self, serializer):
        self._assert_company_wide_cycle("إنشاء")
        company = self.get_company()
        if company is not None:
            cycle = serializer.save(company=company, created_by=self.request.user)
        else:
            cycle = serializer.save(created_by=self.request.user)
        log_model_change(
            instance=cycle,
            fields=_PAYROLL_CYCLE_AUDIT_FIELDS,
            action="create",
            resource_type="payroll_cycle",
            user=self.request.user,
            company=cycle.company,
            label=_payroll_cycle_label(cycle),
        )

    def perform_update(self, serializer):
        # تعديل بيانات الدورة نفسها (الفترة/تاريخ الصرف/القواعد) كان بلا
        # أثر: تتغير بيانات الدورة قبل الترحيل ولا يعرف أحد من عدّلها.
        # والدورة مستند شركة: تعديلها من مستخدم فرع يمسّ مرتبات كل الفروع.
        self._assert_company_wide_cycle("تعديل")
        before = audit_values(serializer.instance, _PAYROLL_CYCLE_AUDIT_FIELDS)
        cycle = serializer.save()
        log_model_change(
            instance=cycle,
            fields=_PAYROLL_CYCLE_AUDIT_FIELDS,
            action="update",
            resource_type="payroll_cycle",
            user=self.request.user,
            company=cycle.company,
            label=_payroll_cycle_label(cycle),
            before=before,
        )

    def perform_destroy(self, instance):
        self._assert_company_wide_cycle("حذف")
        cycle_id, company, label = instance.pk, instance.company, _payroll_cycle_label(instance)
        # دورة مرحّلة لها ترحيلات وقيد محمي: الرسالة العربية بدل ProtectedError ٥٠٠.
        from django.db.models.deletion import ProtectedError

        from rest_framework.exceptions import ValidationError as DRFValidationError

        try:
            instance.delete()
        except ProtectedError:
            raise DRFValidationError(
                {
                    "detail": "لا يمكن حذف دورة مرتبات مرحّلة — لها ترحيلات وقيد. "
                    "اعكس الدورة أو ألغِ ترحيلها بقيد عكسي بدل الحذف."
                }
            ) from None
        log_model_change(
            instance=instance,
            fields=_PAYROLL_CYCLE_AUDIT_FIELDS,
            action="delete",
            resource_type="payroll_cycle",
            user=self.request.user,
            company=company,
            object_id=cycle_id,
            label=label,
        )

    def get_queryset(self):
        # الدورة نفسها بلا فرع — تُرحَّل لكل فرع على حدة (PayrollPosting).
        # مع فرع نشط: تُرى الدورات غير المرحّلة بعد (بلا ترحيلات) +
        # المرحّلة إلى هذا الفرع؛ وتُخفى المرحّلة إلى فروع أخرى فقط.
        qs = super().get_queryset()
        branch = self.get_active_branch()
        if branch is None:
            return qs
        return qs.filter(Q(postings__isnull=True) | Q(postings__branch=branch)).distinct()

    @_service_error
    @action(detail=True, methods=["post"])
    def calculate(self, request, pk=None):
        self._assert_company_wide_cycle("احتساب")
        cycle = self.get_object()
        # مصر-٥: تأكيد صريح على الاحتساب بأرقام تأمينات سنة سابقة
        # (carried_forward) يصل من الشاشة ويُسجَّل في التدقيق.
        confirm = request.data.get("confirm_carried_forward_insurance") if hasattr(request, "data") else None
        result = calculate_payroll_cycle(
            cycle.pk,
            actor=request.user,
            confirm_carried_forward_insurance=confirm is True or str(confirm).lower() in ("1", "true", "yes"),
        )
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"], url_path="dismiss-disciplinary")
    def dismiss_disciplinary(self, request, pk=None):
        """إلغاء خصم جزاء من الدورة: يفضل في سجل الجزاء ويُشال من المرتب."""
        from .services import dismiss_disciplinary_line

        self._assert_company_wide_cycle("إلغاء خصم جزاء")
        cycle = self.get_object()
        line_id = request.data.get("line")
        if not line_id:
            raise DRFValidationError({"line": "حدد سطر خصم الجزاء."})
        return Response(dismiss_disciplinary_line(cycle.pk, line_id, actor=request.user))

    @_service_error
    @action(detail=True, methods=["post"], url_path="preview")
    def preview(self, request, pk=None):
        """معاينة احتساب بلا حفظ — نفس المحرك داخل معاملة تُلغى."""
        cycle = self.get_object()
        return Response(preview_payroll_cycle(cycle.pk, actor=request.user))

    @_service_error
    @action(detail=True, methods=["post"])
    def send_to_review(self, request, pk=None):
        self._assert_company_wide_cycle("إرسال")
        cycle = send_cycle_to_review(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        self._assert_company_wide_cycle("اعتماد")
        cycle = approve_cycle(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        self._assert_company_wide_cycle("ترحيل")
        cycle = self.get_object()
        result = post_payroll_cycle(cycle.pk, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        self._assert_company_wide_cycle("صرف")
        cycle = self.get_object()
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("treasury_account مطلوب.")
        # صرف جزئي (قرار أحمد ٢٨/١٢/٢٠٢٦): المبلغ والتاريخ اختياريان —
        # غيابهما = صرف المتبقي بتاريخ الدورة، والحاضر لا يزيد عن المتبقي.
        result = pay_payroll_cycle(
            cycle.pk,
            treasury_account_id,
            actor=request.user,
            branch_scope=_document_branch(request, self.get_company()),
            amount=request.data.get("amount"),
            payment_date=request.data.get("payment_date"),
        )
        return Response(result)

    @_service_error
    @action(detail=True, methods=["get"], url_path="payment-status")
    def payment_status(self, request, pk=None):
        """حالة الصرف: المستحق · المدفوع · المتبقي · الدفعات.

        الشاشة تعرض «المتبقي» قبل أي دفعة وبعدها، وزر الصرف ما يظهرش لو
        الدورة اتصرفت بالكامل.
        """
        cycle = self.get_object()
        payments = [
            {
                "id": payment.pk,
                "amount": str(payment.amount),
                "payment_date": payment.payment_date.isoformat(),
                "treasury_account": payment.treasury_account_id,
                "treasury_transaction": payment.treasury_transaction_id,
                "journal_entry": payment.journal_entry_id,
                "reversed": payment.reversal_transaction_id is not None,
            }
            for payment in cycle.payments.select_related("treasury_account").all()
        ]
        return Response(
            {
                "cycle": cycle.pk,
                "status": cycle.status,
                "due": str(payroll_cycle_due(cycle)),
                "paid": str(payroll_cycle_paid_total(cycle)),
                "remaining": str(payroll_cycle_remaining(cycle)),
                "payments": payments,
            }
        )

    @_service_error
    @action(detail=True, methods=["post"], url_path="revert-to-draft")
    def revert_to_draft(self, request, pk=None):
        """إرجاع الدورة لمسودة للتعديل — الصرف هو الفيصل لا الترحيل.

        بلا صرف: يُعكس القيد (لو مرحّل) وتُمسح نتائج الاحتساب وتعود مسودة،
        وكله في سجل التدقيق. بعد الصرف: يُرفض برسالة صريحة.
        """
        from .services import revert_payroll_cycle_to_draft

        self._assert_company_wide_cycle("إرجاع")
        cycle = revert_payroll_cycle_to_draft(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_payment(self, request, pk=None):
        self._assert_company_wide_cycle("عكس صرف")
        cycle = self.get_object()
        result = reverse_payroll_payment(cycle.pk, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_posting(self, request, pk=None):
        self._assert_company_wide_cycle("عكس ترحيل")
        cycle = self.get_object()
        result = reverse_payroll_posting(
            cycle.pk, actor=request.user, entry_date=request.data.get("entry_date") or None
        )
        return Response(result)

    # ————— قسائم الرواتب وملف التحويل البنكي —————

    def _payslip_scope(self):
        """الفرع النشط يضيّق القسائم والتحويل: مستخدم فرع لا يرى قسائم
        فرع آخر ولا يُنزل أرقامه البنكية."""
        return self.get_active_branch()

    def _require_calculated(self, cycle):
        if cycle.status == PayrollCycle.Status.DRAFT:
            raise DRFValidationError("دورة بلا احتساب: احسب الدورة أولًا لتظهر القسائم.")

    @_service_error
    @action(detail=True, methods=["get"])
    def payslips(self, request, pk=None):
        cycle = self.get_object()
        self._require_calculated(cycle)
        employee_id = request.query_params.get("employee")
        department_id = request.query_params.get("department")
        payload = payslips_payload(
            cycle,
            branch=self._payslip_scope(),
            employee_id=int(employee_id) if employee_id else None,
            department_id=int(department_id) if department_id else None,
        )
        return Response(payload)

    @_service_error
    @action(detail=True, methods=["get"], url_path="payslips/print")
    def payslips_print(self, request, pk=None):
        """صفحة القسائم للطباعة/الحفظ PDF — نفس بيانات الشاشة بلا محرك ثانٍ."""
        cycle = self.get_object()
        self._require_calculated(cycle)
        employee_id = request.query_params.get("employee")
        department_id = request.query_params.get("department")
        payload = payslips_payload(
            cycle,
            branch=self._payslip_scope(),
            employee_id=int(employee_id) if employee_id else None,
            department_id=int(department_id) if department_id else None,
        )
        html = render_to_string("hr/payslip_print.html", payload, request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @_service_error
    @action(detail=True, methods=["get"], url_path="payslips/register")
    def payslips_register(self, request, pk=None):
        """كشف المرتبات المجمّع للطباعة/PDF — نفس أرقام القسيمة، جدول واحد.

        لكل موظف سطر، ورأس الجدول يتكرر كل صفحة، وصف إجماليات في الآخر.
        مصدر الأرقام `payslip_register_payload` المبنية على `payslip_rows`
        نفسها، فلا رقم يختلف بين الكشف والقسيمة.
        """
        from .payslips import payslip_register_payload

        cycle = self.get_object()
        self._require_calculated(cycle)
        employee_id = request.query_params.get("employee")
        department_id = request.query_params.get("department")
        payload = payslip_register_payload(
            cycle,
            branch=self._payslip_scope(),
            employee_id=int(employee_id) if employee_id else None,
            department_id=int(department_id) if department_id else None,
        )
        html = render_to_string("hr/payslip_register.html", payload, request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @_service_error
    @action(detail=True, methods=["get"], url_path="bank-file")
    def bank_file(self, request, pk=None):
        """ملف تحويل بنكي للدورة: Excel أو CSV، من دورة معتمدة على الأقل."""
        cycle = self.get_object()
        self._require_calculated(cycle)
        # اسم المعامل `file` لا `format`: `format` محجوز في DRF لاختيار
        # الـ renderer، و?format=csv يُحوَّل إلى 404 قبل أن تصل الطلب.
        file_format = (request.query_params.get("file") or "xlsx").lower()
        if file_format not in ("xlsx", "csv", "json"):
            raise DRFValidationError({"file": "الصيغة المدعومة xlsx أو csv (أو json للمعاينة)."})
        department_id = request.query_params.get("department")
        employee_id = request.query_params.get("employee")
        data = bank_transfer_rows(
            cycle,
            branch=self._payslip_scope(),
            department_id=int(department_id) if department_id else None,
            employee_id=int(employee_id) if employee_id else None,
        )
        if file_format == "json":
            # معاينة الشاشة: صفوف وما استُبعد وأسبابه — لا ملف.
            # الرقم كاملًا لا يخرج في المعاينة: من يفتح الشاشة قبل الاعتماد
            # يرى آخر ٤ خانات فقط (كالقسيمة)، والملف الكامل لا يُنشأ إلا من
            # دورة معتمدة. ولكل معاينة أثر تدقيق كالتنزيل: من نظر إلى
            # أرقام حسابات الموظفين ومتى.
            preview = {
                **data,
                "rows": [{**row, "reference": mask_account(row.get("reference"))} for row in data["rows"]],
                "masked": True,
            }
            log_model_change(
                instance=cycle,
                fields=_PAYROLL_CYCLE_AUDIT_FIELDS,
                action="export",
                resource_type="payroll_cycle",
                user=request.user,
                company=cycle.company,
                label=_payroll_cycle_label(cycle),
                details={
                    "format": "json",
                    "preview": True,
                    "rows": data["count"],
                    "total": data["total"],
                    "excluded": len(data["problems"]),
                },
            )
            return Response(preview)
        if cycle.status not in BANK_FILE_STATUSES:
            raise DRFValidationError(
                "ملف التحويل البنكي يُنشأ من دورة معتمدة على الأقل؛ اعتمد الدورة أولًا حتى لا يخرج ملف بأموال لم تُعتمد."
            )
        log_model_change(
            instance=cycle,
            fields=_PAYROLL_CYCLE_AUDIT_FIELDS,
            action="export",
            resource_type="payroll_cycle",
            user=request.user,
            company=cycle.company,
            label=_payroll_cycle_label(cycle),
            details={
                "format": file_format,
                "rows": data["count"],
                "total": data["total"],
                "excluded": len(data["problems"]),
            },
        )
        stem = f"bank-transfer-{cycle.pk}-{cycle.period_start:%Y%m}"
        if file_format == "csv":
            response = HttpResponse(
                bank_csv(data).encode("utf-8-sig"),
                content_type="text/csv; charset=utf-8",
            )
            response["Content-Disposition"] = f'attachment; filename="{stem}.csv"'
            return response
        buf = bank_workbook(data)
        response = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="{stem}.xlsx"'
        return response


class PayrollLiabilitySettlementViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "payroll_settlement"
    audit_fields = hr_audit_fields(PayrollLiabilitySettlement)
    audit_branch_path = "treasury_account__branch"
    queryset = PayrollLiabilitySettlement.objects.select_related("treasury_account").all()
    serializer_class = PayrollLiabilitySettlementSerializer
    # فرع التسوية = فرع حساب الخزينة الذي خرج منه المبلغ (التسوية نفسها
    # بلا حقل فرع) — نفس نمط حركات الخزينة (treasury_account__branch).
    branch_field = "treasury_account__branch"
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "post"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "available_balance": HR_PAYROLL_READ,
        # شاشة التسويات بتقرأ `dues` قبل أي إدخال — بلا مفتاح هنا كان الـ
        # permission_map بيرفضها 403 حتى للـadmin فتظهر الشاشة فاضية.
        "dues": HR_PAYROLL_READ,
        "reverse": ("hr", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @action(detail=False, methods=["get"], url_path="available-balance")
    def available_balance(self, request):
        company = self.get_company()
        if company is None:
            return Response({"available_balance": "0.00"})
        # رصيد فرع المستخدم وحده؛ الشركة كلها لمدير الشركة/branch:all.
        return Response(
            {
                "available_balance": str(available_liability_balance(company, branch_from_request(request))),
            }
        )

    def perform_update(self, serializer):
        """التسوية حركة خزينة مرحّلة: تعديل مبلغها يفصل السجل عن القيد."""
        raise DRFValidationError("تسوية التزام المرتبات لا تُعدَّل بعد إنشائها — اعكسها وأنشئ تسوية جديدة.")

    def perform_destroy(self, instance):
        """حذف التسوية يحرّر رصيد 2200 ظاهريًا لصرف آخر بلا أثر مقابل."""
        raise DRFValidationError("تسوية التزام المرتبات لا تُحذف — اعكسها؛ حركة الخزينة وقيد 2200 يبقيان.")

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        treasury_account_id = request.data.get("treasury_account")
        amount = request.data.get("amount")
        settlement_date = request.data.get("settlement_date")
        cycle_id = request.data.get("cycle")
        if not treasury_account_id or amount is None or not settlement_date:
            raise DRFValidationError("treasury_account و amount و settlement_date مطلوبة.")
        treasury_account = _scoped_treasury_account(company, treasury_account_id)
        cycle = None
        if cycle_id:
            try:
                cycle = PayrollCycle.objects.get(pk=cycle_id, company=company)
            except PayrollCycle.DoesNotExist:
                raise DRFValidationError("الدورة غير موجودة.") from None
        liability = (request.data.get("liability") or "net").strip()
        if liability in ("tax", "insurance"):
            # سداد الجهة: مستند مستقل بسقف مستحق الحساب (2110/2210).
            settlement = settle_entity_liability(
                company=company,
                treasury_account=treasury_account,
                liability=liability,
                amount=Decimal(str(amount)),
                settlement_date=settlement_date,
                description=request.data.get("description") or "",
                created_by=request.user,
                branch=branch_from_request(request),
                # جديد-م3: الدورة المرسلة تُخصَّص على سداد الجهة أيضًا —
                # كانت تُقرأ من الطلب ثم تُسقَط فيبقى السداد بلا شهر.
                cycle=cycle,
            )
            return Response(self.get_serializer(settlement).data, status=status.HTTP_201_CREATED)
        if liability != "net":
            raise DRFValidationError("liability يجب أن تكون net أو tax أو insurance.")
        settlement = settle_payroll_liability(
            company=company,
            treasury_account=treasury_account,
            amount=Decimal(str(amount)),
            settlement_date=settlement_date,
            cycle=cycle,
            description=request.data.get("description") or "",
            created_by=request.user,
            branch=branch_from_request(request),
        )
        return Response(
            self.get_serializer(settlement).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=["get"])
    def dues(self, request):
        """مستحق الجهة لكل حساب على حدة (2110/2210) — للسقف المعروض في الشاشة."""
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        return Response(payroll_entity_dues(company, branch_from_request(request)))

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        settlement = reverse_liability_settlement(
            self.get_object().pk, actor=request.user, branch=branch_from_request(request)
        )
        return Response(self.get_serializer(settlement).data)


class InsuranceAuthorityViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """جهات التأمينات لكل شركة — جدول صغير يربطه المستند بدل النص الحر."""

    audit_resource_type = "insurance_authority"
    audit_fields = hr_audit_fields(InsuranceAuthority)
    queryset = InsuranceAuthority.objects.all()
    serializer_class = InsuranceAuthoritySerializer
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "post"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def _clear_other_defaults(self, company, instance_pk=None):
        others = InsuranceAuthority.objects.filter(company=company, is_default=True)
        if instance_pk is not None:
            others = others.exclude(pk=instance_pk)
        others.update(is_default=False)

    def perform_create(self, serializer):
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        if serializer.validated_data.get("is_default"):
            self._clear_other_defaults(company)
        serializer.save(company=company)

    def perform_update(self, serializer):
        if serializer.validated_data.get("is_default"):
            self._clear_other_defaults(serializer.instance.company, serializer.instance.pk)
        serializer.save()

    def perform_destroy(self, instance):
        """جهة عليها مستندات لا تُحذف: المستندات تشير إليها ويجب أن تُقرأ."""
        if instance.settlements.exists():
            raise DRFValidationError("هذه الجهة عليها مستندات سداد — عطّلها بدل حذفها.")
        instance.delete()


class InsuranceSettlementViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مستندات سداد تأمينات الموظفين للجهة: إنشاء لقطة الشهر ثم السداد.

    المستند واحد لكل (شركة، جهة، شهر)، والسداد من خزينة/بنك مختار:
    مدين ٢٢١٠ / دائن الخزينة. الإلغاء يعكس ولا يحذف.
    """

    audit_resource_type = "insurance_settlement"
    audit_fields = hr_audit_fields(InsuranceSettlement)
    queryset = InsuranceSettlement.objects.select_related(
        "authority", "treasury_account", "treasury_transaction__journal_entry", "journal_entry"
    ).prefetch_related("payments")
    serializer_class = InsuranceSettlementSerializer
    permission_map = {
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "preview": HR_PAYROLL_READ,
        "dues": HR_PAYROLL_READ,
        "create": ("hr", "post"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "pay": ("hr", "post"),
        "cancel": ("hr", "reverse"),
        "cancel_payment": ("hr", "reverse"),
        "destroy": ("hr", "delete"),
    }

    def perform_update(self, serializer):
        raise DRFValidationError("مستند سداد التأمينات لا يُعدَّل بعد إنشائه — ألغِه وأنشئ مستندًا جديدًا.")

    def perform_destroy(self, instance):
        """الحذف يمحو أثر سداد وقيوده — الإلغاء بالعكس هو المسار."""
        raise DRFValidationError("مستند سداد التأمينات لا يُحذف — ألغِه؛ القيود تبقى في الدفتر.")

    def _authority_from_request(self, company, value):
        if value in (None, ""):
            return None
        try:
            return InsuranceAuthority.objects.get(pk=value, company=company)
        except (InsuranceAuthority.DoesNotExist, ValueError, TypeError):
            raise DRFValidationError("الجهة غير موجودة لهذه الشركة.") from None

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        settlement = create_insurance_settlement(
            company,
            period_key=request.data.get("period_key") or "",
            authority=self._authority_from_request(company, request.data.get("authority")),
            user=request.user,
            notes=request.data.get("notes") or "",
        )
        return Response(self.get_serializer(settlement).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"])
    def preview(self, request):
        """معاينة الشهر قبل الحفظ: حصتا الموظف وصاحب العمل والإجمالي."""
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        authority = self._authority_from_request(company, request.query_params.get("authority"))
        return Response(
            preview_insurance_settlement(company, request.query_params.get("period_key") or "", authority=authority)
        )

    @action(detail=False, methods=["get"])
    def dues(self, request):
        """المتبقي للجهة: رصيد ٢٢١٠ وما يقابله مستندات مفتوحة."""
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        return Response(insurance_settlement_dues(company, branch_from_request(request)))

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """سداد المستند: {amount, treasury_account, payment_date, note}."""
        settlement = self.get_object()
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("حساب الخزينة مطلوب — السداد من خزينة أو بنك.")
        treasury_account = _scoped_treasury_account(settlement.company, treasury_account_id)
        updated = pay_insurance_settlement(
            settlement,
            amount=request.data.get("amount"),
            treasury_account=treasury_account,
            payment_date=request.data.get("payment_date"),
            user=request.user,
            note=request.data.get("note") or "",
        )
        return Response(self.get_serializer(updated).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء المستند كله: عكس دفعاته ووسمه ملغيًا — بلا حذف."""
        settlement = cancel_insurance_settlement(
            self.get_object(), reason=request.data.get("reason"), user=request.user
        )
        return Response(self.get_serializer(settlement).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="cancel-payment")
    def cancel_payment(self, request, pk=None):
        """إلغاء دفعة واحدة: {payment, reason}."""
        settlement = self.get_object()
        payment_id = request.data.get("payment")
        payment = settlement.payments.filter(pk=payment_id).first()
        if payment is None:
            raise DRFValidationError("الدفعة غير موجودة على هذا المستند.")
        cancel_insurance_settlement_payment(payment, reason=request.data.get("reason"), user=request.user)
        settlement.refresh_from_db()
        return Response(self.get_serializer(settlement).data)


class LeavePolicyView(APIView):
    """سياسة الإجازات للشركة — قراءة/تعديل (مفردة لكل شركة)."""

    permission_classes = [ModulePermission]
    permission_map = {
        "view": ("hr", "view"),
        "edit": ("hr", "edit"),
    }

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(LeavePolicySerializer(leave_policy_for(company)).data)

    def put(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        # سياسة الإجازات أساس رصيد كل الموظفين في كل الفروع — دور فرعي
        # لا يغيّرها ولو حمل hr:edit داخل فرعه.
        from permissions.services import permission_is_company_wide

        if not permission_is_company_wide(request.user, company, "hr", "edit"):
            return Response(
                {"detail": "سياسة الإجازات على مستوى الشركة كلها — تعديلها يحتاج صلاحية hr من دور عام."},
                status=status.HTTP_403_FORBIDDEN,
            )
        policy = leave_policy_for(company)
        before = {
            "annual_days": policy.annual_days,
            "sick_days": policy.sick_days,
            "emergency_days": policy.emergency_days,
            # HR-13: تفعيل الترحيل قرار مالي على كل الأرصدة — يُسجَّل في
            # التدقيق مع بقية السياسة، وإلا تغيّر بلا أثر يفسّره.
            "carryover_max_days": policy.carryover_max_days,
            "carryover_start_year": policy.carryover_start_year,
            "cap_applies_to_settlement": policy.cap_applies_to_settlement,
            "long_service_annual_days": policy.long_service_annual_days,
        }
        serializer = LeavePolicySerializer(policy, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        # تعديل السياسة ينشئ **إصدارًا جديدًا بتاريخ اليوم** ولا يمسّ ماضيها:
        # الصف الوحيد كان يُعدَّل فيُعاد حساب السنوات الماضية بالرقم الجديد
        # (مرحّل ٨٠ ← ١٢٥ عند رفع الاستحقاق ٢١→٣٠). الإصدار الساري اليوم
        # يُحدَّث في مكانه (لا نسختان بنفس التاريخ).
        from core.clock import today as clock_today

        from .models import LeavePolicy

        effective_today = clock_today()
        if policy.effective_from < effective_today:
            policy = LeavePolicy.objects.create(
                company=company,
                effective_from=effective_today,
                annual_days=policy.annual_days,
                sick_days=policy.sick_days,
                emergency_days=policy.emergency_days,
                carryover_max_days=policy.carryover_max_days,
                carryover_start_year=policy.carryover_start_year,
                cap_applies_to_settlement=policy.cap_applies_to_settlement,
                long_service_years=policy.long_service_years,
                long_service_annual_days=policy.long_service_annual_days,
                long_service_age=policy.long_service_age,
                sick_paid_days_first=policy.sick_paid_days_first,
                sick_first_rate=policy.sick_first_rate,
                sick_paid_days_second=policy.sick_paid_days_second,
                sick_second_rate=policy.sick_second_rate,
            )
            serializer = LeavePolicySerializer(policy, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
        serializer.save()
        # سياسة الإجازات أساس رصيد كل الموظفين، وتعديلها كان يمر بلا سجل
        # تدقيق (الشاشة APIView لا يمر عليها HrAuditMixin).
        from audit.services import log_action

        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="leave_policy",
            object_id=policy.pk,
            label="سياسة الإجازات",
            details={
                "version_effective_from": str(policy.effective_from),
                "before": {key: str(value) for key, value in before.items()},
                "after": {
                    "annual_days": str(policy.annual_days),
                    "sick_days": str(policy.sick_days),
                    "emergency_days": str(policy.emergency_days),
                    "carryover_max_days": None if policy.carryover_max_days is None else str(policy.carryover_max_days),
                    "carryover_start_year": policy.carryover_start_year,
                    "cap_applies_to_settlement": policy.cap_applies_to_settlement,
                },
            },
        )
        # HR-15: تغيير الاستحقاق ليس تعديلًا صامتًا — رفعًا أو خفضًا
        # (إجازات-٣: الخفض كان يمر بلا تحذير أصلًا). منذ صارت السياسة
        # مؤرخة، التغيير يسري من تاريخ اليوم ولا يعيد كتابة السنوات
        # الماضية؛ التحذير يوضّح من أين يسري، ويبقى بلا منع.
        warnings = []
        for key, label, old_value, new_value in (
            ("annual_days", "الاستحقاق السنوي للسنوية", before["annual_days"], policy.annual_days),
            ("sick_days", "الاستحقاق السنوي للمرضية", before["sick_days"], policy.sick_days),
            ("emergency_days", "الاستحقاق السنوي للعارضة", before["emergency_days"], policy.emergency_days),
            (
                "long_service_annual_days",
                "الاستحقاق السنوي بعد سنوات الخدمة",
                before["long_service_annual_days"],
                policy.long_service_annual_days,
            ),
            ("carryover_max_days", "سقف ترحيل الإجازة", before["carryover_max_days"], policy.carryover_max_days),
        ):
            if old_value is None and new_value is None:
                continue
            if old_value is None:
                # بلا سقف ← سقف: خفض فعلي للمرحَّل ولو لم يوجد رقم قديم.
                warnings.append(
                    f"فرضت {label} ({new_value}) بعد أن كان بلا سقف. يسري الإصدار الجديد من "
                    f"{policy.effective_from}، والسنوات الماضية تبقى بالقواعد التي كانت سارية وقتها."
                )
                continue
            if new_value is None:
                warnings.append(
                    f"ألغيت {label} (كان {old_value}) وصار الترحيل بلا سقف. يسري الإصدار الجديد من "
                    f"{policy.effective_from}، والسنوات الماضية تبقى بالقواعد التي كانت سارية وقتها."
                )
                continue
            if Decimal(str(new_value)) != Decimal(str(old_value)):
                verb = "رفعت" if Decimal(str(new_value)) > Decimal(str(old_value)) else "خفّضت"
                warnings.append(
                    f"{verb} {label} من {old_value} إلى {new_value}. يسري الإصدار الجديد من "
                    f"{policy.effective_from}، والسنوات الماضية تبقى بالقواعد التي كانت سارية وقتها؛ "
                    "بدل الإجازة في تسوية نهاية الخدمة يُحسب على المتراكم من الإصدارات."
                )
            elif Decimal(str(new_value)) < Decimal(str(old_value)):
                # التخفيض كان يمر صامتًا (إجازات-3): يقلّل أرصدة قائمة
                # وبدل نهاية الخدمة من تاريخ الإصدار، فيلزم تنبيه صريح.
                warnings.append(
                    f"خفّضت {label} من {old_value} إلى {new_value}. يسري الإصدار الجديد من "
                    f"{policy.effective_from}، والسنوات الماضية تبقى بالقواعد التي كانت سارية وقتها؛ "
                    "الأرصدة وبدل الإجازة في تسوية نهاية الخدمة من هذا التاريخ يُحسبان على الرقم الأقل."
                )
        return Response({**serializer.data, "warnings": warnings})


class EmployeeBonusViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مكافآت الموظفين — سجلات فقط، لا ترحّل قيودًا ولا تصرف تلقائيًا."""

    audit_resource_type = "employee_bonus"
    audit_fields = hr_audit_fields(EmployeeBonus)
    audit_branch_path = "employee__branch"
    audit_label_field = "reason"

    queryset = EmployeeBonus.objects.select_related("employee").all()
    serializer_class = EmployeeBonusSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        # الشركة عبر الموظف — لا حقل company في النموذج.
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        bonus = serializer.save(created_by=self.request.user)
        self.log_audit("create", bonus)

    def perform_destroy(self, instance):
        """المكافأة المرتبطة بمستند صرف أو مرتب لا تُحذف — تُفصل أولًا."""
        for relation in instance._meta.related_objects:
            if relation.related_model.objects.filter(**{relation.field.name: instance}).exists():
                raise DRFValidationError("لا تُحذف المكافأة بعد ارتباطها بمستند صرف أو مرتب؛ افصل الارتباط أولًا.")
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise DRFValidationError(
                "لا تُحذف المكافأة لارتباطها بمستند آخر (صرف/مرتب)؛ افصل الارتباط أو اعكس الصرف أولًا."
            ) from None

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return self.apply_branch_filter(qs)


class DeductionRuleViewSet(HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """قواعد الاستقطاع: تعريف فوق بنود المرتب من نوع استقطاع، لا بنود جديدة."""

    audit_resource_type = "deduction_rule"
    audit_fields = hr_audit_fields(DeductionRule)

    queryset = DeductionRule.objects.select_related("component", "department", "grade", "position").all()
    serializer_class = DeductionRuleSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def perform_destroy(self, instance):
        if instance.is_system:
            raise DRFValidationError({"detail": "القاعدة النظامية لا تُحذف — أوقفها من الشاشة بدل حذفها."})
        super().perform_destroy(instance)


class EmployeeDisciplinaryViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سجل الجزاءات والمخالفات — سجلات فقط، لا خصم تلقائي من المرتب."""

    audit_resource_type = "employee_disciplinary"
    audit_fields = hr_audit_fields(EmployeeDisciplinary)
    audit_branch_path = "employee__branch"
    audit_label_field = "reason"

    queryset = EmployeeDisciplinary.objects.select_related("employee").all()
    serializer_class = EmployeeDisciplinarySerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        # الشركة عبر الموظف — لا حقل company في النموذج.
        self.assert_employee_in_branch(serializer.validated_data.get("employee"))
        record = serializer.save(created_by=self.request.user)
        self.log_audit("create", record)

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return self.apply_branch_filter(qs)


# --- فجوات HR (5–11) ---------------------------------------------------------

_HR_CRUD_PERMISSIONS = {
    "list": HR_READ,
    "retrieve": HR_READ,
    "create": ("hr", "create"),
    "update": ("hr", "edit"),
    "partial_update": ("hr", "edit"),
    "destroy": ("hr", "delete"),
}


def _scoped_treasury_account(company, account_id):
    """حساب الخزينة داخل شركة الطلب فقط، وحساب شركة أخرى «غير موجود».

    الرسالة الموحّدة مقصودة: «حساب الخزينة غير موجود» بدل «لا يتبع شركتك»،
    وإلا صار فرق الردّين دليلًا على وجود الحساب في شركة أخرى.
    """
    from treasury.models import TreasuryAccount

    qs = TreasuryAccount.objects.all() if company is None else TreasuryAccount.objects.filter(company=company)
    try:
        return qs.get(pk=account_id)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        raise DRFValidationError("حساب الخزينة غير موجود.") from None


def _treasury_account_from(request, required=True):
    account_id = request.data.get("treasury_account")
    if not account_id:
        if required:
            raise DRFValidationError("treasury_account مطلوب.")
        return None
    return _scoped_treasury_account(company_from_request(request), account_id)


class RecruitmentRequestViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """طلب توظيف: فرعه من إدارته (department__branch)، والطلب بلا إدارة
    مستند شركة يُقرأ بصلاحية العرض ويُكتب لمدير الشركة وحده."""

    audit_resource_type = "recruitment_request"
    audit_fields = hr_audit_fields(RecruitmentRequest)
    audit_branch_path = "department__branch"
    audit_label_field = "title"

    queryset = RecruitmentRequest.objects.select_related("position", "department").all()
    serializer_class = RecruitmentRequestSerializer
    branch_field = "department__branch"
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "approve": ("hr", "approve"),
        "open": ("hr", "edit"),
        "cancel": ("hr", "edit"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def _assert_branch(self, attrs):
        if self.action == "create" or "department" in attrs:
            _assert_branch_path(self, attrs.get("department"), "branch", label="طلب التوظيف")

    def _assert_object_branch(self, request_obj):
        _assert_branch_path(self, request_obj, "department__branch", label="طلب التوظيف")

    def perform_create(self, serializer):
        self._assert_branch(serializer.validated_data)
        request_obj = serializer.save(company=self.get_company(), requested_by=self.request.user)
        self.log_audit("create", request_obj)

    def perform_update(self, serializer):
        self._assert_branch(serializer.validated_data)
        before = audit_values(serializer.instance, self.audit_fields)
        request_obj = serializer.save()
        self.log_audit("update", request_obj, before=before)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        target = self.get_object()
        self._assert_object_branch(target)
        return Response(
            self.get_serializer(transition_recruitment_request(target.pk, "approve", actor=request.user)).data
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def open(self, request, pk=None):
        target = self.get_object()
        self._assert_object_branch(target)
        return Response(self.get_serializer(transition_recruitment_request(target.pk, "open", actor=request.user)).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        target = self.get_object()
        self._assert_object_branch(target)
        return Response(
            self.get_serializer(transition_recruitment_request(target.pk, "cancel", actor=request.user)).data
        )


class RecruitmentCandidateViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مرشح يتبع فرع طلب التوظيف (request__department__branch)."""

    audit_resource_type = "recruitment_candidate"
    audit_fields = hr_audit_fields(RecruitmentCandidate)
    audit_branch_path = "request__department__branch"

    queryset = RecruitmentCandidate.objects.select_related("request").all()
    serializer_class = RecruitmentCandidateSerializer
    company_field = "request__company"
    branch_field = "request__department__branch"
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "reject": ("hr", "edit"),
        "schedule_interview": ("hr", "create"),
        "create_offer": ("hr", "create"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        if self.request.query_params.get("request"):
            qs = qs.filter(request_id=self.request.query_params["request"])
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def _assert_branch(self, attrs):
        if self.action == "create" or "request" in attrs:
            _assert_branch_path(self, attrs.get("request"), "department__branch", label="المرشح")

    def _assert_object_branch(self, candidate):
        _assert_branch_path(self, candidate, "request__department__branch", label="المرشح")

    def perform_create(self, serializer):
        self._assert_branch(serializer.validated_data)
        candidate = serializer.save()
        self.log_audit("create", candidate)

    def perform_update(self, serializer):
        self._assert_branch(serializer.validated_data)
        before = audit_values(serializer.instance, self.audit_fields)
        candidate = serializer.save()
        self.log_audit("update", candidate, before=before)

    @_service_error
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        candidate = self.get_object()
        self._assert_object_branch(candidate)
        return Response(self.get_serializer(reject_candidate(candidate.pk, actor=request.user)).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="schedule-interview")
    def schedule_interview(self, request, pk=None):
        if not request.data.get("scheduled_at"):
            raise DRFValidationError("scheduled_at مطلوب.")
        candidate = self.get_object()
        self._assert_object_branch(candidate)
        interview = schedule_interview(
            candidate.pk,
            scheduled_at=request.data["scheduled_at"],
            interviewer_name=request.data.get("interviewer_name") or "",
            location=request.data.get("location") or "",
            actor=request.user,
        )
        return Response(RecruitmentInterviewSerializer(interview).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"], url_path="create-offer")
    def create_offer(self, request, pk=None):
        from core.models import Branch

        for field in ("salary", "start_date", "branch"):
            if request.data.get(field) in (None, ""):
                raise DRFValidationError(f"{field} مطلوب.")
        try:
            branch = Branch.objects.get(pk=request.data["branch"])
        except (Branch.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("الفرع غير موجود.") from None
        candidate = self.get_object()
        self._assert_object_branch(candidate)
        offer = create_recruitment_offer(
            candidate.pk,
            salary=request.data["salary"],
            start_date=request.data["start_date"],
            branch=branch,
            contract_type=request.data.get("contract_type"),
            expires_on=request.data.get("expires_on") or None,
            actor=request.user,
            branch_scope=_document_branch(request, self.get_company()),
        )
        return Response(RecruitmentOfferSerializer(offer).data, status=status.HTTP_201_CREATED)


class RecruitmentInterviewViewSet(HrAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مقابلة تتبع فرع مرشحها (candidate__request__department__branch)."""

    audit_resource_type = "recruitment_interview"
    audit_fields = hr_audit_fields(RecruitmentInterview)
    audit_branch_path = "candidate__request__department__branch"

    queryset = RecruitmentInterview.objects.select_related("candidate").all()
    serializer_class = RecruitmentInterviewSerializer
    company_field = "candidate__request__company"
    branch_field = "candidate__request__department__branch"
    permission_map = {**_HR_CRUD_PERMISSIONS, "evaluate": ("hr", "edit")}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        if self.request.query_params.get("candidate"):
            qs = qs.filter(candidate_id=self.request.query_params["candidate"])
        return qs

    def _assert_branch(self, attrs):
        if self.action == "create" or "candidate" in attrs:
            _assert_branch_path(self, attrs.get("candidate"), "request__department__branch", label="المقابلة")

    def perform_create(self, serializer):
        self._assert_branch(serializer.validated_data)
        interview = serializer.save()
        self.log_audit("create", interview)

    def perform_update(self, serializer):
        self._assert_branch(serializer.validated_data)
        before = audit_values(serializer.instance, self.audit_fields)
        interview = serializer.save()
        self.log_audit("update", interview, before=before)

    @_service_error
    @action(detail=True, methods=["post"])
    def evaluate(self, request, pk=None):
        interview_obj = self.get_object()
        _assert_branch_path(self, interview_obj, "candidate__request__department__branch", label="المقابلة")
        interview = evaluate_interview(
            interview_obj.pk,
            evaluation=request.data.get("evaluation") or "",
            score=request.data.get("score"),
            result=request.data.get("result"),
            actor=request.user,
        )
        return Response(self.get_serializer(interview).data)


class RecruitmentOfferViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = RecruitmentOffer.objects.select_related("candidate", "branch").all()
    serializer_class = RecruitmentOfferSerializer
    company_field = "candidate__request__company"
    permission_map = {"list": HR_READ, "retrieve": HR_READ, "accept": ("hr", "approve"), "decline": ("hr", "edit")}

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("candidate"):
            qs = qs.filter(candidate_id=self.request.query_params["candidate"])
        return self.apply_branch_filter(qs)

    @_service_error
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        offer = decide_recruitment_offer(
            self.get_object().pk,
            accept=True,
            employee_code=request.data.get("employee_code"),
            actor=request.user,
            branch_scope=_document_branch(request, self.get_company()),
        )
        return Response(self.get_serializer(offer).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        offer = decide_recruitment_offer(self.get_object().pk, accept=False, actor=request.user)
        return Response(self.get_serializer(offer).data)


class SalaryIncreaseDecisionViewSet(DocumentHistoryMixin, HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "salary_increase_decision"
    audit_resource_type = "salary_increase_decision"
    audit_fields = hr_audit_fields(SalaryIncreaseDecision)
    audit_label_field = "title"
    queryset = SalaryIncreaseDecision.objects.prefetch_related(
        "lines__employee", "employees", "excluded_employees"
    ).all()
    serializer_class = SalaryIncreaseDecisionSerializer
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "approve": ("hr", "approve"),
        "apply": ("hr", "post"),
        # المعاينة والسجل يحملان الراتب القديم والجديد لكل موظف.
        "preview": HR_PAYROLL_READ,
        # تصدير المعاينة Excel يحمل نفس أرقامها (رواتب) — نفس صلاحيتها.
        "preview_export": HR_PAYROLL_READ,
        # تقرير العلاوات: رواتب وأسماء — نفس صلاحية قراءة المرتبات.
        "report": HR_PAYROLL_READ,
        "report_print": HR_PAYROLL_READ,
        "report_export": HR_PAYROLL_READ,
        "contract_types": HR_READ,
        "history": HR_PAYROLL_READ,
    }

    def get_queryset(self):
        """Only decisions entirely in the user's branch are safe to serialize.

        A decision joins employee IDs, exclusions and salary amounts. A single
        matching employee does not make the rest of that decision branch-local.
        """
        qs = super().get_queryset()
        if can_view_all_branches(self.request.user, self.get_company()):
            return qs
        branch = getattr(self.request.user, "branch", None)
        if branch is None:
            return qs.none()
        outside_employees = Employee.objects.filter(salary_increase_decisions=OuterRef("pk")).exclude(branch=branch)
        outside_exclusions = Employee.objects.filter(salary_increase_exclusions=OuterRef("pk")).exclude(branch=branch)
        outside_lines = SalaryIncreaseLine.objects.filter(decision_id=OuterRef("pk")).exclude(employee__branch=branch)
        return (
            qs.exclude(scope=SalaryIncreaseDecision.Scope.ALL)
            .filter(Q(department__isnull=True) | Q(department__branch=branch))
            .filter(
                ~Exists(outside_employees),
                ~Exists(outside_exclusions),
                ~Exists(outside_lines),
                Q(department__branch=branch) | Q(employees__branch=branch) | Q(lines__employee__branch=branch),
            )
            .distinct()
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        _assert_company_document_in_branch(self, serializer.validated_data, document="قرار الزيادة")
        decision = serializer.save(company=self.get_company(), created_by=self.request.user)
        self.log_audit("create", decision)

    def perform_update(self, serializer):
        _assert_company_document_in_branch(self, serializer.validated_data, document="قرار الزيادة")
        before = audit_values(serializer.instance, self.audit_fields)
        decision = serializer.save()
        self.log_audit("update", decision, before=before)

    @action(detail=False, methods=["get"], url_path="contract-types")
    def contract_types(self, request):
        """أنواع العقود المعرّفة لبلد الشركة — فارغة يعني لا فلتر لنوع العقد.

        الأنواع تخص البلد (hr/tax_packs.py): شركة سعودية بلا تعريف لا ترى
        الأنواع المصرية، والشاشة تخفي الفلتر بدل أن تعرض أنواعًا لا تخصها.
        """
        company = self.get_company()
        return Response({"country": company.country, "contract_types": contract_types_for_country(company.country)})

    @_service_error
    @action(detail=False, methods=["post"])
    def preview(self, request):
        """معاينة أثر القرار قبل الاعتماد: الأساس والزيادة والناتج لكل موظف.

        الحساب نفسه الذي يجرى عند التطبيق، وموظفو نوع العقد المختار فقط.
        لا تُكتب أي بيانات.
        """
        serializer = SalaryIncreasePreviewSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return Response(
            preview_salary_increase(
                self.get_company(),
                scope=data["scope"],
                department=data.get("department"),
                employees=data.get("employees", []),
                excluded_employees=data.get("excluded_employees", []),
                contract_type=data.get("contract_type", ""),
                increase_type=data["increase_type"],
                value=data["value"],
                # قيمة لكل موظف لوحده (قرار أحمد ٢٨/١٢/٢٠٢٦).
                employee_values=data.get("employee_values") or {},
                effective_year=data["effective_year"],
                effective_month=data["effective_month"],
                branch=_document_branch(request, self.get_company()),
            )
        )

    @_service_error
    @action(detail=False, methods=["get"], url_path="preview-export")
    def preview_export(self, request):
        """تصدير جدول المعاينة Excel: نفس الأرقام المعروضة على الشاشة.

        لا يكتب شيئًا ولا ينشئ قرارًا — الحساب من الخدمة نفسها التي تحسب
        المعاينة والتطبيق، فالملف الذي يراجعه المحاسب هو ما سيُطبَّق.
        `part=excluded` يصدّر جدول المستبعدين وحده.
        """
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        raw = {key: value for key, value in request.query_params.items()}
        for key in ("employees", "excluded_employees"):
            value = raw.get(key) or ""
            raw[key] = [int(chunk) for chunk in str(value).split(",") if chunk.strip().isdigit()]
        # قيم الزيادة لكل موظف تيجي JSON في الاستعلام (تصدير Excel).
        raw_values = raw.get("employee_values")
        if isinstance(raw_values, str):
            import json

            try:
                raw["employee_values"] = json.loads(raw_values) if raw_values.strip() else {}
            except ValueError:
                raise DRFValidationError({"employee_values": "قيم الزيادة غير صالحة."}) from None
        serializer = SalaryIncreasePreviewSerializer(data=raw, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        preview = preview_salary_increase(
            company,
            scope=data["scope"],
            department=data.get("department"),
            employees=data.get("employees", []),
            excluded_employees=data.get("excluded_employees", []),
            contract_type=data.get("contract_type", ""),
            increase_type=data["increase_type"],
            value=data["value"],
            employee_values=data.get("employee_values") or {},
            effective_year=data["effective_year"],
            effective_month=data["effective_month"],
            branch=_document_branch(request, company),
            grade=data.get("grade"),
            position=data.get("position"),
        )
        part = "excluded" if request.query_params.get("part") == "excluded" else "rows"
        buf = salary_increase_workbook(preview, part=part)
        response = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = (
            'attachment; filename="salary-increase-preview.xlsx"'
            if part == "rows"
            else 'attachment; filename="salary-increase-excluded.xlsx"'
        )
        return response

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return Response(
            self.get_serializer(
                approve_salary_increase(
                    self.get_object().pk, actor=request.user, branch=_document_branch(request, self.get_company())
                )
            ).data
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        return Response(
            self.get_serializer(
                apply_salary_increase(
                    self.get_object().pk, actor=request.user, branch=_document_branch(request, self.get_company())
                )
            ).data
        )

    def _salary_increase_report_payload(self, request):
        from django.utils import timezone

        from .services import salary_increase_report

        company = self.get_company()
        payload = salary_increase_report(
            company,
            year=request.query_params.get("year") or None,
            branch=_branch_or_none(company, request.query_params.get("branch") or None),
            contract_type=(request.query_params.get("contract_type") or "").strip(),
        )
        # الشركة تُسلسَل كقاموس: تمرير كائن النموذج كان يكسر الـJSON
        # (`Object of type Company is not JSON serializable`) على مسار الـAPI
        # بينما القالب وورقة Excel يقرآن نفس المفاتيح.
        payload["company"] = {
            "name": company.name,
            "tax_number": getattr(company, "tax_number", "") or "",
            "phone": getattr(company, "phone", "") or "",
            "address": getattr(company, "address", "") or "",
        }
        payload["printed_at"] = timezone.localtime().strftime("%Y-%m-%d %H:%M")
        return payload

    @_service_error
    @action(detail=False, methods=["get"])
    def report(self, request):
        """تقرير العلاوات: الاسم · الأساسي · العلاوة · الأساسي الجديد.

        أرقامه من سطور قرارات الزيادة المطبَّقة (لقطة قبل/بعد)، فالسطر يبقى
        صحيحًا بعد أي زيادة لاحقة على بطاقة الموظف.
        """
        return Response(self._salary_increase_report_payload(request))

    @_service_error
    @action(detail=False, methods=["get"], url_path="report-print")
    def report_print(self, request):
        """ورقة تقرير العلاوات للطباعة/PDF — نفس أرقام الشاشة."""
        payload = self._salary_increase_report_payload(request)
        html = render_to_string("hr/salary_increase_report.html", payload, request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @_service_error
    @action(detail=False, methods=["get"], url_path="report-export")
    def report_export(self, request):
        from .payslips import salary_increase_report_workbook

        buf = salary_increase_report_workbook(self._salary_increase_report_payload(request))
        response = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="salary-increases-report.xlsx"'
        return response


class EndOfServiceSettlementViewSet(
    HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """تسوية نهاية خدمة: إنشاء مسودة، ترحيل صريح، صرف صريح، عكس صريح."""

    audit_resource_type = "eos_settlement"
    audit_fields = hr_audit_fields(EndOfServiceSettlement)
    audit_branch_path = "employee__branch"

    queryset = EndOfServiceSettlement.objects.select_related("employee").all()
    serializer_class = EndOfServiceSettlementSerializer
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        # التسوية تحمل لقطة الراتب والمكافأة والصافي: بيانات مرتّبات.
        "list": HR_PAYROLL_READ,
        "retrieve": HR_PAYROLL_READ,
        "create": ("hr", "create"),
        # المعاينة تعرض نفس أرقام الإنشاء، فتحتاج نفس صلاحيته.
        "preview": ("hr", "create"),
        "post": ("hr", "post"),
        "pay": ("hr", "post"),
        "reverse": ("hr", "reverse"),
        "recalculate": ("hr", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("employee"):
            qs = qs.filter(employee_id=self.request.query_params["employee"])
        return self.apply_branch_filter(qs)

    def perform_destroy(self, instance):
        """تسوية نهاية الخدمة مسودة تُحذف؛ المرحّلة/المصروفة أثرها قائم.

        حذف تسوية مرحّلة يترك القيد والصرف في الدفاتر ويزيل قيد التفرد،
        فتُنشأ تسوية ثانية وتُصرف — الالتزام يُدفع مرتين بلا أثر يقابله.
        """
        if instance.status != EndOfServiceSettlement.Status.DRAFT:
            raise DRFValidationError("لا تُحذف تسوية نهاية خدمة بعد ترحيلها أو صرفها — اعكسها أولًا ثم أعد الإنشاء.")
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise DRFValidationError("لا تُحذف التسوية لارتباطها بمستند آخر؛ اعكسها بدلًا من ذلك.") from None

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        employee_id = request.data.get("employee")
        termination_date = request.data.get("termination_date")
        if not employee_id or not termination_date:
            raise DRFValidationError("employee و termination_date مطلوبان.")
        try:
            employee = Employee.objects.get(pk=employee_id, company=company)
        except (Employee.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("الموظف غير موجود في هذه الشركة.") from None
        self.assert_employee_in_branch(employee)
        expense_account = None
        if request.data.get("expense_account"):
            from accounting.models import ChartOfAccount

            try:
                expense_account = ChartOfAccount.objects.get(pk=request.data["expense_account"], company=company)
            except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
                raise DRFValidationError("حساب المصروف غير موجود.") from None
        settlement = create_eos_settlement(
            employee,
            termination_date=date.fromisoformat(str(termination_date)),
            reason=request.data.get("reason") or "resignation",
            article_85_basis=request.data.get("article_85_basis") or "",
            unused_leave_days=request.data.get("unused_leave_days"),
            expense_account=expense_account,
            notes=request.data.get("notes") or "",
            actor=request.user,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(settlement).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=False, methods=["get"])
    def preview(self, request):
        """GET /api/hr/eos-settlements/preview/ — أرقام التسوية قبل إنشائها.

        نفس دالة create (eos_settlement_snapshot) ونفس الصلاحية، بلا حفظ.
        """
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        employee_id = request.query_params.get("employee")
        termination_date = request.query_params.get("termination_date")
        if not employee_id or not termination_date:
            raise DRFValidationError("employee و termination_date مطلوبان.")
        try:
            employee = Employee.objects.get(pk=employee_id, company=company)
        except (Employee.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("الموظف غير موجود في هذه الشركة.") from None
        self.assert_employee_in_branch(employee)
        try:
            termination = date.fromisoformat(str(termination_date))
        except ValueError:
            raise DRFValidationError("تاريخ انتهاء الخدمة غير صالح.") from None
        result = preview_eos_settlement(
            employee,
            termination_date=termination,
            reason=request.query_params.get("reason") or "resignation",
            article_85_basis=request.query_params.get("article_85_basis") or "",
            unused_leave_days=request.query_params.get("unused_leave_days"),
        )
        snapshot = {
            key: str(value) if isinstance(value, Decimal) else value for key, value in result["snapshot"].items()
        }
        return Response(
            {
                "employee": result["employee"],
                "termination_date": str(result["termination_date"]),
                "reason": result["reason"],
                **snapshot,
                "warnings": result["warnings"],
            }
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        return Response(
            self.get_serializer(
                post_eos_settlement(self.get_object().pk, actor=request.user, branch=branch_from_request(request))
            ).data
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def recalculate(self, request, pk=None):
        """إعادة احتساب مسودة قديمة بلقطات لا تطابق مدخلاتها.

        رسالة رفض الترحيل تقول «أعد احتساب المسودة»، وكانت الطريقة الوحيدة
        لتغيير أي مدخل من مدخلات المبلغ — أي تغيير بيانات العمل نفسها. ده
        المسار الصريح: يعيد بناء اللقطات من الوضع الحالي بلا تغيير أي مدخل.
        """
        from .services import recalculate_eos_settlement

        return Response(self.get_serializer(recalculate_eos_settlement(self.get_object())).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        settlement = self.get_object()
        treasury_account = _treasury_account_from(request, required=settlement.net_amount > 0)
        return Response(
            self.get_serializer(
                pay_eos_settlement(
                    settlement.pk,
                    treasury_account=treasury_account,
                    actor=request.user,
                    branch=branch_from_request(request),
                    payment_date=_optional_date(request.data.get("payment_date"), "تاريخ الصرف"),
                )
            ).data
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return Response(
            self.get_serializer(
                reverse_eos_settlement(
                    self.get_object().pk,
                    actor=request.user,
                    branch=branch_from_request(request),
                    entry_date=request.data.get("entry_date") or None,
                )
            ).data
        )


class BonusRunViewSet(DocumentHistoryMixin, HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "bonus_run"
    audit_resource_type = "bonus_run"
    audit_fields = hr_audit_fields(BonusRun)
    audit_label_field = "title"
    queryset = BonusRun.objects.select_related("component").prefetch_related("lines__employee", "employees").all()
    serializer_class = BonusRunSerializer
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "approve": ("hr", "approve"),
        "release": ("hr", "edit"),
        "history": HR_READ,
        "print_sheet": HR_PAYROLL_READ,
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def get_queryset(self):
        """دورة المكافآت مستند شركة يحمل موظفين ومبالغ: المستخدم المحدود
        بفرع يرى دورات فرعه وحدها، لا دورات فروع أخرى (كقرار الزيادة)."""
        qs = super().get_queryset()
        if can_view_all_branches(self.request.user, self.get_company()):
            return qs
        branch = getattr(self.request.user, "branch", None)
        if branch is None:
            return qs.none()
        outside_employees = Employee.objects.filter(bonus_runs=OuterRef("pk")).exclude(branch=branch)
        outside_lines = BonusLine.objects.filter(run_id=OuterRef("pk")).exclude(employee__branch=branch)
        return (
            qs.exclude(scope=BonusRun.Scope.ALL)
            .filter(Q(department__isnull=True) | Q(department__branch=branch))
            .filter(
                ~Exists(outside_employees),
                ~Exists(outside_lines),
                Q(department__branch=branch) | Q(employees__branch=branch) | Q(lines__employee__branch=branch),
            )
            .distinct()
        )

    def bonus_run_branch(self):
        """الفرع الذي تُقيَّد به دورة المكافآت: فرع المستخدم المحدود فقط.

        مدير الشركة/حامل branch:all يعمل على الشركة كلها حتى مع فرع
        نشط، كما في fill_branch — التقييد لمستخدم محدود بفرع.
        """
        return _document_branch(self.request, self.get_company())

    def assert_bonus_run_in_branch(self, attrs):
        _assert_company_document_in_branch(self, attrs, document="دورة المكافآت")

    def perform_create(self, serializer):
        self.assert_bonus_run_in_branch(serializer.validated_data)
        run = serializer.save(company=self.get_company(), created_by=self.request.user)
        self.log_audit("create", run)

    def perform_update(self, serializer):
        self.assert_bonus_run_in_branch(serializer.validated_data)
        before = audit_values(serializer.instance, self.audit_fields)
        run = serializer.save()
        self.log_audit("update", run, before=before)

    def perform_destroy(self, instance):
        """حذف دورة المكافآت للمسودة وحدها — المعتمدة/المُدرجة أثرها قائم."""
        if instance.status != BonusRun.Status.DRAFT:
            raise DRFValidationError(
                "لا تُحذف دورة مكافآت بعد اعتمادها أو إدراجها في المرتبات أو إلغائها — اعكس أثرها بدل حذفها."
            )
        if instance.lines.exists():
            raise DRFValidationError("دورة المكافآت عليها سطور محتسبة — احذف السطور أولًا ثم الدورة.")
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise DRFValidationError(
                "لا تُحذف دورة المكافآت لارتباطها بدورة مرتبات أو مستند آخر؛ افصل الارتباط أولًا."
            ) from None

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return Response(
            self.get_serializer(
                approve_bonus_run(
                    self.get_object().pk, actor=request.user, branch=_document_branch(request, self.get_company())
                )
            ).data
        )

    @_service_error
    @action(detail=True, methods=["get"], url_path="print")
    def print_sheet(self, request, pk=None):
        """كشف المكافآت للطباعة/الحفظ PDF — ورقة يوقّعها الموظف.

        أربعة أعمدة لدورة «مبلغ ثابت» وخمسة لدورة «نسبة من الأساسي»، من
        سطور الدورة نفسها بلا محرك ثانٍ: ما يُطبع هو ما يُصرف.
        """
        run = self.get_object()
        html = render_to_string("hr/bonus_run_print.html", bonus_run_sheet(run), request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @_service_error
    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        return Response(
            self.get_serializer(
                release_bonus_run(
                    self.get_object().pk, actor=request.user, branch=_document_branch(request, self.get_company())
                )
            ).data
        )


class BonusLineViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "bonus_line"
    audit_fields = hr_audit_fields(BonusLine)
    audit_branch_path = "employee__branch"
    queryset = BonusLine.objects.select_related("run", "employee").all()
    serializer_class = BonusLineSerializer
    company_field = "run__company"
    permission_map = dict(_HR_CRUD_PERMISSIONS)

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("run"):
            qs = qs.filter(run_id=self.request.query_params["run"])
        return self.apply_branch_filter(qs)

    def _assert_run_draft(self, instance):
        """سطور المكافآت تُعدَّل/تُحذف في مسودة الدورة فقط.

        حارس «المسودة فقط» كان على التعديل وحده؛ حذف سطر من دورة معتمدة
        أو مُدرجة يترك المرتبات مدفوعة بسطر لم يبق له مستند.
        """
        if instance.run.status != BonusRun.Status.DRAFT:
            raise DRFValidationError("سطور المكافآت تُعدَّل أو تُحذف في مسودة الدورة فقط — الدورة معتمدة أو مُدرجة.")

    def perform_update(self, serializer):
        self._assert_run_draft(serializer.instance)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self._assert_run_draft(instance)
        super().perform_destroy(instance)


class BusinessTripViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "business_trip"
    audit_fields = hr_audit_fields(BusinessTrip)
    audit_branch_path = "employee__branch"
    audit_label_field = "destination"
    queryset = BusinessTrip.objects.select_related("employee", "currency", "settlement_journal_entry").all()
    serializer_class = BusinessTripSerializer
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "pay_advance": ("hr", "post"),
        "settle": ("hr", "post"),
        "settle_difference": ("hr", "post"),
        "reverse": ("hr", "reverse"),
        "cancel": ("hr", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("employee"):
            qs = qs.filter(employee_id=self.request.query_params["employee"])
        return self.apply_branch_filter(qs)

    @_service_error
    @action(detail=True, methods=["post"], url_path="pay-advance")
    def pay_advance(self, request, pk=None):
        trip = pay_trip_advance(
            self.get_object().pk,
            _treasury_account_from(request),
            actor=request.user,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(trip).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        trip = settle_business_trip(
            self.get_object().pk,
            actual_amount=request.data.get("actual_amount"),
            actor=request.user,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(trip).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="settle-difference")
    def settle_difference(self, request, pk=None):
        trip = settle_trip_difference(
            self.get_object().pk,
            _treasury_account_from(request),
            actor=request.user,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(trip).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return Response(
            self.get_serializer(
                reverse_business_trip(
                    self.get_object().pk,
                    actor=request.user,
                    branch=branch_from_request(request),
                    entry_date=request.data.get("entry_date") or None,
                )
            ).data
        )

    def perform_destroy(self, instance):
        """المهمة مسودة بلا حركة مالية تُحذف؛ ما بعدها أثر مالي لا يُحذف."""
        if (
            instance.status != BusinessTrip.Status.DRAFT
            or instance.advance_transaction_id
            or instance.settlement_journal_entry_id
            or instance.difference_transaction_id
        ):
            raise DRFValidationError("لا تُحذف مهمة صُرفت سلفتها أو سُوّيت أو أُقفلت — اعكس مرحلتها بدلًا من الحذف.")
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise DRFValidationError("لا تُحذف المهمة لارتباطها بمستند آخر؛ اعكس مرحلتها.") from None

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        trip = self.get_object()
        if trip.status != BusinessTrip.Status.DRAFT or (
            trip.advance_transaction_id and not trip.advance_reversal_transaction_id
        ):
            raise DRFValidationError("لا تُلغى مهمة صُرفت سلفتها أو سُوّيت؛ اعكس المرحلة أولًا.")
        trip.status = BusinessTrip.Status.CANCELLED
        trip.save(update_fields=("status",))
        return Response(self.get_serializer(trip).data)


class _EmployeeChildViewSet(HrAuditMixin, _EmployeeRecordBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    company_field = "employee__company"
    permission_map = dict(_HR_CRUD_PERMISSIONS)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("employee"):
            qs = qs.filter(employee_id=self.request.query_params["employee"])
        return self.apply_branch_filter(qs)


class EmployeeFamilyMemberViewSet(_EmployeeChildViewSet):
    audit_resource_type = "employee_family_member"
    audit_fields = hr_audit_fields(EmployeeFamilyMember)
    audit_branch_path = "employee__branch"
    queryset = EmployeeFamilyMember.objects.select_related("employee").all()
    serializer_class = EmployeeFamilyMemberSerializer


class EmployeeInsuranceEventViewSet(_EmployeeChildViewSet):
    audit_resource_type = "employee_insurance_event"
    audit_fields = hr_audit_fields(EmployeeInsuranceEvent)
    audit_branch_path = "employee__branch"
    queryset = EmployeeInsuranceEvent.objects.select_related("employee").all()
    serializer_class = EmployeeInsuranceEventSerializer

    def perform_update(self, serializer):
        """حدث تأميني يغيّر ملف الموظف (is_insured / أجر الاشتراك) عبر الخدمة.

        PATCH على السطر كان يعدّل الحدث وحده ويترك ملف الموظف على الحدث
        القديم، فيُخصم تأمين على أساس غير الذي في السجل.
        """
        raise DRFValidationError("أحداث التأمين سجل — لا تُعدَّل؛ سجّل حدثًا جديدًا يعدّل الملف.")

    def perform_destroy(self, instance):
        raise DRFValidationError("أحداث التأمين سجل — لا تُحذف؛ سجّل حدثًا جديدًا يعكس أثرها.")

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        try:
            employee = Employee.objects.get(pk=request.data.get("employee"), company=company)
        except (Employee.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("الموظف غير موجود في هذه الشركة.") from None
        self.assert_employee_in_branch(employee)
        if not request.data.get("action") or not request.data.get("event_date"):
            raise DRFValidationError("action و event_date مطلوبان.")
        event = record_insurance_event(
            employee,
            action=request.data["action"],
            event_date=date.fromisoformat(str(request.data["event_date"])),
            insurance_wage=request.data.get("insurance_wage_snapshot"),
            notes=request.data.get("notes") or "",
            actor=request.user,
        )
        self.log_audit("create", event)
        return Response(self.get_serializer(event).data, status=status.HTTP_201_CREATED)


class EmployeeBenefitViewSet(_EmployeeChildViewSet):
    audit_resource_type = "employee_benefit"
    audit_fields = hr_audit_fields(EmployeeBenefit)
    audit_branch_path = "employee__branch"
    queryset = EmployeeBenefit.objects.select_related("employee").all()
    serializer_class = EmployeeBenefitSerializer


class PublicHolidayViewSet(DocumentHistoryMixin, HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """جدول العطلات الرسمية: تاريخ · اسم · مدفوعة/لا."""

    history_resource_type = "public_holiday"
    audit_resource_type = "public_holiday"
    audit_fields = hr_audit_fields(PublicHoliday)
    audit_label_field = "name_ar"
    queryset = PublicHoliday.objects.all()
    serializer_class = PublicHolidaySerializer
    permission_map = {**_HR_CRUD_PERMISSIONS, "history": HR_READ}

    def perform_create(self, serializer):
        obj = serializer.save(company=self.get_company())
        self.log_audit("create", obj)

    def perform_update(self, serializer):
        before = audit_values(serializer.instance, self.audit_fields)
        obj = serializer.save()
        self.log_audit("update", obj, before=before)


class HolidayAllowanceRunViewSet(DocumentHistoryMixin, HrAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """دورات بدل العطلات: مسودة ← معتمدة ← مُدرجة في المرتبات."""

    history_resource_type = "holiday_allowance_run"
    audit_resource_type = "holiday_allowance_run"
    audit_fields = hr_audit_fields(HolidayAllowanceRun)
    audit_label_field = "title"
    queryset = HolidayAllowanceRun.objects.select_related("component").prefetch_related("lines__employee").all()
    serializer_class = HolidayAllowanceRunSerializer
    permission_map = {
        **_HR_CRUD_PERMISSIONS,
        "approve": ("hr", "approve"),
        "release": ("hr", "edit"),
        "history": HR_READ,
    }

    def perform_create(self, serializer):
        run = serializer.save(company=self.get_company(), created_by=self.request.user)
        self.log_audit("create", run)

    def perform_update(self, serializer):
        before = audit_values(serializer.instance, self.audit_fields)
        run = serializer.save()
        self.log_audit("update", run, before=before)

    def perform_destroy(self, instance):
        """حذف المسودة وحدها — المعتمدة/المُدرجة أثرها قائم."""
        if instance.status != HolidayAllowanceRun.Status.DRAFT:
            raise DRFValidationError(
                "لا تُحذف دورة بدل عطلات بعد اعتمادها أو إدراجها في المرتبات — اعكس أثرها بدل حذفها."
            )
        if instance.lines.exists():
            raise DRFValidationError("دورة بدل العطلات عليها سطور محتسبة — احذف السطور أولًا ثم الدورة.")
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise DRFValidationError(
                "لا تُحذف الدورة لارتباطها بدورة مرتبات أو مستند آخر؛ افصل الارتباط أولًا."
            ) from None

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return Response(
            self.get_serializer(
                approve_holiday_allowance_run(
                    self.get_object().pk, actor=request.user, branch=_document_branch(request, self.get_company())
                )
            ).data
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        return Response(
            self.get_serializer(release_holiday_allowance_run(self.get_object().pk, actor=request.user)).data
        )
