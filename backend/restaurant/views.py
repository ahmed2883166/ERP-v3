"""واجهات موديول المطعم — موديول حقيقي (is_demo=False).

قائمة طعام وطلبات طاولات. طلب الطاولة إجماليه مكتوب يدويًا بلا بنود،
وحالة PAID ترحّل قبض خزينة وضريبة 2100 (بلا تكلفة بضاعة: الموديول لا
يدّعي COGS ولا مخزونًا). كل استجابة طلب تحمل is_demo=False
وaccounting_note تشرح القيد.
"""

import datetime

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from audit.services import audit_changes, audit_values, log_action
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    can_view_all_branches,
    fill_branch,
    write_branch_from_request,
)

from .models import MenuItem, RestaurantOrder
from .reports import restaurant_activity_report
from .services import (
    RestaurantPostingError,
    cancel_paid_order,
    post_restaurant_order,
    return_restaurant_order,
)
from .serializers import MenuItemSerializer, RestaurantOrderSerializer

READ = ("restaurant", "view")
EDIT = {
    "list": READ,
    "retrieve": READ,
    "create": ("restaurant", "create"),
    "update": ("restaurant", "edit"),
    "partial_update": ("restaurant", "edit"),
    "destroy": ("restaurant", "delete"),
    "returns": ("restaurant", "edit"),
    "cancel": ("restaurant", "edit"),
    "activity": READ,
}

# حقول الطلب التي تُلتقط في سجل التدقيق: ماذا كان الطلب وما صار.
ORDER_AUDIT_FIELDS = (
    "table_number",
    "status",
    "subtotal",
    "tax_total",
    "total_amount",
    "branch_id",
    "notes",
    "cancellation_reason",
)


def _price_override_details(order):
    """بنود الطلب اللي اتباعت بأقل من سعر القائمة — سطر لكل بند في التدقيق.

    الحالة والإجماليات بس كانت في `ORDER_AUDIT_FIELDS`، فخصم على بند مسجّل
    على البند نفسه لكن سجل التدقيق مش شايفه: اللي يسأل «مين خصم وليه»
    يفتح كل طلب لوحده. السطر بيحمل الصنف والكمية والسعرين والسبب.
    """
    rows = []
    for line in order.lines.select_related("menu_item").all():
        if not (line.price_override_reason or "").strip():
            continue
        rows.append(
            {
                "item": line.menu_item.name if line.menu_item_id else (line.description or ""),
                "qty": str(line.quantity),
                "unit_price": str(line.unit_price),
                "list_price": str(line.menu_item.price) if line.menu_item_id else "",
                "reason": line.price_override_reason,
            }
        )
    return rows


# مراحل الطلب بالترتيب. الحالة لا ترجع لمرحلة سابقة، والمدفوع والملغي
# حالتان نهائيتان لا تُعدَّلان — وإلا صار المدفوع قيد الانتظار بلا أثر.
_STATUS_RANK = {
    RestaurantOrder.Status.PENDING: 0,
    RestaurantOrder.Status.PREPARING: 1,
    RestaurantOrder.Status.SERVED: 2,
    RestaurantOrder.Status.PAID: 3,
    RestaurantOrder.Status.PARTIALLY_RETURNED: 4,
    RestaurantOrder.Status.RETURNED: 5,
}

# الحالات النهائية: لا تُغادر بحالة أخرى. المرتجع الجزئي/الكامل لا يُدخلان
# من تعديل الحالة العادي — يدخلان من مسار المرتجع وحده، وإلا صار الطلب
# «مرتجعًا» بلا قيد عكس ولا نقد خارج.
_TERMINAL_STATUSES = (
    RestaurantOrder.Status.PAID,
    RestaurantOrder.Status.PARTIALLY_RETURNED,
    RestaurantOrder.Status.RETURNED,
    RestaurantOrder.Status.CANCELLED,
)
_RETURN_STATUSES = (RestaurantOrder.Status.PARTIALLY_RETURNED, RestaurantOrder.Status.RETURNED)
# الحالات النهائية: لا إنشاء عليها، ولا حذف لمستندها.
_FINAL_STATUSES = (RestaurantOrder.Status.PAID, RestaurantOrder.Status.CANCELLED, *_RETURN_STATUSES)


def _query_date(request, field):
    """تاريخ من بارامترات الطلب — 400 برسالة عربية بدل 500 على تاريخ غلط."""
    raw = request.query_params.get(field)
    if raw in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(raw))
    except ValueError as exc:
        raise ValidationError({field: "تاريخ غير صحيح (YYYY-MM-DD)."}) from exc


