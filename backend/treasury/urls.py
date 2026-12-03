from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import TreasuryAccountViewSet, TreasuryTransactionViewSet

router = DefaultRouter()
router.register("accounts", TreasuryAccountViewSet, basename="treasury-account")
router.register("transactions", TreasuryTransactionViewSet, basename="treasury-transaction")

urlpatterns = [path("", include(router.urls))]
