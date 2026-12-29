from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CustomerViewSet, PartnerContactViewSet, PaymentTermViewSet, SupplierViewSet

router = DefaultRouter()
router.register("customers", CustomerViewSet, basename="customer")
router.register("suppliers", SupplierViewSet, basename="supplier")
router.register("payment-terms", PaymentTermViewSet, basename="payment-term")
router.register("contacts", PartnerContactViewSet, basename="partner-contact")

urlpatterns = [path("", include(router.urls))]
