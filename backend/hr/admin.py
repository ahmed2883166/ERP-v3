from django.contrib import admin

from .models import (
    AttendanceRecord,
    Department,
    Employee,
    EmployeeComponent,
    EmployeeContract,
    EmployeeLoan,
    EmployeeSalaryHistory,
    JobGrade,
    JobPosition,
    LeaveRequest,
    LoanInstallment,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollResult,
    PayrollResultLine,
    PayrollRuleSet,
    TaxTable,
    TaxTableVersion,
)

admin.site.register(Department)
admin.site.register(JobGrade)
admin.site.register(JobPosition)
admin.site.register(Employee)


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    """أي تعديل من شاشة الإدارة تصحيح يدوي: يُوسم فلا يطمسه تجميع البصمات."""

    def save_model(self, request, obj, form, change):
        obj.manual_override = True
        super().save_model(request, obj, form, change)


admin.site.register(EmployeeContract)
admin.site.register(EmployeeSalaryHistory)
admin.site.register(PayrollComponent)
admin.site.register(EmployeeComponent)
admin.site.register(LeaveRequest)
admin.site.register(EmployeeLoan)
admin.site.register(LoanInstallment)
admin.site.register(TaxTable)
admin.site.register(TaxTableVersion)
admin.site.register(PayrollRuleSet)
admin.site.register(PayrollCycle)
admin.site.register(PayrollResult)
admin.site.register(PayrollResultLine)
admin.site.register(PayrollLiabilitySettlement)

from .models import (  # noqa: E402
    BonusLine,
    BonusRun,
    BusinessTrip,
    EmployeeBenefit,
    EmployeeFamilyMember,
    EmployeeInsuranceEvent,
    EndOfServiceSettlement,
    RecruitmentCandidate,
    RecruitmentInterview,
    RecruitmentOffer,
    RecruitmentRequest,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
)

for _model in (
    RecruitmentRequest,
    RecruitmentCandidate,
    RecruitmentInterview,
    RecruitmentOffer,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
    EndOfServiceSettlement,
    BonusRun,
    BonusLine,
    BusinessTrip,
    EmployeeFamilyMember,
    EmployeeInsuranceEvent,
    EmployeeBenefit,
):
    admin.site.register(_model)
