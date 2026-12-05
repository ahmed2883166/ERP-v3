from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    PurchaseInvoiceViewSet,
    PurchaseOrderViewSet,
    PurchaseReturnViewSet,
    SupplierPaymentViewSet,
    SupplierQuoteViewSet,
    SupplierRFQViewSet,
)

router = DefaultRouter()
router.register("orders", PurchaseOrderViewSet)
router.register("invoices", PurchaseInvoiceViewSet)
router.register("returns", PurchaseReturnViewSet)
router.register("payments", SupplierPaymentViewSet)
router.register("rfqs", SupplierRFQViewSet)
router.register("quotes", SupplierQuoteViewSet)

urlpatterns = [
    path("", include(router.urls)),
]
