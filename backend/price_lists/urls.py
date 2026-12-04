from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import PriceListViewSet

router = DefaultRouter()
router.register("price-lists", PriceListViewSet, basename="price-list")

urlpatterns = [
    path("", include(router.urls)),
]
