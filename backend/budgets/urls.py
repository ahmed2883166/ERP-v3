from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import BudgetLineViewSet, BudgetReportView

router = DefaultRouter()
router.register("lines", BudgetLineViewSet, basename="budget-line")

urlpatterns = [
    path("", include(router.urls)),
    path("report/", BudgetReportView.as_view(), name="budget-report"),
]
