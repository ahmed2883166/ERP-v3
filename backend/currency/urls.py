from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CurrencyListView,
    ExchangeRateViewSet,
    InvoiceRevaluationView,
    InvoiceRevaluationViewSet,
    RevaluationView,
)

router = DefaultRouter()
router.register("rates", ExchangeRateViewSet, basename="exchange-rate")
router.register(
    "invoice-revaluations",
    InvoiceRevaluationViewSet,
    basename="fx-invoice-revaluation",
)

urlpatterns = [
    path("", include(router.urls)),
    path("list/", CurrencyListView.as_view(), name="currency-list"),
    path("revaluation/", RevaluationView.as_view(), name="currency-revaluation"),
    path(
        "invoice-revaluation/",
        InvoiceRevaluationView.as_view(),
        name="currency-invoice-revaluation",
    ),
]