def check_status_transition(old_status, new_status):
    """يرفض رجوع حالة الطلب لورا أو مغادرة حالة نهائية."""
    if old_status == new_status:
        return
    if old_status in _TERMINAL_STATUSES:
        raise ValidationError({"status": "حالة الطلب نهائية، لا تُنقل إلى حالة أخرى."})
    if new_status in _RETURN_STATUSES:
        raise ValidationError({"status": "حالة المرتجع تُدخل من مسار المرتجع لا من تعديل الحالة."})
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
    الخزينة؛ الحقل is_demo في كل استجابة False — الموديول حقيقي.

    نطاق الفرع كما في الرحلات: القائمة تُصفّى بالفرع النشط، والإنشاء
    يُملأ بفرع المستخدم المحدود بفرع ولا يقبل فرعًا آخر. والطلب القديم
    بلا فرع يبقى ظاهرًا في كل الفروع حتى يُنسب (قاعدة المشروع).
    """

    # الخزينة تُقرأ في السيريالايزر (اسم خزينة القبض) — select_related يمنع
    # استعلامًا لكل طلب في القائمة.
    queryset = RestaurantOrder.objects.select_related("branch", "treasury_transaction__treasury_account").all()
    serializer_class = RestaurantOrderSerializer
    permission_map = EDIT

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def _default_branch_for_company_wide_user(self, serializer):
        """صاحب «كل الفروع» بلا فرع نشط: يُنسب الطلب لفرع الشركة الرئيسي.

        الموديول بلا شاشة بعد، فلا حقل فرع يختاره المستخدم؛ وكان fill_branch
        يرد 400 «اختر الفرع» فيقف إنشاء الطلبات لصاحب كل الفروع وهو لا يملك
        وسيلة لإرسال فرع. الفرع الرئيسي هو فرع إعداد الشركة، والقبض يقع في
        خزينته؛ ومن أرسل فرعًا أو كان مقيّدًا بفرع فسلوكه كما هو (لا يُملأ له
        شيء هنا).
        """
        if serializer.validated_data.get("branch") is not None or self.get_active_branch() is not None:
            return
        company = self.get_company()
        if company is None or not can_view_all_branches(self.request.user, company):
            return
        from core.models import Branch

        branch = (
            Branch.objects.filter(company=company, is_main=True).order_by("id").first()
            or Branch.objects.filter(company=company).order_by("id").first()
        )
        if branch is not None:
            serializer.validated_data["branch"] = branch

    def perform_create(self, serializer):
        # طلب يُنشأ بحالة نهائية يتخطى مسار الحالة كله (وبدون أي أثر
        # انتقال) — الإنشاء يبدأ من حالة غير نهائية.
        requested_status = serializer.validated_data.get("status", RestaurantOrder.Status.PENDING)
        # RES-3: الحالات النهائية كلها ممنوعة عند الإنشاء — كان المرتجع
        # (كليًا أو جزئيًا) يمرّ فيُنشأ طلب «مرتجع» بلا فاتورة ولا قيد ولا
        # مسار استرداد، فيظهر مرتجع على بيع لم يقع.
        if requested_status in _FINAL_STATUSES:
            raise ValidationError({"status": "لا يُنشأ طلب بحالة نهائية (مدفوع/ملغي/مرتجع) — ابدأ بقيد الانتظار."})
        self._default_branch_for_company_wide_user(serializer)
        fill_branch(serializer, self)
        # الطلب يُقبض في خزينة فرعه وقت الدفع، فبلا فرع لا مسار للقبض.
        if serializer.validated_data.get("branch") is None:
            raise ValidationError({"branch": "الطلب يحتاج فرعًا — قبضه يكون في خزينة فرعه."})
        if not serializer.validated_data.get("lines") and not serializer.validated_data.get("total_amount"):
            raise ValidationError({"lines": "أضف بندًا واحدًا على الأقل (أو إجماليًا للطلب القديم بلا بنود)."})
        # RES-6: حارس السعر والتوفر على مسار الإنشاء نفسه، لا في السيريالايزر
        # وحده — أي مسار إنشاء آخر يمرّ من نفس الدالة.
        from .services import RestaurantLinePriceError, assert_line_price_allowed

        for row in serializer.validated_data.get("lines") or []:
            try:
                assert_line_price_allowed(
                    row.get("menu_item"),
                    row.get("unit_price") or 0,
                    row.get("price_override_reason") or "",
                )
            except RestaurantLinePriceError as exc:
                raise ValidationError({"lines": str(exc)}) from exc
        order = serializer.save(company=self.get_company())
        details = audit_values(order, ORDER_AUDIT_FIELDS)
        overrides = _price_override_details(order)
        if overrides:
            details["price_overrides"] = overrides
        log_action(
            user=self.request.user,
            company=order.company,
            action="create",
            resource_type="restaurant_order",
            object_id=order.pk,
            label=f"طاولة {order.table_number}",
            details=details,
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
        if order.status in _RETURN_STATUSES:
            raise ValidationError({"detail": "طلب عليه مرتجع — لا يُعدَّل؛ ابدأ طلبًا جديدًا."})
        # RES-4: الطلب الملغي له قيد إلغاء (وأحيانًا قبض سابق عُكس) — تعديل
        # بنوده أو إجماليه بعده يجعل المستند يخالف أثره في الدفاتر.
        if order.status == RestaurantOrder.Status.CANCELLED:
            raise ValidationError({"detail": "طلب ملغي — لا يُعدَّل؛ أنشئ طلبًا جديدًا."})
        if order.status == RestaurantOrder.Status.PAID and "lines" in requested:
            raise ValidationError({"lines": "طلب مدفوع — لا تُعدَّل بنوده بعد الدفع (مسارها مرتجع بكميات)."})
        before = audit_values(order, ORDER_AUDIT_FIELDS)
        # لقطة بنود الخصم قبل إعادة كتابة البنود: تعديل السبب وحده لا يظهر في
        # changes، ومقارنة اللقطتين تفصل «تغيّر فعلي» عن «حفظ بلا تغيير».
        before_overrides = _price_override_details(order)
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
        overrides = _price_override_details(order)
        # سطر التدقيق للتغيير الفعلي فقط: أي PATCH على طلب فيه بند مخالف كان
        # يكتب سطرًا بـchanges فارغة، فيتضخم السجل ويصير عدد التعديلات مقياسًا كاذبًا.
        if changes or overrides != before_overrides:
            details = {"changes": changes}
            if overrides:
                details["price_overrides"] = overrides
            log_action(
                user=self.request.user,
                company=order.company,
                action="update",
                resource_type="restaurant_order",
                object_id=order.pk,
                label=f"طاولة {order.table_number}",
                details=details,
                document=order,
            )

    @action(detail=True, methods=["post"])
    def returns(self, request, pk=None):
        """مرتجع جزئي بالبنود: كمية من بند أو أكثر، أو كامل للطلب القديم بلا بنود."""
        order = self.get_object()
        items = request.data.get("lines") or []
        try:
            document = return_restaurant_order(
                order,
                items,
                reason=request.data.get("reason", ""),
                user=request.user,
            )
        except RestaurantPostingError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        order.refresh_from_db()
        log_action(
            user=request.user,
            company=order.company,
            action="return",
            resource_type="restaurant_order",
            object_id=order.pk,
            label=f"طاولة {order.table_number}",
            details={
                "return": document.pk,
                "subtotal": str(document.subtotal),
                "tax_total": str(document.tax_total),
                "total": str(document.total),
                "lines": items,
                "status": order.status,
            },
            document=order,
        )
        return Response(self.get_serializer(order).data)

    @action(detail=False, methods=["get"], url_path="activity")
    def activity(self, request):
        """بند ٢٣٤: تقرير نشاط المطعم (يومًا بيوم) — من تاريخ الحركة في الدفتر."""
        company = self.get_company()
        # نطاق الفرع نفس نطاق القائمة: مستخدم مقيّد بفرع يرى فرعه وحده.
        branch = self.get_active_branch()
        report = restaurant_activity_report(
            company,
            branch=branch,
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        # تصدير بنفس نتيجة الشاشة (نفس الفلاتر ونفس نطاق الفرع) — لا مسار موازٍ.
        from reports.exporting import export_response

        exported = export_response(request, report, "restaurant-activity", company=company, branch=branch)
        return exported if exported is not None else Response(report)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء طلب مدفوع: عكس القبض على نفس خزينة الفرع — سبب إلزامي."""
        order = self.get_object()
        try:
            order = cancel_paid_order(
                order,
                reason=request.data.get("reason", ""),
                user=request.user,
                confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
            )
        except RestaurantPostingError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        log_action(
            user=request.user,
            company=order.company,
            action="cancel",
            resource_type="restaurant_order",
            object_id=order.pk,
            label=f"طاولة {order.table_number}",
            details={
                "reason": order.cancellation_reason,
                "total": str(order.total_amount),
                "subtotal": str(order.subtotal),
                "tax_total": str(order.tax_total),
                "treasury_transaction": order.cancellation_transaction_id,
            },
            document=order,
        )
        return Response(self.get_serializer(order).data)

    def perform_destroy(self, instance):
        # طلب مدفوع حالته نهائية (كما في منع تغيير الحالة): حذفه يمحو
        # أثر عملية دُفع فيها، فلا يُسمح به.
        # RES-4: الملغي كذلك — حذفه يمحو أثر الإلغاء (وقيد عكس قبضه إن وُجد).
        if instance.status in _FINAL_STATUSES:
            raise ValidationError({"detail": "لا يمكن حذف طلب مدفوع أو ملغي أو عليه مرتجع — حالته نهائية."})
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
