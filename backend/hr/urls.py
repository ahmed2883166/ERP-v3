from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AttendanceViewSet,
    BonusLineViewSet,
    BonusRunViewSet,
    BusinessTripViewSet,
    DeductionRuleViewSet,
    DepartmentViewSet,
    EmployeeBenefitViewSet,
    EmployeeBonusViewSet,
    EmployeeComponentViewSet,
    EmployeeContractViewSet,
    EmployeeDisciplinaryViewSet,
    EmployeeFamilyMemberViewSet,
    EmployeeInsuranceEventViewSet,
    EmployeeLoanViewSet,
    EmployeeSalaryHistoryViewSet,
    EmployeeViewSet,
    EndOfServiceSettlementViewSet,
    HolidayAllowanceRunViewSet,
    InsuranceAuthorityViewSet,
    InsuranceSettingsView,
    InsuranceSettlementViewSet,
    JobGradeViewSet,
    JobPositionViewSet,
    LeavePolicyView,
    LeaveRequestViewSet,
    PayrollComponentViewSet,
    PayrollCycleViewSet,
    PayrollLiabilitySettlementViewSet,
    PayrollRuleSetViewSet,
    PublicHolidayViewSet,
    RecruitmentCandidateViewSet,
    RecruitmentInterviewViewSet,
    RecruitmentOfferViewSet,
    RecruitmentRequestViewSet,
    SalaryIncreaseDecisionViewSet,
    TaxSettingsView,
    TaxTableVersionViewSet,
    TaxTableViewSet,
)

router = DefaultRouter()
router.register("departments", DepartmentViewSet)
router.register("job-grades", JobGradeViewSet)
router.register("job-positions", JobPositionViewSet)
router.register("employees", EmployeeViewSet)
router.register("employee-contracts", EmployeeContractViewSet)
router.register("salary-history", EmployeeSalaryHistoryViewSet)
router.register("payroll-components", PayrollComponentViewSet)
router.register("employee-components", EmployeeComponentViewSet)
router.register("attendance", AttendanceViewSet)
router.register("leave-requests", LeaveRequestViewSet)
router.register("employee-loans", EmployeeLoanViewSet)
router.register("employee-bonuses", EmployeeBonusViewSet)
router.register("employee-disciplinary", EmployeeDisciplinaryViewSet)
router.register("deduction-rules", DeductionRuleViewSet)
router.register("tax-tables", TaxTableViewSet)
router.register("tax-table-versions", TaxTableVersionViewSet)
router.register("payroll-rule-sets", PayrollRuleSetViewSet)
router.register("payroll-cycles", PayrollCycleViewSet)
router.register("payroll-liability-settlements", PayrollLiabilitySettlementViewSet)
router.register("insurance-settlements", InsuranceSettlementViewSet)
router.register("insurance-authorities", InsuranceAuthorityViewSet)
router.register("recruitment-requests", RecruitmentRequestViewSet)
router.register("recruitment-candidates", RecruitmentCandidateViewSet)
router.register("recruitment-interviews", RecruitmentInterviewViewSet)
router.register("recruitment-offers", RecruitmentOfferViewSet)
router.register("salary-increase-decisions", SalaryIncreaseDecisionViewSet)
router.register("eos-settlements", EndOfServiceSettlementViewSet)
router.register("bonus-runs", BonusRunViewSet)
router.register("public-holidays", PublicHolidayViewSet)
router.register("holiday-allowance-runs", HolidayAllowanceRunViewSet)

router.register("bonus-lines", BonusLineViewSet)
router.register("business-trips", BusinessTripViewSet)
router.register("employee-family-members", EmployeeFamilyMemberViewSet)
router.register("employee-insurance-events", EmployeeInsuranceEventViewSet)
router.register("employee-benefits", EmployeeBenefitViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("leave-policy/", LeavePolicyView.as_view(), name="hr-leave-policy"),
    path("insurance-settings/", InsuranceSettingsView.as_view(), name="hr-insurance-settings"),
    path("tax-settings/", TaxSettingsView.as_view(), name="hr-tax-settings"),
    path("tax-settings/<int:version_id>/", TaxSettingsView.as_view(), name="hr-tax-settings-version"),
    path(
        "insurance-settings/<int:period_id>/",
        InsuranceSettingsView.as_view(),
        name="hr-insurance-settings-period",
    ),
]
