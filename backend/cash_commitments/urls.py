from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CashCommitmentPaymentViewSet, CashCommitmentViewSet

router = DefaultRouter()
router.register("commitments", CashCommitmentViewSet,
                basename="cash-commitment")
router.register("payments", CashCommitmentPaymentViewSet,
                basename="cash-commitment-payment")

urlpatterns = [path("", include(router.urls))]
