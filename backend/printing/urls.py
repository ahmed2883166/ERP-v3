from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import PrintTemplateSettingViewSet

router = DefaultRouter()
router.register(
    "print-templates", PrintTemplateSettingViewSet,
    basename="print-template-setting")

urlpatterns = [
    path("", include(router.urls)),
]
