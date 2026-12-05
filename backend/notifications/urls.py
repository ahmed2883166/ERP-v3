from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import EmailLogViewSet

router = DefaultRouter()
router.register("logs", EmailLogViewSet, basename="email-log")

urlpatterns = [path("", include(router.urls))]
