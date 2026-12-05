from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    StorageLocationViewSet,
    WarehouseTransferViewSet,
    WarehouseViewSet,
)

router = DefaultRouter()
router.register("warehouses", WarehouseViewSet, basename="warehouse")
router.register("locations", StorageLocationViewSet, basename="storage-location")
router.register("transfers", WarehouseTransferViewSet, basename="warehouse-transfer")

urlpatterns = [
    path("", include(router.urls)),
]
