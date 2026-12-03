from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import MenuItemViewSet, RestaurantOrderViewSet

router = DefaultRouter()
router.register("menu-items", MenuItemViewSet)
router.register("orders", RestaurantOrderViewSet)

urlpatterns = [path("", include(router.urls))]
