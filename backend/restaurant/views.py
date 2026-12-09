"""واجهات موديول المطعم — موديول مثال (is_demo).

قائمة طعام وطلبات طاولات كبيانات أساسية فقط. لا تُنشئ هذه الواجهات أي
قيد محاسبي: طلب الطاولة إجماليه مكتوب يدويًا بلا بنود، وحالة PAID حالة
طلب لا ترحيل. كل استجابة طلب تحمل is_demo=True وaccounting_note توضح ذلك.
"""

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
    """طلبات الطاولات — بيانات تشغيلية فقط، بلا قيود محاسبية.

    تغيير الحالة إلى PAID لا يُنشئ قيد يومية ولا يمسّ دفتر الأستاذ أو
    الخزينة؛ الحقل is_demo في كل استجابة يعلن أن الموديول مثال.
    """

    queryset = RestaurantOrder.objects.all()
    serializer_class = RestaurantOrderSerializer
    permission_map = EDIT
