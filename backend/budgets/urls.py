from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import BudgetApproveView, BudgetLineViewSet, BudgetPlanView, BudgetReportView, BudgetReviseView

router = DefaultRouter()
router.register("lines", BudgetLineViewSet, basename="budget-line")

urlpatterns = [
    path("", include(router.urls)),
    path("report/", BudgetReportView.as_view(), name="budget-report"),
    # اعتماد/قفل الموازنة وفتح مراجعتها (م-1).
    path("plan/", BudgetPlanView.as_view(), name="budget-plan"),
    path("plan/approve/", BudgetApproveView.as_view(), name="budget-plan-approve"),
    path("plan/revise/", BudgetReviseView.as_view(), name="budget-plan-revise"),
]
