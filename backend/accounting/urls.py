from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AccountLinksView,
    AccountingSettingsView,
    ChartOfAccountViewSet,
    JournalEntryViewSet,
    OpeningEntryView,
    TrialBalanceView,
)

router = DefaultRouter()
router.register("accounts", ChartOfAccountViewSet, basename="account")
router.register("journals", JournalEntryViewSet, basename="journal")

urlpatterns = [
    path("", include(router.urls)),
    path("trial-balance/", TrialBalanceView.as_view(), name="trial-balance"),
    path("account-settings/", AccountingSettingsView.as_view(), name="account-settings"),
    path("account-links/", AccountLinksView.as_view(), name="account-links"),
    path("opening-entry/", OpeningEntryView.as_view(), name="opening-entry"),
]
