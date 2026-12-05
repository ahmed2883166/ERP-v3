from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import DiscountPolicyView, FinancialApprovalRequestViewSet

router = DefaultRouter()
router.register("requests", FinancialApprovalRequestViewSet,
                basename="approval-request")

urlpatterns = [
    path("", include(router.urls)),
    path("policy/", DiscountPolicyView.as_view(), name="discount-policy"),
]
