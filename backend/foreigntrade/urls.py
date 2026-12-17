from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CustomsDeclarationViewSet,
    LetterOfCreditViewSet,
    ProfitabilityViewSet,
    ShipmentCostViewSet,
    ShipmentLineViewSet,
    ShipmentViewSet,
)

router = DefaultRouter()
router.register("shipments", ShipmentViewSet, basename="trade-shipment")
router.register("shipment-lines", ShipmentLineViewSet, basename="trade-shipment-line")
router.register("shipment-costs", ShipmentCostViewSet, basename="trade-shipment-cost")
router.register("letters-of-credit", LetterOfCreditViewSet, basename="trade-letter-of-credit")
router.register("customs", CustomsDeclarationViewSet, basename="trade-customs")
router.register("profitability", ProfitabilityViewSet, basename="trade-profitability")

urlpatterns = [
    path("", include(router.urls)),
]
