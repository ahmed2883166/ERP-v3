from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    TreasuryAccountViewSet,
    TreasuryDailyClosingViewSet,
    TreasuryFxTransactionViewSet,
    TreasuryTransactionViewSet,
    TreasuryTransferViewSet,
)

router = DefaultRouter()
router.register("accounts", TreasuryAccountViewSet, basename="treasury-account")
router.register("transactions", TreasuryTransactionViewSet, basename="treasury-transaction")
router.register("fx-transactions", TreasuryFxTransactionViewSet, basename="treasury-fx-transaction")
router.register("transfers", TreasuryTransferViewSet, basename="treasury-transfer")
router.register("daily-closings", TreasuryDailyClosingViewSet, basename="treasury-daily-closing")

urlpatterns = [path("", include(router.urls))]
