from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import DriverViewSet, ShipmentViewSet, TripViewSet, VehicleViewSet

router = DefaultRouter()
router.register("vehicles", VehicleViewSet)
router.register("drivers", DriverViewSet)
router.register("shipments", ShipmentViewSet)
router.register("trips", TripViewSet)

urlpatterns = [path("", include(router.urls))]
