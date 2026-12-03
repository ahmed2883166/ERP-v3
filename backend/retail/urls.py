from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CategoryViewSet,
    PosSaleView,
    ProductViewSet,
    SalesInvoiceViewSet,
    StockViewSet,
)

router = DefaultRouter()
router.register("categories", CategoryViewSet)
router.register("products", ProductViewSet)
router.register("stock", StockViewSet)
router.register("invoices", SalesInvoiceViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("pos-sale/", PosSaleView.as_view(), name="pos-sale"),
]
