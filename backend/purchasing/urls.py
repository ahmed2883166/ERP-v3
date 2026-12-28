from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    BranchPurchasePolicyViewSet,
    GoodsReceiptNoteViewSet,
    PurchaseInvoiceViewSet,
    PurchaseOrderViewSet,
    PurchaseReturnViewSet,
    SupplierAdvanceViewSet,
    SupplierExchangeViewSet,
    SupplierPaymentViewSet,
    SupplierQuoteViewSet,
    SupplierRFQViewSet,
)

router = DefaultRouter()
router.register("orders", PurchaseOrderViewSet)
router.register("invoices", PurchaseInvoiceViewSet)
router.register("returns", PurchaseReturnViewSet)
router.register("exchanges", SupplierExchangeViewSet)
router.register("payments", SupplierPaymentViewSet)
router.register("supplier-advances", SupplierAdvanceViewSet)
router.register("rfqs", SupplierRFQViewSet)
router.register("quotes", SupplierQuoteViewSet)
router.register("goods-receipts", GoodsReceiptNoteViewSet)
router.register("branch-purchase-policies", BranchPurchasePolicyViewSet)

urlpatterns = [
    path("", include(router.urls)),
]
