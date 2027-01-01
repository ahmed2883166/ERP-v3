from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    SalesmanCommissionViewSet,
    SalesmanCommissionSettlementViewSet,
    CategoryViewSet,
    CustomerAdvanceViewSet,
    CustomerReceiptViewSet,
    DeliveryNoteViewSet,
    InventoryValuationAssessmentViewSet,
    OpeningStockViewSet,
    PosPreviewView,
    PosSaleView,
    PosSessionViewSet,
    ProductBatchViewSet,
    ProductSerialViewSet,
    ProductExchangeViewSet,
    ProductViewSet,
    SalesInvoiceAdjustmentItemViewSet,
    SalesInvoiceAdjustmentViewSet,
    SalesInvoiceViewSet,
    SalesOrderViewSet,
    SalesQuotationViewSet,
    SalesReturnViewSet,
    StockAdjustmentViewSet,
    StockCountSessionViewSet,
    StockCostLayerViewSet,
    StockMovementViewSet,
    StockTransferViewSet,
    StockViewSet,
    UnitOfMeasureViewSet,
    ProductUnitViewSet,
    ZReportView,
)

router = DefaultRouter()
router.register("categories", CategoryViewSet)
router.register("products", ProductViewSet)
router.register("units", UnitOfMeasureViewSet)
router.register("product-units", ProductUnitViewSet)
router.register("stock", StockViewSet)
router.register("opening-stock", OpeningStockViewSet)
router.register("cost-layers", StockCostLayerViewSet)
router.register("stock-movements", StockMovementViewSet)
router.register("invoices", SalesInvoiceViewSet)
router.register("invoice-adjustment-items", SalesInvoiceAdjustmentItemViewSet, basename="sales-adjustment-item")
router.register("invoice-adjustments", SalesInvoiceAdjustmentViewSet, basename="sales-adjustment")
router.register("quotations", SalesQuotationViewSet)
router.register("orders", SalesOrderViewSet)
router.register("returns", SalesReturnViewSet)
router.register("exchanges", ProductExchangeViewSet)
router.register("customer-receipts", CustomerReceiptViewSet)
router.register("customer-advances", CustomerAdvanceViewSet)
router.register("transfers", StockTransferViewSet)
router.register("adjustments", StockAdjustmentViewSet)
router.register("pos-sessions", PosSessionViewSet)
router.register("batches", ProductBatchViewSet)
router.register("serials", ProductSerialViewSet)
router.register("delivery-notes", DeliveryNoteViewSet)
router.register("stock-counts", StockCountSessionViewSet)
router.register("nrv-assessments", InventoryValuationAssessmentViewSet)
router.register("salesman-commissions", SalesmanCommissionViewSet)
router.register("salesman-commission-settlements", SalesmanCommissionSettlementViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("pos-sale/", PosSaleView.as_view(), name="pos-sale"),
    path("pos-preview/", PosPreviewView.as_view(), name="pos-preview"),
    path("z-report/", ZReportView.as_view(), name="z-report"),
]
