"""واجهات المشتريات (REST) — كل إجراءات الترحيل محمية بالأذونات."""

from datetime import date

from django.db import IntegrityError, transaction
from django.db.models import Q
from core.document_guards import assert_not_treasury_linked
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.history import DocumentHistoryMixin
from audit.services import log_action
from core.list_filters import filter_by_date_range, filter_by_status, filter_overdue_unpaid
from core.numbering import display_number
from permissions.permissions import either
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_read_scope,
    can_view_all_branches,
    fill_branch,
    scope_branch_read,
)
from reports.invoice_export import invoice_export_response

from .audit_trail import (
    GOODS_RECEIPT_AUDIT_FIELDS,
    PURCHASE_INVOICE_AUDIT_FIELDS,
    PURCHASE_ORDER_AUDIT_FIELDS,
    PURCHASE_RETURN_AUDIT_FIELDS,
    SUPPLIER_QUOTE_AUDIT_FIELDS,
    SUPPLIER_RFQ_AUDIT_FIELDS,
    PurchaseAuditMixin,
)
from .models import (
    BranchPurchasePolicy,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseReturn,
    SupplierAdvance,
    SupplierExchange,
    SupplierExchangeLine,
    SupplierPayment,
    SupplierQuote,
    SupplierRFQ,
)
from .serializers import (
    BranchPurchasePolicySerializer,
    GoodsReceiptNoteSerializer,
    PurchaseInvoiceSerializer,
    PurchaseOrderSerializer,
    PurchaseReturnSerializer,
    SupplierExchangeSerializer,
    SupplierAdvanceSerializer,
    SupplierPaymentSerializer,
    SupplierQuoteSerializer,
    RFQAwardSerializer,
    SupplierPaymentPostSerializer,
    SupplierRFQSerializer,
)
from .services import (
    approve_purchase_order,
    award_rfq,
    cancel_purchase_order,
    copy_purchase_invoice,
    create_supplier_payment,
    post_supplier_payment,
    reverse_supplier_advance,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    post_supplier_exchange,
    reverse_goods_receipt,
    reverse_purchase_invoice,
    reverse_purchase_return,
    reverse_supplier_exchange,
    reverse_supplier_payment,
    rfq_comparison,
    supplier_outstanding,
)


