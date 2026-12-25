from rest_framework.routers import DefaultRouter
from .views import (
    VehicleExpenseViewSet,
    VehicleInstallmentPlanViewSet,
    VehicleInstallmentViewSet,
    VehicleReservationViewSet,
    VehicleTradeInViewSet,
    VehicleViewSet,
)

router = DefaultRouter()
router.register("vehicles", VehicleViewSet)
router.register("expenses", VehicleExpenseViewSet)
router.register("reservations", VehicleReservationViewSet)
router.register("plans", VehicleInstallmentPlanViewSet)
router.register("installments", VehicleInstallmentViewSet)
router.register("trade-ins", VehicleTradeInViewSet)
urlpatterns = router.urls
