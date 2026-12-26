from rest_framework.routers import DefaultRouter

from .views import CountryOptionViewSet

router = DefaultRouter()
router.register("options", CountryOptionViewSet, basename="country-option")

urlpatterns = router.urls