def _validated(serializer_class, request, context=None):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورفض الحقول المجهولة."""
    serializer = serializer_class(data=request.data, context=context or {})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _confirmed(value):
    """تأكيد صريح: True أو None — النص "false" ليس تأكيدًا."""
    return True if value else None


class PurchaseOrderViewSet(
    PurchaseAuditMixin, DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "purchase_order"
    audit_resource_type = "purchase_order"
    audit_fields = PURCHASE_ORDER_AUDIT_FIELDS
    # بنود الفواتير المرحّلة المرتبطة ببنود الأمر تُحمّل مع البنود: المتبقي
    # للفوترة (كمية الأمر − المفوتر) يُقرأ في كل صف من شاشة الأوامر،
    # واستعلام لكل بند كان سيصير N+1.
    queryset = PurchaseOrder.objects.select_related("supplier", "branch").prefetch_related(
        "lines__invoice_lines__invoice"
    )
    serializer_class = PurchaseOrderSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "history": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "approve": ("purchasing", "approve"),
        "cancel": ("purchasing", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "order_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        order = serializer.save(company=company, created_by=self.request.user)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="purchase_order",
            object_id=order.pk,
            branch=getattr(order, "branch", None),
            label=display_number(order),
            details={"total": str(order.total)},
        )

    def perform_destroy(self, instance):
        if instance.status != PurchaseOrder.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف أمر شراء بعد اعتماده."})
        assert_not_treasury_linked(instance, label="أمر الشراء")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        try:
            approve_purchase_order(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        try:
            cancel_purchase_order(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class PurchaseInvoiceViewSet(
    PurchaseAuditMixin, DocumentHistoryMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "purchase_invoice"
    audit_resource_type = "purchase_invoice"
    audit_fields = PURCHASE_INVOICE_AUDIT_FIELDS
    queryset = PurchaseInvoice.objects.select_related("supplier", "branch", "journal_entry").prefetch_related("lines")
    serializer_class = PurchaseInvoiceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "history": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "copy": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"),
        "reverse": ("purchasing", "reverse"),
    }

    def get_serializer_class(self):
        # صفحة التفاصيل وحدها تحتاج «بماذا سُدِّدت» — القائمة تبقى خفيفة.
        if self.action == "retrieve":
            from .serializers import PurchaseInvoiceDetailSerializer

            return PurchaseInvoiceDetailSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        from django.db.models import OuterRef, Subquery

        from accounting.models import JournalEntry

        qs = self.apply_branch_filter(super().get_queryset())
        # مرجع مستند العكس — نفس معالجة فاتورة البيع: Subquery واحد للصفحة،
        # ورقم العكس يظهر في صف الفاتورة المعكوسة بلا فتحها.
        reversal = JournalEntry.objects.filter(reversal_of=OuterRef("journal_entry")).order_by("-id")
        qs = qs.annotate(
            reversal_entry_number=Subquery(reversal.values("number")[:1]),
            reversal_entry_date=Subquery(reversal.values("entry_date")[:1]),
        )
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "invoice_date")
        supplier = self.request.query_params.get("supplier")
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        # ?for_allocation=1: فواتير قابلة للتخصيص فقط — غير المسددة والمسددة
        # جزئيًا (المتبقي > ٠). الفلتر في الخادم لا في الواجهة: المسددة
        # بالكامل والمرتجعة والمعكوسة لا تُعرض أصلًا عند الدفع.
        if self.request.query_params.get("for_allocation") in ("1", "true"):
            from .services import purchase_invoice_payment_map

            invoices = list(qs)
            payments = purchase_invoice_payment_map(self.get_company(), invoices)
            qs = qs.filter(
                pk__in=[
                    invoice.pk for invoice in invoices if payments.get(invoice.pk, {}).get("remaining_amount", 0) > 0
                ]
            )
        qs = filter_overdue_unpaid(
            qs,
            self.request,
            allocation_related="payment_allocations",
            allocation_scope=Q(payment_allocations__payment__status="POSTED"),
        )
        return qs

    def list(self, request, *args, **kwargs):
        # تصدير القائمة بفلاترها (?export=xlsx|csv) قبل أي ترقيم صفحات.
        exported = invoice_export_response(
            request,
            self.filter_queryset(self.get_queryset()),
            "purchase",
            company=self.get_company(),
            branch=branch_read_scope(request),
        )
        if exported is not None:
            return exported
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        invoice = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="purchase_invoice",
            object_id=invoice.pk,
            branch=getattr(invoice, "branch", None),
            label=display_number(invoice),
            details={"total": str(invoice.total)},
        )

    def perform_destroy(self, instance):
        if instance.status != PurchaseInvoice.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف فاتورة شراء مرحّلة."})
        assert_not_treasury_linked(instance, label="فاتورة الشراء")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def copy(self, request, pk=None):
        """نسخ الفاتورة مسودة جديدة برقم جديد وتاريخ جهاز المستخدم."""
        from datetime import date as _date

        raw_date = (request.data or {}).get("invoice_date")
        try:
            invoice_date = _date.fromisoformat(raw_date) if raw_date else None
        except (TypeError, ValueError):
            return Response({"detail": "تاريخ النسخ غير صالح."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            clone = copy_purchase_invoice(self.get_object(), user=request.user, invoice_date=invoice_date)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(clone).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_purchase_invoice(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        # تاريخ قيد العكس: كان الحقل يُقبل ويُتجاهل بصمت فيُؤرَّخ العكس
        # بيوم التنفيذ، فتقارير «حتى تاريخ» التاريخية تحمل الاستهلاك كأنه
        # لم يُعكس (بند منخفض — موديول المشتريات). يُقرأ ويُمرَّر للخدمة،
        # والتاريخ غير الصالح يُرفض 400 بدل التجاهل.
        raw_date = (request.data or {}).get("entry_date")
        entry_date = None
        if raw_date:
            try:
                entry_date = date.fromisoformat(str(raw_date))
            except (TypeError, ValueError):
                return Response({"detail": "تاريخ قيد العكس غير صالح."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            reverse_purchase_invoice(self.get_object(), user=request.user, entry_date=entry_date)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class PurchaseReturnViewSet(
    PurchaseAuditMixin, DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "purchase_return"
    audit_resource_type = "purchase_return"
    audit_fields = PURCHASE_RETURN_AUDIT_FIELDS
    queryset = PurchaseReturn.objects.select_related("supplier", "branch", "journal_entry").prefetch_related("lines")
    serializer_class = PurchaseReturnSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name", "purchase_invoice__number"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "history": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"),
        "reverse": ("purchasing", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "return_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        purchase_return = serializer.save(company=self.get_company())
        self.log_audit(purchase_return, "create")

    def perform_destroy(self, instance):
        if instance.status != PurchaseReturn.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف مرتجع مرحّل."})
        assert_not_treasury_linked(instance, label="مرتجع الشراء")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_purchase_return(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_purchase_return(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class SupplierPaymentViewSet(DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    def _with_invoice_status(self, data):
        """حالة سداد كل فاتورة مخصَّصة على الدفعة — نداء واحد للصفحة."""
        from core.settlement_status import attach_status, invoice_payment_statuses

        items = data.get("results") if isinstance(data, dict) and "results" in data else data
        if not isinstance(items, list):
            items = [data]
        ids = {row.get("invoice") for item in items for row in item.get("allocations") or []}
        if not ids:
            return data
        statuses = invoice_payment_statuses(self.get_company(), "purchase", ids)
        for item in items:
            attach_status(item.get("allocations"), statuses, id_key="invoice")
        return data

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        response.data = self._with_invoice_status(response.data)
        return response

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        response.data = self._with_invoice_status(response.data)
        return response

    history_resource_type = "supplier_payment"
    queryset = SupplierPayment.objects.select_related(
        "supplier", "branch", "treasury_account", "treasury_transaction__journal_entry"
    ).all()
    serializer_class = SupplierPaymentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": either(("purchasing", "view"), ("partners", "view")),
        "retrieve": either(("purchasing", "view"), ("partners", "view")),
        "history": either(("purchasing", "view"), ("partners", "view")),
        "create": either(("purchasing", "post"), ("partners", "post")),
        "update": either(("purchasing", "edit"), ("partners", "edit")),
        "partial_update": either(("purchasing", "edit"), ("partners", "edit")),
        "destroy": either(("purchasing", "delete"), ("partners", "delete")),
        "outstanding": either(("purchasing", "view"), ("partners", "view")),
        "reverse": either(("purchasing", "reverse"), ("partners", "reverse")),
        "post": either(("purchasing", "post"), ("partners", "post")),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_date_range(qs, self.request, "payment_date")
        return self.apply_branch_filter(qs)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        payment = create_supplier_payment(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            supplier=serializer.validated_data["supplier"],
            treasury_account=serializer.validated_data["treasury_account"],
            payment_date=serializer.validated_data["payment_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            allocations=serializer.validated_data.get("allocations_input"),
            draft=serializer.validated_data.get("draft", False),
            manual_allocations=serializer.validated_data.get("manual_allocations", False),
        )
        serializer.instance = payment

    def perform_destroy(self, instance):
        # المسودة تُحذف؛ ما بعد الترحيل يُعكس ولا يُحذف (المستند أثر محاسبي).
        if instance.status != SupplierPayment.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف دفعة مورّد مرحّلة — اعكسها بإجراء العكس."})
        assert_not_treasury_linked(instance, label="دفعة المورّد")
        super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_supplier_payment(
                self.get_object(),
                user=request.user,
                confirm_negative_treasury=_confirmed(
                    _validated(SupplierPaymentPostSerializer, request).get("confirm_negative_treasury")
                ),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_supplier_payment(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["get"])
    def outstanding(self, request):
        """مستحق مورّد واحد (رصيد 2000) — داخل شركة الطلب فقط.

        الشركة تأتي من الطلب نفسه (company_from_request: شركة المستخدم،
        أو شركة يختارها المشرف العام) ولا تُقرأ من الـquery string: قراءة
        ``company`` من الرابط كانت تجعل أي حامل purchasing:view يقرأ رصيد
        مورّد شركة أخرى بتمرير رقمها، لأن فحص الصلاحية يجري على شركة
        المستخدم بينما الاستعلام يقرأ شركة أخرى.
        """
        supplier_id = request.query_params.get("supplier")
        company = self.get_company()
        if not supplier_id or company is None:
            return Response({"detail": "حدد المورّد والشركة."}, status=status.HTTP_400_BAD_REQUEST)
        from partners.models import Supplier

        try:
            supplier = Supplier.objects.get(pk=supplier_id, company=company)
        except (Supplier.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "المورّد غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "supplier": supplier.id,
                "outstanding": str(supplier_outstanding(company, supplier)),
            }
        )


# ---------------------------------------------------------------------------
# الحزمة (ب): طلبات عروض أسعار الموردين (RFQ)
# ---------------------------------------------------------------------------


class SupplierRFQViewSet(PurchaseAuditMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "supplier_rfq"
    audit_fields = SUPPLIER_RFQ_AUDIT_FIELDS
    queryset = SupplierRFQ.objects.select_related("branch").prefetch_related("lines__product", "quotes__lines").all()
    serializer_class = SupplierRFQSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "notes"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "send": ("purchasing", "edit"),
        "comparison": ("purchasing", "view"),
        "award": ("purchasing", "approve"),
        "cancel": ("purchasing", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "rfq_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        rfq = serializer.save(company=self.get_company())
        log_action(
            user=self.request.user,
            company=self.get_company(),
            action="create",
            resource_type="supplier_rfq",
            object_id=rfq.pk,
            branch=getattr(rfq, "branch", None),
            label=display_number(rfq),
            details={},
        )

    def perform_destroy(self, instance):
        if instance.status != SupplierRFQ.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف طلب عروض بعد إرساله."})
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        rfq = self.get_object()
        if rfq.status != SupplierRFQ.Status.DRAFT:
            return Response({"detail": "الطلب أُرسل بالفعل."}, status=status.HTTP_400_BAD_REQUEST)
        if not rfq.lines.exists():
            return Response({"detail": "الطلب بلا بنود."}, status=status.HTTP_400_BAD_REQUEST)
        previous_status = rfq.status
        # رقم الطلب يُمنح عند الإرسال (أول خروج من المسودة).
        from core.numbering import assign_number

        assign_number(rfq, "rfq_counter", "RFQ")
        rfq.status = SupplierRFQ.Status.SENT
        rfq.save(update_fields=["number", "status"])
        self.log_status_change(rfq, "submit", from_status=previous_status)
        return Response(self.get_serializer(rfq).data)

    @action(detail=True, methods=["get"])
    def comparison(self, request, pk=None):
        return Response(rfq_comparison(self.get_object()))

    @action(detail=True, methods=["post"])
    def award(self, request, pk=None):
        rfq = self.get_object()
        quote_id = _validated(RFQAwardSerializer, request)["quote"]
        try:
            order = award_rfq(rfq, quote_id=quote_id, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        from .serializers import PurchaseOrderSerializer

        return Response(PurchaseOrderSerializer(order).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        rfq = self.get_object()
        if rfq.status in (SupplierRFQ.Status.AWARDED, SupplierRFQ.Status.CANCELLED):
            return Response({"detail": "لا يمكن إلغاء طلب بهذه الحالة."}, status=status.HTTP_400_BAD_REQUEST)
        previous_status = rfq.status
        rfq.status = SupplierRFQ.Status.CANCELLED
        rfq.save(update_fields=["status"])
        self.log_status_change(rfq, "cancel", from_status=previous_status)
        return Response(self.get_serializer(rfq).data)


class SupplierQuoteViewSet(PurchaseAuditMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """عروض أسعار الموردين — فرعُها فرعُ طلب العرض المرجعي.

    القائمة والقراءة والتعديل والحذف داخل فرع العرض، وربط العرض بطلب
    فرع آخر مرفوض على مسار الكتابة (انظر SupplierQuoteSerializer).
    """

    audit_resource_type = "supplier_quote"
    audit_fields = SUPPLIER_QUOTE_AUDIT_FIELDS
    queryset = (
        SupplierQuote.objects.select_related("rfq", "supplier").prefetch_related("lines__rfq_line__product").all()
    )
    serializer_class = SupplierQuoteSerializer
    company_field = "rfq__company"
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "send": ("purchasing", "edit"),
        "decline": ("purchasing", "edit"),
    }

    def get_queryset(self):
        qs = scope_branch_read(self.request, super().get_queryset(), "rfq__branch")
        qs = filter_by_status(qs, self.request)
        rfq = self.request.query_params.get("rfq")
        if rfq:
            qs = qs.filter(rfq_id=rfq)
        supplier = self.request.query_params.get("supplier")
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        return qs

    def perform_create(self, serializer):
        # عرض المورّد بلا حقل company: الشركة تأتي من طلبه (rfq__company).
        super().perform_create(serializer)
        self.log_audit(serializer.instance, "create")

    def perform_destroy(self, instance):
        if instance.status not in (SupplierQuote.Status.DRAFT, SupplierQuote.Status.SENT):
            raise ValidationError({"detail": "لا يمكن حذف عرض بهذه الحالة."})
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        quote = self.get_object()
        if quote.status != SupplierQuote.Status.DRAFT:
            return Response({"detail": "العرض أُرسل بالفعل."}, status=status.HTTP_400_BAD_REQUEST)
        previous_status = quote.status
        quote.status = SupplierQuote.Status.SENT
        quote.save(update_fields=["status"])
        self.log_status_change(quote, "submit", from_status=previous_status)
        return Response(self.get_serializer(quote).data)

    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        quote = self.get_object()
        if quote.status == SupplierQuote.Status.AWARDED:
            return Response({"detail": "لا يمكن رفض عرض فائز."}, status=status.HTTP_400_BAD_REQUEST)
        previous_status = quote.status
        quote.status = SupplierQuote.Status.DECLINED
        quote.save(update_fields=["status"])
        # رفض متكرر لا يغيّر حالة: لا حدث جديد بلا تغيير.
        if previous_status != SupplierQuote.Status.DECLINED:
            self.log_status_change(quote, "reject", from_status=previous_status)
        return Response(self.get_serializer(quote).data)


class GoodsReceiptNoteViewSet(PurchaseAuditMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """أذونات استلام البضاعة (GRN) المرتبطة بأوامر الشراء."""

    audit_resource_type = "goods_receipt"
    audit_fields = GOODS_RECEIPT_AUDIT_FIELDS
    queryset = (
        GoodsReceiptNote.objects.select_related("supplier", "branch", "purchase_order", "warehouse", "journal_entry")
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = GoodsReceiptNoteSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name", "purchase_order__number"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"),
        "reverse": ("purchasing", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "receipt_date")
        order = self.request.query_params.get("purchase_order")
        if order:
            qs = qs.filter(purchase_order_id=order)
        return qs

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        grn = serializer.save(company=company, created_by=self.request.user)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="goods_receipt",
            object_id=grn.pk,
            branch=getattr(grn, "branch", None),
            label=display_number(grn),
            details={"purchase_order": grn.purchase_order.number},
        )

    def perform_destroy(self, instance):
        if instance.status != GoodsReceiptNote.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف إذن استلام مرحّل — اعكسه بدلًا من ذلك."})
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_goods_receipt(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_goods_receipt(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class BranchPurchasePolicyViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سياسات شراء الفروع: تفعيل/تعطيل + موردون مسموحون لكل فرع."""

    queryset = BranchPurchasePolicy.objects.select_related("branch").prefetch_related("allowed_suppliers").all()
    serializer_class = BranchPurchasePolicySerializer
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())


class SupplierAdvanceViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """دفعات مقدمة للموردين: إنشاء (1190) + عكس؛ الاستهلاك تلقائي عند الفاتورة."""

    queryset = (
        SupplierAdvance.objects.select_related("supplier", "branch", "treasury_account")
        .prefetch_related("consumptions__invoice")
        .all()
    )
    serializer_class = SupplierAdvanceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": either(("purchasing", "view"), ("partners", "view")),
        "retrieve": either(("purchasing", "view"), ("partners", "view")),
        "create": either(("purchasing", "post"), ("partners", "post")),
        "reverse": either(("purchasing", "reverse"), ("partners", "reverse")),
    }

    def get_queryset(self):
        # عزل الفرع: القائمة والفتح والعكس (get_object) على فرع
        # المستخدم وحده، إلا مدير الشركة/صلاحية branch:all.
        qs = self.apply_branch_filter(super().get_queryset())
        return filter_by_date_range(qs, self.request, "advance_date")

    def perform_create(self, serializer):
        # الإنشاء: الفرع المختار يجب أن يكون فرع المستخدم نفسه،
        # إلا من يرى كل الفروع — فلا تُنشأ دفعة لفرع آخر.
        branch = serializer.validated_data.get("branch")
        user = self.request.user
        if branch is not None and branch.pk != getattr(user, "branch_id", None):
            if not can_view_all_branches(user, self.get_company()):
                raise PermissionDenied("ليس لديك صلاحية إنشاء دفعة مقدمة لفرع آخر.")
        advance = serializer.save(company=self.get_company())
        if getattr(advance, "_idempotent_replay", False):
            # إعادة إرسال بنفس المفتاح: لا سجل تدقيق ثانٍ ولا إنشاء مزدوج.
            return
        log_action(
            user=self.request.user,
            company=self.get_company(),
            action="create",
            resource_type="supplier_advance",
            object_id=advance.pk,
            branch=getattr(advance, "branch", None),
            label=display_number(advance),
            details={"amount": str(advance.amount), "supplier": advance.supplier.name},
        )

    def create(self, request, *args, **kwargs):
        from .services import supplier_advance_idempotency_payload_hash

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company = self.get_company()
        data = serializer.validated_data
        key = (data.get("idempotency_key") or "").strip()

        def replay_response(existing):
            expected_hash = supplier_advance_idempotency_payload_hash(
                branch=data.get("branch"),
                supplier=data.get("supplier"),
                treasury_account=data.get("treasury_account"),
                amount=data.get("amount"),
                advance_date=data.get("advance_date"),
                notes=data.get("notes", ""),
                ledger_account=data.get("ledger_account"),
            )
            if existing.idempotency_payload_hash != expected_hash:
                return Response(
                    {"detail": "مفتاح عدم التكرار مستخدم لدفعة مقدمة ببيانات مختلفة."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)

        if key:
            existing = SupplierAdvance.objects.filter(company=company, idempotency_key=key).first()
            if existing is not None:
                return replay_response(existing)
        try:
            # savepoint: IntegrityError من قيد المفتاح لا يفسد معاملة الطلب
            # (ATOMIC_REQUESTS) فنقدر نقرأ السجل الذي سبقنا بعدها.
            with transaction.atomic():
                self.perform_create(serializer)
        except IntegrityError:
            # طلبان متزامنان بالمفتاح نفسه: قيد الشركة/المفتاح هو الحارس.
            existing = SupplierAdvance.objects.filter(company=company, idempotency_key=key).first() if key else None
            if existing is None:
                raise
            return replay_response(existing)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if getattr(serializer.instance, "_idempotent_replay", False):
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_supplier_advance(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class SupplierExchangeViewSet(
    PurchaseAuditMixin, DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """تبديل مورّد: مرتجع شراء + فاتورة بديل، والفرق وحده على حساب المورّد."""

    history_resource_type = "supplier_exchange"
    audit_resource_type = "supplier_exchange"
    audit_fields = ("supplier", "branch", "purchase_invoice", "exchange_date", "status", "difference", "notes")
    queryset = (
        SupplierExchange.objects.select_related(
            "supplier", "branch", "purchase_invoice", "purchase_return", "replacement_invoice"
        )
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = SupplierExchangeSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name", "purchase_invoice__number"]
    permission_map = {
        "list": ("purchasing", "view"),
        "retrieve": ("purchasing", "view"),
        "history": ("purchasing", "view"),
        "report": ("purchasing", "view"),
        "create": ("purchasing", "create"),
        "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"),
        "reverse": ("purchasing", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "exchange_date")
        return self.apply_branch_filter(qs)

    def perform_destroy(self, instance):
        """المسودة وحدها تُحذف: المرحّل أثر في الدفاتر، تصحيحه بالعكس."""
        if instance.status != SupplierExchange.Status.DRAFT:
            raise ValidationError({"detail": "لا يمكن حذف تبديل مرحّل — اعكسه بدلًا من حذفه."})
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_supplier_exchange(self.get_object(), created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_supplier_exchange(
                self.get_object(),
                created_by=request.user,
                reason=request.data.get("reason") or "",
                entry_date=request.data.get("entry_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["get"])
    def report(self, request):
        """تقرير تبديلات الموردين: تاريخ · مورّد · الصنفان · الفرق."""
        rows = []
        for exchange in self.get_queryset().prefetch_related("lines__product"):
            returned = [line for line in exchange.lines.all() if line.side == SupplierExchangeLine.Side.RETURNED]
            replacement = [line for line in exchange.lines.all() if line.side == SupplierExchangeLine.Side.REPLACEMENT]

            def _items(lines):
                return "، ".join(f"{line.product.name} × {line.quantity}" for line in lines)

            rows.append(
                {
                    "id": exchange.pk,
                    "number": display_number(exchange),
                    "exchange_date": exchange.exchange_date,
                    "supplier": exchange.supplier_id,
                    "supplier_name": exchange.supplier.name if exchange.supplier_id else "",
                    "status": exchange.status,
                    "returned_items": _items(returned),
                    "replacement_items": _items(replacement),
                    "returned_total": exchange.returned_total,
                    "replacement_total": exchange.replacement_total,
                    "difference": exchange.difference,
                    "purchase_invoice_number": (
                        exchange.purchase_invoice.number if exchange.purchase_invoice_id else ""
                    ),
                }
            )
        return Response(rows)
