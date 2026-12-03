from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AttendanceViewSet, DepartmentViewSet, EmployeeComponentViewSet,
    EmployeeContractViewSet, EmployeeLoanViewSet,
    EmployeeSalaryHistoryViewSet, EmployeeViewSet, JobGradeViewSet,
    JobPositionViewSet, LeaveRequestViewSet, PayrollComponentViewSet,
    PayrollCycleViewSet, PayrollLiabilitySettlementViewSet,
    PayrollRuleSetViewSet, TaxTableVersionViewSet, TaxTableViewSet,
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
router.register("tax-tables", TaxTableViewSet)
router.register("tax-table-versions", TaxTableVersionViewSet)
router.register("payroll-rule-sets", PayrollRuleSetViewSet)
router.register("payroll-cycles", PayrollCycleViewSet)
router.register("payroll-liability-settlements", PayrollLiabilitySettlementViewSet)

urlpatterns = [
    path("", include(router.urls)),
]
