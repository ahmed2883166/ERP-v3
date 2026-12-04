from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AccrualPaymentViewSet, AccrualViewSet, AmortizationRunView,
    AmortizationViewSet, PrepaymentViewSet,
)

router = DefaultRouter()
router.register("accruals", AccrualViewSet, basename="accrual")
router.register("accrual-payments", AccrualPaymentViewSet,
                basename="accrual-payment")
router.register("prepayments", PrepaymentViewSet, basename="prepayment")
router.register("amortizations", AmortizationViewSet, basename="amortization")

urlpatterns = [
    path("", include(router.urls)),
    path("amortization-runs/", AmortizationRunView.as_view(),
         name="amortization-run"),
]
