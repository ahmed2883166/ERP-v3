from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import MenuItem, RestaurantOrder
from .serializers import MenuItemSerializer, RestaurantOrderSerializer

READ = ("restaurant", "view")
EDIT = {
    "list": READ,
    "retrieve": READ,
    "create": ("restaurant", "create"),
    "update": ("restaurant", "edit"),
    "partial_update": ("restaurant", "edit"),
    "destroy": ("restaurant", "delete"),
}


class MenuItemViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = MenuItem.objects.all()
    serializer_class = MenuItemSerializer
    permission_map = EDIT


class RestaurantOrderViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = RestaurantOrder.objects.all()
    serializer_class = RestaurantOrderSerializer
    permission_map = EDIT
