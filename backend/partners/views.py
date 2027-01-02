"""واجهات الشركاء: العملاء والموردون (الرصيد الافتتاحي يرحّل قيدًا)."""

from decimal import Decimal, InvalidOperation

from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.mixins import AuditLogMixin
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin, company_from_request
from permissions.services import user_has_permission_in_request

from .models import Customer, PartnerContact, PaymentTerm, Supplier
from .serializers import (
    PartnerContactSerializer,
    CustomerSerializer,
    OpeningBalanceAdjustSerializer,
    PaymentTermSerializer,
    SupplierSerializer,
)
from .services import (
    merge_parties,
    merge_preview,
    adjust_customer_opening_balance,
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
    queryset = Customer.objects.select_related("company")
    serializer_class = CustomerSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
        "merge": ("partners", "edit"),
        # معاينة الدمج تقرأ نفس صلاحية التنفيذ: تعرض ما سينتقل قبل التأكيد.
        "merge_preview": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["get"], url_path="merge-preview")
    def merge_preview(self, request, pk=None):
        """ما سيتنقل في الدمج قبل تنفيذه (ه١٤): مستندات · أرصدة · جهات اتصال · تعارضات."""
        primary = self.get_object()
        duplicate_id = request.query_params.get("duplicate")
        if not duplicate_id:
            return Response({"detail": "حدّد الطرف المكرر (duplicate)."}, status=status.HTTP_400_BAD_REQUEST)
        duplicate = self.get_queryset().filter(pk=duplicate_id).first()
        if duplicate is None:
            return Response({"detail": "الطرف المكرر غير موجود في شركتك."}, status=status.HTTP_404_NOT_FOUND)
        try:
            return Response(merge_preview(primary, duplicate))
        except ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            return Response({"detail": str(detail)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def merge(self, request, pk=None):
        """دمج طرف مكرر في هذا الطرف (ه١٤ — قرار أحمد ٢٩/١٢).

        الجسم: {"duplicate": <id>, "confirm_conflict": false}. الدمج يرفض
        لو البيانات الأساسية متعارضة إلا بتأكيد صريح، ولا يحذف المكرر: يقفله
        ويعلّمه «مدمج في» بعد نقل مستنداته وأرصدته للأساسي.
        """
        primary = self.get_object()
        duplicate_id = request.data.get("duplicate")
        if not duplicate_id:
            return Response({"detail": "حدّد الطرف المكرر (duplicate)."}, status=status.HTTP_400_BAD_REQUEST)
        duplicate = self.get_queryset().filter(pk=duplicate_id).first()
        if duplicate is None:
            return Response({"detail": "الطرف المكرر غير موجود في شركتك."}, status=status.HTTP_404_NOT_FOUND)
        try:
            summary = merge_parties(
                primary,
                duplicate,
                actor=request.user,
                confirm_conflict=bool(request.data.get("confirm_conflict")),
            )
        except ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            return Response({"detail": str(detail)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(summary)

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
    queryset = Supplier.objects.select_related("company")
    serializer_class = SupplierSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
        "merge": ("partners", "edit"),
        # معاينة الدمج تقرأ نفس صلاحية التنفيذ: تعرض ما سينتقل قبل التأكيد.
        "merge_preview": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["get"], url_path="merge-preview")
    def merge_preview(self, request, pk=None):
        """ما سيتنقل في الدمج قبل تنفيذه (ه١٤): مستندات · أرصدة · جهات اتصال · تعارضات."""
        primary = self.get_object()
        duplicate_id = request.query_params.get("duplicate")
        if not duplicate_id:
            return Response({"detail": "حدّد الطرف المكرر (duplicate)."}, status=status.HTTP_400_BAD_REQUEST)
        duplicate = self.get_queryset().filter(pk=duplicate_id).first()
        if duplicate is None:
            return Response({"detail": "الطرف المكرر غير موجود في شركتك."}, status=status.HTTP_404_NOT_FOUND)
        try:
            return Response(merge_preview(primary, duplicate))
        except ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            return Response({"detail": str(detail)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def merge(self, request, pk=None):
        """دمج طرف مكرر في هذا الطرف (ه١٤ — قرار أحمد ٢٩/١٢).

        الجسم: {"duplicate": <id>, "confirm_conflict": false}. الدمج يرفض
        لو البيانات الأساسية متعارضة إلا بتأكيد صريح، ولا يحذف المكرر: يقفله
        ويعلّمه «مدمج في» بعد نقل مستنداته وأرصدته للأساسي.
        """
        primary = self.get_object()
        duplicate_id = request.data.get("duplicate")
        if not duplicate_id:
            return Response({"detail": "حدّد الطرف المكرر (duplicate)."}, status=status.HTTP_400_BAD_REQUEST)
        duplicate = self.get_queryset().filter(pk=duplicate_id).first()
        if duplicate is None:
            return Response({"detail": "الطرف المكرر غير موجود في شركتك."}, status=status.HTTP_404_NOT_FOUND)
        try:
            summary = merge_parties(
                primary,
                duplicate,
                actor=request.user,
                confirm_conflict=bool(request.data.get("confirm_conflict")),
            )
        except ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            return Response({"detail": str(detail)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(summary)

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


class PartnerContactViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """جهات اتصال العميل/المورد: ?customer= أو ?supplier= للتصفية."""

    audit_resource_type = "partner_contact"
    audit_fields = ("name", "job_title", "phone", "mobile", "email", "is_primary", "is_active")
    audit_label_field = "name"
    queryset = PartnerContact.objects.select_related("company", "customer", "supplier")
    serializer_class = PartnerContactSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "mobile", "email", "job_title"]
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "edit"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "destroy": ("partners", "edit"),
    }

    def get_queryset(self):
        queryset = super().get_queryset()
        customer = self.request.query_params.get("customer")
        supplier = self.request.query_params.get("supplier")
        if customer:
            queryset = queryset.filter(customer_id=customer)
        if supplier:
            queryset = queryset.filter(supplier_id=supplier)
        return queryset

    def perform_create(self, serializer):
        company = company_from_request(self.request)
        if company is None:
            raise ValidationError({"detail": "لا توجد شركة نشطة."})
        self._assert_same_company(serializer.validated_data, company)
        self._clear_primary_before_save(serializer.validated_data, company)
        serializer.save(company=company)

    @staticmethod
    def _assert_same_company(data, company):
        owner = data.get("customer") or data.get("supplier")
        if owner is not None and owner.company_id != company.pk:
            raise ValidationError({"customer": "الطرف تابع لشركة أخرى."})

    @staticmethod
    def _clear_primary_before_save(data, company, *, exclude_pk=None):
        """رئيسية واحدة لكل طرف: تُلغى القديمة **قبل** حفظ الجديدة.

        القيد الفريد الشرطي في قاعدة البيانات يرفض وجود رئيسيتين ولو
        للحظة، فالإلغاء بعد الحفظ كان يرفع IntegrityError بدل أن يستبدل.
        """
        if not data.get("is_primary"):
            return
        customer = data.get("customer")
        supplier = data.get("supplier")
        others = PartnerContact.objects.filter(company_id=company.pk, is_primary=True)
        if exclude_pk is not None:
            others = others.exclude(pk=exclude_pk)
        if customer is not None:
            others = others.filter(customer_id=customer.pk)
        elif supplier is not None:
            others = others.filter(supplier_id=supplier.pk)
        else:
            return
        others.update(is_primary=False)

    def perform_update(self, serializer):
        # الطرف لا يُنقل بين عميل ومورد بعد الإنشاء: نقل جهة اتصال يغيّر
        # صاحبها بصمت. تُنشأ جهة جديدة على الطرف الآخر وتُعطَّل القديمة.
        if "customer" in serializer.validated_data or "supplier" in serializer.validated_data:
            instance = serializer.instance
            new_customer = serializer.validated_data.get("customer", instance.customer)
            new_supplier = serializer.validated_data.get("supplier", instance.supplier)
            if (new_customer and new_customer.pk) != (instance.customer_id) or (new_supplier and new_supplier.pk) != (
                instance.supplier_id
            ):
                raise ValidationError({"customer": "لا يمكن نقل جهة الاتصال لطرف آخر — أنشئ جهة جديدة."})
        company = serializer.instance.company
        self._assert_same_company(serializer.validated_data, company)
        self._clear_primary_before_save(serializer.validated_data, company, exclude_pk=serializer.instance.pk)
        serializer.save()
