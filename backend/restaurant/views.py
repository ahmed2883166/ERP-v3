"""واجهات موديول المطعم — موديول مثال (is_demo).

قائمة طعام وطلبات طاولات كبيانات أساسية فقط. لا تُنشئ هذه الواجهات أي
قيد محاسبي: طلب الطاولة إجماليه مكتوب يدويًا بلا بنود، وحالة PAID حالة
طلب لا ترحيل. كل استجابة طلب تحمل is_demo=True وaccounting_note توضح ذلك.
"""

from rest_framework import viewsets

from core.permissions import BranchScopedMixin, CompanyScopedMixin, fill_branch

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


class RestaurantOrderViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """طلبات الطاولات — بيانات تشغيلية فقط، بلا قيود محاسبية.

    تغيير الحالة إلى PAID لا يُنشئ قيد يومية ولا يمسّ دفتر الأستاذ أو
    الخزينة؛ الحقل is_demo في كل استجابة يعلن أن الموديول مثال.

    نطاق الفرع كما في الرحلات: القائمة تُصفّى بالفرع النشط، والإنشاء
    يُملأ بفرع المستخدم المحدود بفرع ولا يقبل فرعًا آخر. والطلب القديم
    بلا فرع يبقى ظاهرًا في كل الفروع حتى يُنسب (قاعدة المشروع).
    """

    queryset = RestaurantOrder.objects.select_related("branch").all()
    serializer_class = RestaurantOrderSerializer
    permission_map = EDIT

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())
