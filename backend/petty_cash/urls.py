from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    PettyCashCountViewSet,
    PettyCashCustodianHandoverViewSet,
    PettyCashExpenseViewSet,
    PettyCashFundViewSet,
    PettyCashSettlementViewSet,
)

router = DefaultRouter()
router.register("funds", PettyCashFundViewSet, basename="petty-cash-fund")
router.register("expenses", PettyCashExpenseViewSet,
                basename="petty-cash-expense")
router.register("settlements", PettyCashSettlementViewSet,
                basename="petty-cash-settlement")
router.register("counts", PettyCashCountViewSet, basename="petty-cash-count")
router.register("handovers", PettyCashCustodianHandoverViewSet,
                basename="petty-cash-handover")

urlpatterns = [path("", include(router.urls))]
