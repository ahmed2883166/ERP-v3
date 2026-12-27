"""واجهات الشركاء: العملاء والموردون (الرصيد الافتتاحي يرحّل قيدًا)."""

from decimal import Decimal, InvalidOperation

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.mixins import AuditLogMixin
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin
from permissions.services import user_has_permission_in_request

from .models import Customer, PartnerContact, PaymentTerm, Supplier
from .serializers import (
    CustomerSerializer,
    OpeningBalanceAdjustSerializer,
    PartnerContactSerializer,
    PaymentTermSerializer,
    SupplierSerializer,
)
from .services import (
    adjust_customer_opening_balance,
    partner_merge_execute,
    partner_merge_preview,
    adjust_supplier_opening_balance,
    create_customer_with_opening,
    create_supplier_with_opening,
    ensure_default_payment_terms,
)


def _opening_balance_change_error(request, partner):
    """رفض تعديل الرصيد الافتتاحي الصامت من PUT/PATCH.

    يعيد Response بخطأ 400 إن أُرسل opening_balance بقيمة تختلف عن
    الحالية؛ إرسال القيمة نفسها (كما تفعل شاشة الشركاء عند التعديل)
    يمرّ دون أثر. التعديل الحقيقي عبر إجراء adjust-opening-balance.
    """
    raw = request.data.get("opening_balance") if hasattr(request.data, "get") else None
    if raw is None:
        return None
    try:
        new_value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return Response({"detail": "قيمة الرصيد الافتتاحي غير صحيحة."}, status=status.HTTP_400_BAD_REQUEST)
    if new_value != Decimal(str(partner.opening_balance or "0")):
        return Response(
            {
                "detail": "الرصيد الافتتاحي لا يُعدَّل من هنا — استخدم إجراء «تعديل الرصيد الافتتاحي» "
                "مع سبب، ليُرحَّل قيد فرق ويُحفظ في سجل التدقيق."
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


def _validated(serializer_class, request, context=None):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورفض الحقول المجهولة."""
    serializer = serializer_class(data=request.data, context=context or {})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _confirmed(value):
    """تأكيد صريح: True أو None — النص "false" ليس تأكيدًا."""
    return True if value else None


class PaymentTermViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """شروط السداد مرجع واحد للشركة كلها بلا فرع.

    الشرط الافتراضي يُطبَّق على استحقاق فواتير كل الشركاء، فإضافة شرط أو
    تغيير الافتراضي من فرع واحد يغيّر عمل كل الفروع — لا تكفيه صلاحية
    partners:edit (تقرير 16 ديسمبر، ٦/٥).
    """

    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = PaymentTerm.objects.all()
    serializer_class = PaymentTermSerializer
    # شرط السداد يحكم استحقاق فواتير كل الشركاء: تغييره حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "payment_term"
    audit_fields = ("name", "days", "is_default")
    audit_label_field = "name"
    settings_action = "تعديل شروط السداد"
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "destroy": ("partners", "delete"),
    }

    def get_queryset(self):
        # الشروط الافتراضية تُنشأ عند أول قراءة إن لم توجد — بمعاملة
        # وقفل على صف الشركة (انظر services.ensure_default_payment_terms).
        company = self.get_company()
        if company is not None:
            ensure_default_payment_terms(company)
        return super().get_queryset()

    def destroy(self, request, *args, **kwargs):
        """منع حذف شرط مستخدم أو افتراضي — الحذف كان يمرّر SET_NULL صامتًا
        فيتغيّر استحقاق فواتير كل شريك مرتبط به بلا أثر."""
        term = self.get_object()
        if term.is_default:
            return Response(
                {"detail": "لا يمكن حذف شرط السداد الافتراضي — اجعل شرطًا آخر افتراضيًا أولًا."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        used = term.customers.count() + term.suppliers.count()
        if used:
            return Response(
                {
                    "detail": f"شرط السداد مستخدم عند {used} شريكًا — انقله إلى شرط آخر قبل حذفه، "
                    "وإلا يتغيّر استحقاق فواتيرهم بصمت."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)


class CustomerViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    # تعديل حد ائتمان/خصم/شرط سداد/رقم ضريبي يغيّر تعاملًا ماليًا: حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "customer"
    audit_fields = (
        "name",
        "credit_limit",
        "discount_percent",
        "discount_fixed",
        "payment_term",
        "tax_number",
        "is_active",
    )
    audit_label_field = "name"
    queryset = Customer.objects.select_related("company").prefetch_related("contacts")
    serializer_class = CustomerSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "merge_preview": ("partners", "view"),
        "merge": ("partners", "edit"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="adjust-opening-balance")
    def adjust_opening_balance(self, request, pk=None):
        """تعديل الرصيد الافتتاحي بقيد فرق (1100 مقابل 3100) وسبب موثّق.

        الجسم: {"new_opening_balance": 70000, "reason": "..."}.
        """
        customer = self.get_object()
        # الرصيد الافتتاحي يُرحّل قيدًا في الأستاذ العام: صلاحية الشريك
        # وحدها لا تكفي — نفس صلاحية ترحيل قيود اليومية في accounting.
        if not user_has_permission_in_request(request, self.get_company(), "accounting", "post"):
            return Response(
                {"detail": "تعديل الرصيد الافتتاحي يرحّل قيدًا محاسبيًا — تحتاج صلاحية ترحيل القيود (accounting:post)."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            payload = _validated(OpeningBalanceAdjustSerializer, request)
            updated = adjust_customer_opening_balance(
                customer=customer,
                new_opening_balance=payload["new_opening_balance"],
                reason=payload.get("reason") or "",
                actor=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CustomerSerializer(updated).data)

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # كل الحقول المتحقَّق منها تمرّ للخدمة — النقل اليدوي كان يُسقط
        # is_active وأي حقل جديد بصمت.
        extra = {key: value for key, value in data.items() if key not in ("name", "opening_balance", "opening_date")}
        try:
            customer = create_customer_with_opening(
                company=company,
                name=data["name"],
                opening_balance=data.get("opening_balance") or 0,
                opening_date=data.get("opening_date"),
                **extra,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CustomerSerializer(customer).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="merge-preview")
    def merge_preview(self, request, pk=None):
        """معاينة دمج هذا العميل في عميل آخر — قراءة فقط (ه١٤)."""
        into = request.query_params.get("into")
        if not into:
            return Response({"detail": "حدّد العميل الهدف بـ?into=<id>."}, status=status.HTTP_400_BAD_REQUEST)
        target = Customer.objects.filter(pk=into, company=self.get_company()).first()
        if target is None:
            return Response({"detail": "العميل الهدف غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        try:
            return Response(partner_merge_preview(self.get_object(), target))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="merge")
    def merge(self, request, pk=None):
        """تنفيذ دمج العميل في عميل آخر — بعد معاينة مطابقة (ه١٤)."""
        into = request.data.get("into")
        if not into:
            return Response({"detail": "حدّد العميل الهدف في into."}, status=status.HTTP_400_BAD_REQUEST)
        target = Customer.objects.filter(pk=into, company=self.get_company()).first()
        if target is None:
            return Response({"detail": "العميل الهدف غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        try:
            log = partner_merge_execute(
                source=self.get_object(),
                target=target,
                preview_token=request.data.get("preview_token", ""),
                reason=request.data.get("reason", ""),
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"merge_id": log.pk, "documents_moved": sum(row["count"] for row in log.moved)})


class SupplierViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    # تعديل حد ائتمان/خصم/شرط سداد/رقم ضريبي يغيّر تعاملًا ماليًا: حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "supplier"
    audit_fields = (
        "name",
        "credit_limit",
        "discount_percent",
        "discount_fixed",
        "payment_term",
        "tax_number",
        "is_active",
    )
    audit_label_field = "name"
    queryset = Supplier.objects.select_related("company").prefetch_related("contacts")
    serializer_class = SupplierSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "merge_preview": ("partners", "view"),
        "merge": ("partners", "edit"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="adjust-opening-balance")
    def adjust_opening_balance(self, request, pk=None):
        """تعديل الرصيد الافتتاحي بقيد فرق (2000 مقابل 3100) وسبب موثّق.

        الجسم: {"new_opening_balance": 70000, "reason": "..."}.
        """
        supplier = self.get_object()
        if not user_has_permission_in_request(request, self.get_company(), "accounting", "post"):
            return Response(
                {"detail": "تعديل الرصيد الافتتاحي يرحّل قيدًا محاسبيًا — تحتاج صلاحية ترحيل القيود (accounting:post)."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            payload = _validated(OpeningBalanceAdjustSerializer, request)
            updated = adjust_supplier_opening_balance(
                supplier=supplier,
                new_opening_balance=payload["new_opening_balance"],
                reason=payload.get("reason") or "",
                actor=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SupplierSerializer(updated).data)

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        extra = {key: value for key, value in data.items() if key not in ("name", "opening_balance", "opening_date")}
        try:
            supplier = create_supplier_with_opening(
                company=company,
                name=data["name"],
                opening_balance=data.get("opening_balance") or 0,
                opening_date=data.get("opening_date"),
                **extra,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SupplierSerializer(supplier).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="merge-preview")
    def merge_preview(self, request, pk=None):
        """معاينة دمج هذا المورّد في مورّد آخر — قراءة فقط (ه١٤)."""
        into = request.query_params.get("into")
        if not into:
            return Response({"detail": "حدّد المورّد الهدف بـ?into=<id>."}, status=status.HTTP_400_BAD_REQUEST)
        target = Supplier.objects.filter(pk=into, company=self.get_company()).first()
        if target is None:
            return Response({"detail": "المورّد الهدف غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        try:
            return Response(partner_merge_preview(self.get_object(), target))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="merge")
    def merge(self, request, pk=None):
        """تنفيذ دمج المورّد في مورّد آخر — بعد معاينة مطابقة (ه١٤)."""
        into = request.data.get("into")
        if not into:
            return Response({"detail": "حدّد المورّد الهدف في into."}, status=status.HTTP_400_BAD_REQUEST)
        target = Supplier.objects.filter(pk=into, company=self.get_company()).first()
        if target is None:
            return Response({"detail": "المورّد الهدف غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        try:
            log = partner_merge_execute(
                source=self.get_object(),
                target=target,
                preview_token=request.data.get("preview_token", ""),
                reason=request.data.get("reason", ""),
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"merge_id": log.pk, "documents_moved": sum(row["count"] for row in log.moved)})


class PartnerContactViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """جهات اتصال العملاء والموردين (ه١٥).

    تُفلتر بالشريك عبر `?customer=` أو `?supplier=`، والأساسية واحدة لكل
    شريك (الموديل يخفض غيرها تلقائيًا). الحقول القديمة على الشريك
    (اسم/تليفون/بريد) باقية كما هي.
    """

    audit_resource_type = "partner_contact"
    audit_fields = ("name", "job_title", "phone", "mobile", "email", "is_primary", "is_active")
    audit_label_field = "name"
    queryset = PartnerContact.objects.select_related("customer", "supplier", "company")
    serializer_class = PartnerContactSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "mobile", "email", "job_title"]
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "destroy": ("partners", "edit"),
    }

    def get_serializer_context(self):
        """سياق الشركة إجباريًا: بلا سياق لا يضيّق المسلسل الشريك إلى الشركة."""
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def get_queryset(self):
        queryset = super().get_queryset()
        customer = self.request.query_params.get("customer")
        supplier = self.request.query_params.get("supplier")
        if customer:
            queryset = queryset.filter(customer_id=customer)
        if supplier:
            queryset = queryset.filter(supplier_id=supplier)
        return queryset
