from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import ServiceContractViewSet, ServiceOrderViewSet

router = DefaultRouter()
router.register("contracts", ServiceContractViewSet)
router.register("orders", ServiceOrderViewSet)

urlpatterns = [path("", include(router.urls))]
