"""واجهات موديول المطعم — موديول مثال (is_demo).

قائمة طعام وطلبات طاولات كبيانات أساسية فقط. لا تُنشئ هذه الواجهات أي
قيد محاسبي: طلب الطاولة إجماليه مكتوب يدويًا بلا بنود، وحالة PAID حالة
طلب لا ترحيل. كل استجابة طلب تحمل is_demo=True وaccounting_note توضح ذلك.
"""

from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit.services import audit_changes, audit_values, log_action
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    fill_branch,
    write_branch_from_request,
)

from .models import MenuItem, RestaurantOrder
from .services import RestaurantPostingError, post_restaurant_order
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

# حقول الطلب التي تُلتقط في سجل التدقيق: ماذا كان الطلب وما صار.
ORDER_AUDIT_FIELDS = ("table_number", "status", "total_amount", "branch_id", "notes")

# مراحل الطلب بالترتيب. الحالة لا ترجع لمرحلة سابقة، والمدفوع والملغي
# حالتان نهائيتان لا تُعدَّلان — وإلا صار المدفوع قيد الانتظار بلا أثر.
_STATUS_RANK = {
    RestaurantOrder.Status.PENDING: 0,
    RestaurantOrder.Status.PREPARING: 1,
    RestaurantOrder.Status.SERVED: 2,
    RestaurantOrder.Status.PAID: 3,
}


def check_status_transition(old_status, new_status):
    """يرفض رجوع حالة الطلب لورا أو مغادرة حالة نهائية."""
    if old_status == new_status:
        return
    if old_status in (RestaurantOrder.Status.PAID, RestaurantOrder.Status.CANCELLED):
        raise ValidationError({"status": "حالة الطلب نهائية، لا تُنقل إلى حالة أخرى."})
    if new_status == RestaurantOrder.Status.CANCELLED:
        return
    if _STATUS_RANK.get(new_status, 0) < _STATUS_RANK[old_status]:
        raise ValidationError({"status": "لا يمكن إرجاع حالة الطلب إلى مرحلة سابقة."})


class MenuItemViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """أصناف القائمة بلا حقل فرع: السعر يعمل به كل الفروع.

    تعديل صنف من فرع واحد يغيّر أسعار كل الفروع، فلا تكفيه صلاحية
    الموديول وحدها — نفس مزيج قوائم الأسعار ومراكز التكلفة.
    """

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
        # طلب يُنشأ بحالة نهائية يتخطى مسار الحالة كله (وبدون أي أثر
        # انتقال) — الإنشاء يبدأ من حالة غير نهائية.
        requested_status = serializer.validated_data.get("status", RestaurantOrder.Status.PENDING)
        if requested_status in (RestaurantOrder.Status.PAID, RestaurantOrder.Status.CANCELLED):
            raise ValidationError({"status": "لا يُنشأ طلب بحالة نهائية (مدفوع/ملغي) — ابدأ بقيد الانتظار."})
        fill_branch(serializer, self)
        order = serializer.save(company=self.get_company())
        log_action(
            user=self.request.user,
            company=order.company,
            action="create",
            resource_type="restaurant_order",
            object_id=order.pk,
            label=f"طاولة {order.table_number}",
            details=audit_values(order, ORDER_AUDIT_FIELDS),
            document=order,
        )

    def perform_update(self, serializer):
        branch = write_branch_from_request(self.request)
        requested = serializer.validated_data
        if branch is not None and "branch" in requested:
            destination_id = getattr(requested["branch"], "pk", None)
            old_branch_id = serializer.instance.branch_id
            # Preserve existing legacy branchless orders, but do not create more by editing.
            if destination_id != branch.pk and destination_id != old_branch_id:
                raise PermissionDenied("لا يمكن نقل الطلب خارج فرعك أو إزالة فرعه.")
        order = serializer.instance
        before = audit_values(order, ORDER_AUDIT_FIELDS)
        check_status_transition(order.status, requested.get("status", order.status))
        # الطلب المدفوع: مبلغه هو ما دُفع فعلًا — لا يُعدَّل بعد الدفع
        # (تعديله يغيّر رقمًا دُفع من غير أي مسار عكس أو أثر).
        if order.status == RestaurantOrder.Status.PAID and "total_amount" in requested:
            if requested["total_amount"] != order.total_amount:
                raise ValidationError({"total_amount": "طلب مدفوع — لا يتغير إجماليه بعد الدفع."})
        # قبض الطلب المدفوع مرحَّل على فرعه وقت الدفع: نقله لفرع آخر يترك
        # قيد القبض في فرع والطلب في فرع آخر، فيظهر إيراد بلا قبض والعكس.
        if order.status == RestaurantOrder.Status.PAID and "branch" in requested:
            destination = getattr(requested["branch"], "pk", None)
            if destination != order.branch_id:
                raise ValidationError({"branch": "طلب مدفوع — لا يُنقل إلى فرع آخر بعد ترحيل قبضه."})
        super().perform_update(serializer)
        # «مدفوع» ليس حالة عرض: يُنشأ قبض خزينة بقيده مرة واحدة.
        if order.status == RestaurantOrder.Status.PAID:
            try:
                post_restaurant_order(order, user=self.request.user)
            except RestaurantPostingError as exc:
                # الطلب لا يصير «مدفوعًا» بلا قيد: الرسالة واضحة والطلب يعود لحالته.
                raise ValidationError({"status": str(exc)}) from exc
        after = audit_values(order, ORDER_AUDIT_FIELDS)
        # كل تغيير يُسجَّل لا تغيير الحالة وحده: تغيير الطاولة أو المبلغ أو
        # الفرع بلا سطر تدقيق يفتح بابًا لتعديل صامت.
        changes = audit_changes(before, after)
        if changes:
            log_action(
                user=self.request.user,
                company=order.company,
                action="update",
                resource_type="restaurant_order",
                object_id=order.pk,
                label=f"طاولة {order.table_number}",
                details={"changes": changes},
                document=order,
            )

    def perform_destroy(self, instance):
        # طلب مدفوع حالته نهائية (كما في منع تغيير الحالة): حذفه يمحو
        # أثر عملية دُفع فيها، فلا يُسمح به.
        if instance.status == RestaurantOrder.Status.PAID:
            raise ValidationError({"detail": "لا يمكن حذف طلب مدفوع — حالته نهائية."})
        log_action(
            user=self.request.user,
            company=instance.company,
            action="delete",
            resource_type="restaurant_order",
            object_id=instance.pk,
            label=f"طاولة {instance.table_number}",
            details={"snapshot": audit_values(instance, ORDER_AUDIT_FIELDS)},
            document=instance,
        )
        super().perform_destroy(instance)
