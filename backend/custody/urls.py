from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CustodySettlementViewSet, CustodyViewSet

router = DefaultRouter()
router.register("custodies", CustodyViewSet, basename="custody")
router.register("settlements", CustodySettlementViewSet,
                basename="custody-settlement")

urlpatterns = [path("", include(router.urls))]
