from rest_framework.routers import DefaultRouter
from .views import VehicleViewSet, VehicleExpenseViewSet, VehicleReservationViewSet

router = DefaultRouter()
router.register("vehicles", VehicleViewSet)
router.register("expenses", VehicleExpenseViewSet)
router.register("reservations", VehicleReservationViewSet)
urlpatterns = router.urls
