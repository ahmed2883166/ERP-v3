import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import (
    Case,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Prefetch,
    ProtectedError,
    Q,
    Subquery,
    Sum,
    When,
)
from core.document_guards import assert_not_treasury_linked
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.db.models.lookups import IsNull
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.history import DocumentHistoryMixin
from audit.services import audit_values, log_action, log_model_change
from core.list_filters import filter_by_date_range, filter_by_status, filter_overdue_unpaid
from core.numbering import assign_number, display_number
from core.models import Branch
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_from_request,
    branch_read_scope,
    can_view_all_branches,
    company_from_request,
    fill_branch,
)
from permissions.permissions import either
from permissions.services import user_has_permission, user_has_permission_in_request
from reports.exporting import export_response
from reports.invoice_export import invoice_export_response

from .models import (
    Category,
    CustomerAdvance,
    CustomerAdvanceAllocation,
    CustomerAdvanceRecognition,
    CustomerAdvanceScheduleLine,
    CustomerAdvanceRefund,
    CustomerReceipt,
    DeliveryNote,
    InventoryValuationAssessment,
    OpeningStock,
    PosSession,
    Product,
    ProductBatch,
    ProductExchange,
    ProductExchangeLine,
    ProductSerial,
    ProductUnit,
    SalesInvoice,
    SalesmanCommission,
    SalesmanCommissionSettlement,
    SalesInvoiceAdjustment,
    SalesInvoiceAdjustmentItem,
    SalesOrder,
    SalesQuotation,
    SalesReturn,
    Stock,
    StockAdjustment,
    StockCountSession,
    StockCostLayer,
    StockMovement,
    StockTransfer,
    StockTransferReceipt,
    UnitOfMeasure,
)
from .serializers import (
    SalesmanCommissionSerializer,
    SalesmanCommissionSettlementSerializer,
    CategorySerializer,
    CustomerAdvanceAllocateSerializer,
    CustomerAdvanceAutoAllocationLockSerializer,
    CustomerAdvanceRecognizeSerializer,
    CustomerAdvanceRefundRequestSerializer,
    CustomerAdvanceScheduleLineSerializer,
    CustomerAdvanceSchedulePostSerializer,
    CustomerAdvanceSerializer,
    CustomerReceiptSerializer,
    DeliveryNoteSerializer,
    InventoryValuationAssessmentSerializer,
    OpeningStockReverseSerializer,
    OpeningStockSerializer,
    PosPreviewSerializer,
    PosSaleSerializer,
    PosSessionCloseSerializer,
    PosSessionSerializer,
    ProductBatchSerializer,
    ProductSerializer,
    ProductExchangeSerializer,
    ProductSerialSerializer,
    SalesInvoiceAdjustmentItemSerializer,
    SalesInvoiceAdjustmentSerializer,
    SalesInvoicePostSerializer,
    SalesInvoiceReasonSerializer,
    SalesInvoiceReverseSerializer,
    SalesInvoiceSerializer,
    SalesOrderConvertSerializer,
    SalesOrderSerializer,
    SalesQuotationSerializer,
    SalesReturnPostSerializer,
    SalesReturnSerializer,
    StockAdjustmentSerializer,
    StockAdjustmentPostSerializer,
    StockCountAddLineSerializer,
    StockCountApproveSerializer,
    StockCountSessionSerializer,
    StockCountSubmitSerializer,
    StockCostLayerSerializer,
    StockTransferPostSerializer,
    StockTransferReceiveSerializer,
    StockTransferReverseSerializer,
    StockTransferShipSerializer,
    StockMovementSerializer,
    StockSerializer,
    StockTransferReceiptSerializer,
    StockTransferSerializer,
    UnitOfMeasureSerializer,
    ProductUnitSerializer,
)
from .payment_guards import PaymentLineError
from .services import (
    accept_quotation,
    post_commission_settlement,
    approve_count_session,
    approve_sales_invoice,
    cancel_count_session,
    cancel_delivery_note,
    close_pos_session,
    customer_receipt_idempotency_payload_hash,
    compute_invoice_totals,
    copy_sales_invoice,
    create_opening_stock,
    reverse_opening_stock,
    convert_order_to_invoice,
    delete_sales_invoice_draft,
    convert_quotation_to_order,
    count_session_variances,
    post_delivery_note,
    post_product_exchange,
    post_sales_invoice,
    post_sales_return,
    post_nrv_assessment,
    post_stock_adjustment,
    post_stock_transfer,
    receive_stock_transfer,
    release_sales_order_reservations,
    reserve_sales_order,
    reverse_nrv_assessment,
    ship_stock_transfer,
    pos_sale,
    preview_pos_sale,
    reject_sales_invoice,
    reverse_product_exchange,
    reverse_sales_invoice,
    reverse_sales_return,
    save_counted_quantities,
    start_count_session,
    stock_movement_ledger,
    submit_count_session,
    submit_sales_invoice,
    z_report,
    cancel_approved_sales_invoice,
    return_sales_invoice_to_draft,
)
from core.clock import today as clock_today

RETAIL_READ = ("retail", "view")

# حقول فئة المنتج التي يُتتبَّع تعديلها: الفئة تصنّف الأصناف وتحدد
# تقاريرها، فتغييرها تغيير إداري يجب أن يُعرف فاعله.
_CATEGORY_AUDIT_FIELDS = ("name", "parent", "description")


class CategoryViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "unlinked": RETAIL_READ,
        "adopt": ("retail", "create"),
    }

    @action(detail=False, methods=["get"])
    def unlinked(self, request):
        """حسابات دليل في شجرة المخزون/التكلفة/الإيراد بلا تصنيف يربطها."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from .accounts import unlinked_product_accounts

        return Response(unlinked_product_accounts(company))

    @action(detail=False, methods=["post"])
    def adopt(self, request):
        """إنشاء تصنيف من حساب دليل غير مربوط (فردي أو «ربط الكل»)."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.models import ChartOfAccount
        from .accounts import PRODUCT_ACCOUNT_FIELDS, unlinked_product_accounts

        if request.data.get("all"):
            rows = unlinked_product_accounts(company)
        else:
            account = (
                ChartOfAccount.objects.filter(pk=request.data.get("account"), company=company).first()
                if request.data.get("account")
                else None
            )
            if account is None:
                return Response({"detail": "حساب الدليل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            field = request.data.get("field")
            if field not in PRODUCT_ACCOUNT_FIELDS:
                return Response({"detail": "حدّد الحقل الذي يُربط به الحساب."}, status=status.HTTP_400_BAD_REQUEST)
            rows = [{"id": account.pk, "code": account.code, "name_ar": account.name_ar, "field": field}]
        created = []
        for row in rows:
            category, _is_new = Category.objects.get_or_create(
                company=company, name=row["name_ar"], defaults={row["field"]: ChartOfAccount.objects.get(pk=row["id"])}
            )
            if _is_new:
                log_model_change(
                    instance=category,
                    fields=_CATEGORY_AUDIT_FIELDS,
                    action="create",
                    resource_type="product_category",
                    user=request.user,
                    label=category.name,
                )
            created.append(CategorySerializer(category, context=self.get_serializer_context()).data)
        if not created:
            return Response({"detail": "لا توجد حسابات غير مربوطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(created, status=status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        """إنشاء فئة يُسجَّل بلقطة كاملة وفاعل — كبيانات الصنف نفسها."""
        super().perform_create(serializer)
        category = serializer.instance
        log_model_change(
            instance=category,
            fields=_CATEGORY_AUDIT_FIELDS,
            action="create",
            resource_type="product_category",
            user=self.request.user,
            label=category.name,
        )

    def perform_update(self, serializer):
        """تعديل الفئة يُسجَّل بالقيم القديمة والجديدة، ولا حدث إن لم يتغيّر شيء."""
        before = audit_values(serializer.instance, _CATEGORY_AUDIT_FIELDS)
        category = serializer.save()
        log_model_change(
            instance=category,
            fields=_CATEGORY_AUDIT_FIELDS,
            action="update",
            resource_type="product_category",
            user=self.request.user,
            label=category.name,
            before=before,
        )

    def perform_destroy(self, instance):
        # المعرّف والوسم يُحفظان قبل الحذف لأن الصف يختفي بعده.
        category_id, company, label = instance.pk, instance.company, instance.name
        super().perform_destroy(instance)
        log_model_change(
            instance=instance,
            fields=_CATEGORY_AUDIT_FIELDS,
            action="delete",
            resource_type="product_category",
            user=self.request.user,
            company=company,
            object_id=category_id,
            label=label,
        )


class UnitOfMeasureViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """وحدات القياس للشركة — الشاشة التي يُدخَل فيها القياس.

    الحذف ممنوع لوحدة مستخدمة (صنف أساسي/بديل أو مستند مرحّل): الإيقاف
    بديله، فالمستندات القديمة تظل تحمل اسم الوحدة ومعاملها.
    """

    queryset = UnitOfMeasure.objects.all()
    serializer_class = UnitOfMeasureSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }

    def perform_destroy(self, instance):
        try:
            super().perform_destroy(instance)
        except ProtectedError as exc:
            raise DRFValidationError(
                {"detail": "الوحدة مستخدمة في صنف أو مستند ولا يمكن حذفها — أوقفها بدلًا من ذلك."}
            ) from exc


class ProductUnitViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """الوحدات البديلة للأصناف: وحدة + معامل تحويل + سعر لكل وحدة."""

    # الشركة تُشتق من الصنف: ProductUnit نفسها بلا حقل company (الوحدة
    # والصنف كلاهما داخل شركة واحدة)، فالفلترة عبر مسار الصنف.
    company_field = "product__company"
    queryset = ProductUnit.objects.select_related("product", "unit").all()
    serializer_class = ProductUnitSerializer
    filter_backends = [SearchFilter]
    search_fields = ["product__name", "unit__name"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        return qs


class ProductViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Product.objects.select_related("category", "base_unit").all()
    serializer_class = ProductSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "sku", "barcode"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        # الصورة: القراءة بصلاحية العرض، والرفع/الحذف يُفحصان داخل
        # الإجراء بصلاحية التعديل (خريطة الصلاحيات قيمة واحدة لكل إجراء).
        "image": RETAIL_READ,
        "item_card": RETAIL_READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        barcode = self.request.query_params.get("barcode")
        if barcode:
            qs = qs.filter(barcode=barcode)
        return qs

    # صيغ الصورة المقبولة تُحدَّد من بايتات الملف لا ترويسته (نفس قاعدة
    # شعار الشركة): SVG مستبعد لأنه قابل للتنفيذ لا صورة.
    IMAGE_MAX_BYTES = 2 * 1024 * 1024
    IMAGE_SIGNATURES = (
        (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
        (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    )

    @classmethod
    def _sniff_image(cls, upload):
        head = upload.read(32)
        upload.seek(0)
        if b"<svg" in head.lower() or head.lstrip().startswith((b"<?xml", b"<")):
            return None
        for signature, content_type, extension in cls.IMAGE_SIGNATURES:
            if head.startswith(signature):
                return content_type, extension
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp", ".webp"
        return None

    @action(detail=True, methods=["get", "post", "delete"], url_path="image")
    def image(self, request, pk=None):
        """صورة الصنف: GET يعرضها، POST يرفعها (multipart: file)، DELETE يحذفها."""
        from django.http import FileResponse, Http404
        from rest_framework.exceptions import PermissionDenied

        product = self.get_object()
        if request.method == "GET":
            if not product.image:
                raise Http404("لا صورة لهذا الصنف.")
            extension = product.image.name.rsplit(".", 1)[-1].lower()
            content_type = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}.get(
                extension, "application/octet-stream"
            )
            return FileResponse(product.image.open("rb"), content_type=content_type)
        if not user_has_permission_in_request(request, self.get_company(), "retail", "edit"):
            raise PermissionDenied("رفع صورة الصنف يحتاج صلاحية تعديل الأصناف (retail:edit).")
        if request.method == "DELETE":
            if product.image:
                product.image.delete(save=True)
            return Response({"has_image": False})
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "أرسل الصورة في الحقل file."}, status=status.HTTP_400_BAD_REQUEST)
        sniffed = self._sniff_image(upload)
        if sniffed is None:
            return Response(
                {"detail": "صيغة غير مدعومة — الصور المقبولة PNG أو JPG أو WEBP (SVG غير مقبول)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        content_type, extension = sniffed
        declared = (getattr(upload, "content_type", "") or "").split(";")[0].strip().lower()
        if declared and declared != content_type:
            return Response(
                {"detail": "محتوى الملف لا يطابق نوعه — أرسل صورة PNG أو JPG أو WEBP."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if upload.size > self.IMAGE_MAX_BYTES:
            return Response({"detail": "حجم الصورة أكبر من 2 ميجابايت."}, status=status.HTTP_400_BAD_REQUEST)
        if product.image:
            product.image.delete(save=False)
        product.image.save(f"product-{product.pk}{extension}", upload, save=True)
        log_action(
            user=request.user,
            company=self.get_company(),
            action="update",
            resource_type="product_image",
            object_id=product.pk,
            label=f"صورة الصنف {product.name}",
            details={"content_type": content_type, "bytes": upload.size},
        )
        return Response({"has_image": True})

    @action(detail=True, methods=["get"], url_path="item-card")
    def item_card(self, request, pk=None):
        """كارت الصنف: مخزون كل مخزن + حركات + مشترون/موردون + ربحية.

        فلاتر: date_from/date_to/warehouse/direction=in|out/partner (بحث).
        النطاق فرعي: صاحب كل الفروع يرى الشركة كلها، وغيره فرعه وحده.
        التكلفة والقيمة والربحية لمن يملك retail:view_cost وحده.
        """
        from .item_card import item_card as build_item_card

        product = self.get_object()
        company = self.get_company()
        params = request.query_params
        return Response(
            build_item_card(
                company,
                product,
                branch=branch_read_scope(request),
                date_from=params.get("date_from") or None,
                date_to=params.get("date_to") or None,
                warehouse_id=params.get("warehouse") or None,
                direction=params.get("direction") or None,
                partner_query=params.get("partner") or "",
                can_view_cost=user_has_permission_in_request(request, company, "retail", "view_cost"),
            )
        )


class StockViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Stock.objects.select_related("product", "branch", "warehouse").all()
    serializer_class = StockSerializer
    filter_backends = [SearchFilter]
    search_fields = ["product__name", "product__sku", "product__barcode"]
    permission_map = {"list": RETAIL_READ, "retrieve": RETAIL_READ}

    def get_queryset(self):
        # الفرع النشط (ترويسة/معامل/فرع المستخدم) يحل محل مرشح ?branch=
        # القديم — نفس المعامل يقرأه المزيج، فلا ازدواج.
        qs = self.apply_branch_filter(super().get_queryset())
        # حد إعادة الطلب على المنتج، فيُقارن بإجمالي الفرع عبر مخازنه.
        branch_totals = (
            Stock.objects.filter(
                company_id=OuterRef("company_id"),
                branch_id=OuterRef("branch_id"),
                product_id=OuterRef("product_id"),
            )
            .values("company_id", "branch_id", "product_id")
            .annotate(total=Sum("quantity"))
            .values("total")
        )
        qs = qs.annotate(
            branch_quantity=Subquery(branch_totals, output_field=DecimalField(max_digits=14, decimal_places=3))
        )
        # احسب مجموع طبقات FIFO ضمن نفس استعلام القائمة؛ المخزن الفارغ
        # يطابق الطبقات القديمة ذات المخزن الفارغ فقط (NULL لا يساوي NULL).
        layers = (
            StockCostLayer.objects.filter(
                company_id=OuterRef("company_id"),
                branch_id=OuterRef("branch_id"),
                product_id=OuterRef("product_id"),
                quantity__gt=0,
            )
            .filter(
                Q(warehouse_id=OuterRef("warehouse_id"))
                | Q(IsNull(OuterRef("warehouse_id"), True), warehouse_id__isnull=True)
            )
            .order_by()
            .values("product_id")
            .annotate(qty=Sum("quantity"), value=Sum(F("quantity") * F("unit_cost")))
        )
        fallback = Q(average_cost_initialized=False, average_cost__lte=0)
        qs = qs.annotate(
            layer_cost_qty=Case(When(fallback, then=Subquery(layers.values("qty")))),
            layer_cost_value=Case(When(fallback, then=Subquery(layers.values("value")))),
        )
        low = self.request.query_params.get("low_stock")
        if low == "1":
            qs = qs.filter(
                product__reorder_level__gt=0,
                branch_quantity__lte=F("product__reorder_level"),
            )
        # ?slow=90 — أصناف لها رصيد ولم تتحرك منذ ٩٠ يومًا (نفس تعريف بطاقة
        # لوحة التحكم)، بتعبير فرعي واحد بدل حلقة على الأصناف.
        slow = self.request.query_params.get("slow")
        if slow:
            try:
                days = max(1, min(int(slow), 3650))
            except (TypeError, ValueError):
                days = 90
            recent = StockMovement.objects.filter(
                company_id=OuterRef("company_id"),
                branch_id=OuterRef("branch_id"),
                product_id=OuterRef("product_id"),
                movement_date__gte=clock_today() - datetime.timedelta(days=days),
            )
            qs = qs.filter(quantity__gt=0).annotate(_has_recent=Exists(recent)).filter(_has_recent=False)
        warehouse = self.request.query_params.get("warehouse")
        if warehouse:
            qs = qs.filter(warehouse_id=warehouse)
        in_transit = self.request.query_params.get("in_transit")
        if in_transit in ("0", "1"):
            # مخزون في الطريق: أرصدة المخازن العابرة (تحويلات مشحونة
            # لم تُستلم) ظاهرة هنا ولا تُحتسب متاحة للبيع.
            qs = qs.filter(warehouse__is_transit=(in_transit == "1"))
        return qs


def _validated(serializer_class, request, context=None):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورفض الحقول المجهولة."""
    serializer = serializer_class(data=request.data, context=context or {})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _resolve_posting_warehouse(company, branch, warehouse, location):
    """مخزن/موقع الصرف لترحيل بيع: المحدد صراحةً، وإلا (None, None) = الافتراضي.

    المخزن المحدد يجب أن يكون من شركة المستند وفرعه — وإلا خرجت الحركة
    من مخزن فرع آخر أو من شركة أخرى. والموقع يجب أن يتبع المخزن نفسه.
    """
    from warehouses.services import resolve_warehouse

    if location is not None and warehouse is None:
        warehouse = location.warehouse
    if warehouse is None:
        return None, None
    if branch is None:
        raise ValueError("حدد فرع المستند قبل اختيار مخزن الصرف.")
    warehouse = resolve_warehouse(company, branch, warehouse)
    if location is not None and (location.company_id != company.pk or location.warehouse_id != warehouse.pk):
        raise ValueError("موقع الصرف لا يتبع مخزن الصرف المحدد.")
    return warehouse, location


def _posting_warehouse_and_location(invoice, payload):
    """مخزن/موقع ترحيل فاتورة بيع من حمولة الطلب."""
    return _resolve_posting_warehouse(
        invoice.company, invoice.branch, payload.get("warehouse"), payload.get("location")
    )


class OpeningStockViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """افتتاح مخزون مخصص — إنشاء بالخدمة، لا تعديل/حذف مباشر، العكس موثق."""

    queryset = OpeningStock.objects.select_related("product", "branch", "warehouse").all()
    serializer_class = OpeningStockSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "reverse": ("retail", "edit"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            entry = create_opening_stock(
                company=self.get_company(),
                branch=data["branch"],
                product=data["product"],
                quantity=data["quantity"],
                unit_cost=data["unit_cost"],
                opening_date=data["opening_date"],
                warehouse=data.get("warehouse"),
                notes=data.get("notes", ""),
                created_by=request.user,
                batch_number=data.get("batch_number", ""),
                expiry_date=data.get("expiry_date"),
                serial_numbers=data.get("serial_numbers") or [],
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(entry).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            data = _validated(OpeningStockReverseSerializer, request)
            entry = reverse_opening_stock(
                self.get_object(),
                reason=data.get("reason", ""),
                created_by=request.user,
                branch=self.get_active_branch(),
                entry_date=data.get("entry_date"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(entry).data)


class StockCostLayerViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """طبقات التكلفة: نطاق الفرع النشط لا مرشح ?branch= حر.

    الشركة وحدها كانت النطاق، فمستخدم فرع يقرأ تكلفة وحركة فرع آخر
    بمرشح ?branch= أو بمعرفة رقم السجل.
    """

    queryset = StockCostLayer.objects.select_related("product", "branch", "warehouse").all()
    serializer_class = StockCostLayerSerializer
    permission_map = {"list": RETAIL_READ, "retrieve": RETAIL_READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        warehouse = self.request.query_params.get("warehouse")
        if warehouse:
            qs = qs.filter(warehouse_id=warehouse)
        return qs


class StockMovementViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """حركات المخزون: نطاق الفرع النشط لا مرشح ?branch= حر.

    حركة فرع آخر تحمل تكلفتها ومصدرها (نوع المستند ورقمه)؛ فالمرشح
    الحر أو معرف السجل المباشر كانا يكشفان حركة وتكلفة فرع آخر.
    """

    queryset = StockMovement.objects.select_related("product", "branch", "warehouse", "location").all()
    serializer_class = StockMovementSerializer
    permission_map = {"list": RETAIL_READ, "retrieve": RETAIL_READ, "ledger": RETAIL_READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        warehouse = self.request.query_params.get("warehouse")
        if warehouse:
            qs = qs.filter(warehouse_id=warehouse)
        location = self.request.query_params.get("location")
        if location:
            qs = qs.filter(location_id=location)
        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        # تاريخ الحركة (تاريخ المستند) كتاريخ (لا وقت) حتى يشمل يوم
        # النهاية كاملًا، والحركة بلا تاريخ مستند تُقرأ بتاريخ إنشائها.
        from django.db.models.functions import Coalesce, TruncDate

        qs = qs.annotate(ledger_date=Coalesce("movement_date", TruncDate("created_at")))
        qs = filter_by_date_range(qs, self.request, "ledger_date")
        return qs.order_by("ledger_date", "id")

    @action(detail=False, methods=["get"], url_path="ledger")
    def ledger(self, request):
        """سجل حركة مخزون: رصيد افتتاحي + كل حركة (داخل/خارج) + رصيد جارٍ.
        ?product=<id>&date_from=&date_to=&branch=&kind= — المنتج اختياري:
        بلا منتج يعرض حركات كل الأصناف في الفترة (الفلتر اختياري لا شرط)."""

        product_id = request.query_params.get("product")
        product = None
        if product_id:
            try:
                product = Product.objects.get(pk=product_id, company=self.get_company())
            except Product.DoesNotExist:
                return Response({"detail": "المنتج غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        params = request.query_params
        # الفرع النشط (ترويسة/معامل/فرع المستخدم): فرع آخر يُرفض، و?branch=
        # ليس مرشحًا حرًا يُقرأ به دفتر حركة فرع آخر.
        branch = branch_from_request(request)
        warehouse = None
        warehouse_id = params.get("warehouse")
        if warehouse_id:
            from warehouses.models import Warehouse

            warehouse = Warehouse.objects.filter(pk=warehouse_id, company=self.get_company()).first()
        location = None
        location_id = params.get("location")
        if location_id:
            from warehouses.models import StorageLocation

            location = StorageLocation.objects.filter(pk=location_id, company=self.get_company()).first()
        return Response(
            stock_movement_ledger(
                company=self.get_company(),
                product=product,
                date_from=params.get("date_from"),
                date_to=params.get("date_to"),
                branch=branch,
                kind=params.get("kind"),
                warehouse=warehouse,
                location=location,
            )
        )


def _invoice_snapshot(invoice):
    """لقطة فاتورة قبل التعديل — لمقارنة قديم ← جديد في سجل التدقيق."""
    return {
        "customer": invoice.customer_id,
        "payment_method": invoice.payment_method,
        "treasury_account": invoice.treasury_account_id,
        "invoice_date": str(invoice.invoice_date),
        "notes": invoice.notes or "",
        "discount_total": str(invoice.discount_total),
        "lines": [
            {
                "product": line.product_id,
                "product_name": line.product.name if line.product_id else "",
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "tax_rate": str(line.tax_rate),
                "discount_amount": str(line.discount_amount),
            }
            for line in invoice.lines.all()
        ],
    }


_HEADER_LABELS = {
    "customer": "العميل",
    "payment_method": "طريقة الدفع",
    "treasury_account": "حساب الخزينة",
    "invoice_date": "التاريخ",
    "notes": "الملاحظات",
    "discount_total": "خصم الفاتورة",
}


def _invoice_diff(old, new):
    """قائمة تغييرات قديم ← جديد بين لقطتين (رأس + بنود)."""
    changes = []
    for field, label in _HEADER_LABELS.items():
        if str(old.get(field)) != str(new.get(field)):
            changes.append(
                {
                    "field": label,
                    # مفتاح الحقل في الموديل: يترجمه سجل المستند إلى اسم
                    # العميل/حساب الخزينة بدل معرّفه الرقمي.
                    "key": field,
                    "old": "" if old.get(field) is None else str(old.get(field)),
                    "new": "" if new.get(field) is None else str(new.get(field)),
                }
            )
    old_lines = {line["product"]: line for line in old["lines"]}
    new_lines = {line["product"]: line for line in new["lines"]}
    for product_id in sorted(set(old_lines) | set(new_lines)):
        before = old_lines.get(product_id)
        after = new_lines.get(product_id)
        name = (after or before or {}).get("product_name", "")
        if before is None:
            changes.append(
                {
                    "field": f"بند «{name}»",
                    "old": "",
                    "new": f"كمية {after['quantity']} × سعر {after['unit_price']}",
                }
            )
        elif after is None:
            changes.append(
                {
                    "field": f"بند «{name}»",
                    "old": f"كمية {before['quantity']} × سعر {before['unit_price']}",
                    "new": "",
                }
            )
        else:
            for attr, label in (
                ("quantity", "الكمية"),
                ("unit_price", "السعر"),
                ("tax_rate", "الضريبة %"),
                ("discount_amount", "الخصم"),
            ):
                if before[attr] != after[attr]:
                    changes.append(
                        {
                            "field": f"بند «{name}» — {label}",
                            "old": before[attr],
                            "new": after[attr],
                        }
                    )
    return changes


class SalesInvoiceAdjustmentItemViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SalesInvoiceAdjustmentItem.objects.select_related("customer", "account").all()
    serializer_class = SalesInvoiceAdjustmentItemSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        customer = self.request.query_params.get("customer")
        return qs.filter(customer_id=customer) if customer else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def perform_destroy(self, instance):
        if instance.applied_adjustments.exists():
            from rest_framework.exceptions import ValidationError

            raise ValidationError("البند مستخدم على فواتير — لا يُحذف، أوقفه بدلًا من حذفه.")
        instance.delete()


class SalesInvoiceAdjustmentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """بنود إضافة/خصم الفواتير: نطاق الفرع يُقرأ من فاتورة البند.

    البند مربوط بفاتورة فرع بعينه ولا حقل فرع له؛ بلا هذا النطاق
    كان مستخدم فرع يقرأ بند فرع آخر ويعدّل مبلغه (فيُعاد حساب
    إجمالي فاتورة الفرع الآخر) أو يحذفه وهو مسودة.
    """

    queryset = SalesInvoiceAdjustment.objects.select_related("invoice", "item", "account").all()
    serializer_class = SalesInvoiceAdjustmentSerializer
    company_field = "invoice__company"
    branch_field = "invoice__branch"
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        invoice = self.request.query_params.get("invoice")
        return qs.filter(invoice_id=invoice) if invoice else qs

    def _recompute(self, invoice):
        compute_invoice_totals(invoice)
        invoice.save(
            update_fields=[
                "subtotal",
                "discount_total",
                "tax_total",
                "total",
                "subtotal_fc",
                "discount_total_fc",
                "tax_total_fc",
                "total_fc",
                "wht_amount",
                "wht_amount_fc",
            ]
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        self._recompute(instance.invoice)

    def perform_destroy(self, instance):
        if instance.invoice.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن حذف بند فاتورة غير مسودة.")
        invoice = instance.invoice
        instance.delete()
        self._recompute(invoice)


class SalesInvoiceViewSet(DocumentHistoryMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "sales_invoice"
    queryset = (
        SalesInvoice.objects.select_related(
            "customer",
            "branch",
            "journal_entry",
            "einvoice_record",
            "company",
            "approved_by",
            "created_by",
            "price_list",
        )
        .prefetch_related("lines__product", "lines__serials__serial", "payments", "adjustments")
        .all()
    )
    serializer_class = SalesInvoiceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name", "notes"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "copy": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "reverse": ("retail", "reverse"),
        "reverse_with_returns": ("retail", "reverse"),
        "submit": ("retail", "edit"),
        "approve": ("retail", "approve"),
        "reject": ("retail", "approve"),
        "return_to_draft": ("retail", "approve"),
        "cancel": ("retail", "approve"),
        "pending_approval": ("retail", "approve"),
        "history": RETAIL_READ,
        "receipt": RETAIL_READ,
        "salesmen": RETAIL_READ,
        "next_number": RETAIL_READ,
    }

    @action(detail=False, methods=["get"], url_path="salesmen")
    def salesmen(self, request):
        """بائعو الشركة لخانة «البائع» في الفاتورة — اسم ومعرّف فقط.

        قائمة المستخدمين الكاملة تحتاج core:view؛ كاشير المبيعات لا
        يملكها، فهذه القائمة الخفيفة بصلاحية عرض المبيعات وحدها.
        """
        from django.contrib.auth import get_user_model

        users = (
            get_user_model()
            .objects.filter(company=self.get_company(), is_active=True)
            .order_by("first_name", "last_name", "username")
        )
        return Response(
            [{"id": user.pk, "name": (user.get_full_name() or "").strip() or user.username} for user in users]
        )

    @action(detail=False, methods=["get"], url_path="next-number")
    def next_number(self, request):
        """الرقم التالي المتوقع لفاتورة البيع — للعرض في الترويسة فقط.

        لا يُحجز ولا يُستهلك: الرقم الفعلي يُمنح عند الترحيل (قرار
        المالك: المسودة بلا رقم)، ففاتورة أخرى تُرحَّل قبل هذه تأخذ
        الرقم نفسه. يُحسب من العدّاد وأعلى رقم موجود (يدوي عالٍ).
        """
        import re

        from core.models import Sequence

        company = self.get_company()
        counter = (
            Sequence.objects.filter(company=company, doc_type="invoice_counter").values_list("value", flat=True).first()
            or 0
        )
        highest = counter
        pattern = re.compile(r"^INV-(\d+)$")
        for value in SalesInvoice.objects.filter(company=company).exclude(number="").values_list("number", flat=True):
            match = pattern.match((value or "").strip())
            if match:
                highest = max(highest, int(match.group(1)))
        return Response({"next_number": f"INV-{highest + 1:05d}"})

    def get_object(self):
        """تفاصيل فاتورة خارج الفرع النشط: 404 برسالة تقول السبب.

        DRF يرمي `No SalesInvoice matches the given query.` وهي رسالة لا
        تفهم شيئًا: تبدو عطلًا لا عزلاً بفرع. الفاتورة قد تكون في فرع آخر
        (أو الفلتر تغيّر بعد فتح القائمة) — نقول أي فرع تخص.
        """
        from django.http import Http404
        from rest_framework.exceptions import NotFound

        try:
            return super().get_object()
        except Http404:
            other = SalesInvoice.objects.filter(pk=self.kwargs.get("pk"), company=self.get_company()).first()
            if other is None:
                raise
            branch_name = other.branch.name if other.branch_id else "بلا فرع"
            raise NotFound(
                f"الفاتورة {other.display_number} تخص فرع «{branch_name}» — اختر فرعها من فلتر الفرع لعرضها."
            ) from None

    def get_serializer_class(self):
        # صفحة التفاصيل وحدها تحتاج «بماذا سُدِّدت» — القائمة تبقى خفيفة.
        if self.action == "retrieve":
            from .serializers import SalesInvoiceDetailSerializer

            return SalesInvoiceDetailSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        # مرجع مستند العكس: قيد واحد عكسي (reversal_of) لكل فاتورة معكوسة.
        # Subquery واحد للصفحة كلها — لا استعلام لكل صف — فيظهر رقم مستند
        # العكس في صف القائمة بلا فتح الفاتورة.
        from accounting.models import JournalEntry

        reversal = JournalEntry.objects.filter(reversal_of=OuterRef("journal_entry")).order_by("-id")
        qs = qs.annotate(
            reversal_entry_number=Subquery(reversal.values("number")[:1]),
            reversal_entry_date=Subquery(reversal.values("entry_date")[:1]),
        )
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "invoice_date")
        customer = self.request.query_params.get("customer")
        if customer:
            qs = qs.filter(customer_id=customer)
        # ?for_allocation=1: فواتير قابلة للتحصيل فقط — غير المسددة والمسددة
        # جزئيًا (المتبقي > ٠)، بالفلتر في الخادم لا في الواجهة.
        if self.request.query_params.get("for_allocation") in ("1", "true"):
            from .services import sales_invoice_payment_map

            # المرحّلة فقط: خريطة السداد تُرجع للمسودة متبقيًا وحالة «غير
            # مسدد»، فبلا هذا الشرط تعبر المسودة إلى قائمة التحصيل.
            qs = qs.filter(status="POSTED")
            invoices = list(qs)
            payments = sales_invoice_payment_map(self.get_company(), invoices)
            qs = qs.filter(
                pk__in=[
                    invoice.pk for invoice in invoices if payments.get(invoice.pk, {}).get("remaining_amount", 0) > 0
                ]
            )
        qs = filter_overdue_unpaid(
            qs,
            self.request,
            allocation_related="receipt_allocations",
            allocation_scope=Q(receipt_allocations__receipt__status="POSTED"),
        )
        return qs

    def list(self, request, *args, **kwargs):
        # تصدير القائمة بفلاترها (?export=xlsx|csv) قبل أي ترقيم صفحات.
        exported = invoice_export_response(
            request,
            self.filter_queryset(self.get_queryset()),
            "sales",
            company=self.get_company(),
            branch=branch_read_scope(request),
        )
        if exported is not None:
            return exported
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        company = self.get_company()
        invoice = serializer.save(company=company, created_by=self.request.user)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="sales_invoice",
            object_id=invoice.pk,
            branch=getattr(invoice, "branch", None),
            label=display_number(invoice),
            details={
                "total": str(invoice.total),
                # فرق السعر اليدوي عن قائمة الأسعار وسببه: كان يمرّ بلا أثر.
                **(
                    {
                        "manual_price_discount": str(invoice.manual_price_discount),
                        "manual_price_discount_reason": getattr(serializer, "_manual_price_reason", ""),
                    }
                    if (invoice.manual_price_discount or 0) > 0
                    else {}
                ),
            },
        )

    def destroy(self, request, *args, **kwargs):
        """حذف المسودة: يرجع تحذيرًا إن بقي حجز أمر بيع لم يُحرَّر."""
        instance = self.get_object()
        self.perform_destroy(instance)
        warning = getattr(instance, "order_reservation_warning", None)
        if warning:
            return Response({"order_reservation_warning": warning})
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _invoice_action_response(self, invoice):
        """رد إجراء على الفاتورة، مع تحذير الحجز إن لم يُحرَّر."""
        data = self.get_serializer(invoice).data
        warning = getattr(invoice, "order_reservation_warning", None)
        if warning:
            data["order_reservation_warning"] = warning
        return Response(data)

    def perform_destroy(self, instance):
        # حذف المسودة يحرّر حجز كميات أمر البيع؛ غير المسودة تُرفض.
        assert_not_treasury_linked(instance, label="فاتورة البيع")
        try:
            delete_sales_invoice_draft(instance, created_by=self.request.user)
        except ValueError as exc:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"detail": str(exc)})

    def perform_update(self, serializer):
        old = _invoice_snapshot(self.get_object())
        invoice = serializer.save()
        fresh = SalesInvoice.objects.prefetch_related("lines__product").get(pk=invoice.pk)
        changes = _invoice_diff(old, _invoice_snapshot(fresh))
        if changes:
            log_action(
                user=self.request.user,
                company=invoice.company,
                action="update",
                resource_type="sales_invoice",
                object_id=invoice.pk,
                branch=getattr(invoice, "branch", None),
                label=display_number(invoice),
                details={"changes": changes},
            )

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
            clone = copy_sales_invoice(self.get_object(), user=request.user, invoice_date=invoice_date)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(clone).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        invoice = self.get_object()
        try:
            submit_sales_invoice(invoice, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        invoice = self.get_object()
        try:
            approve_sales_invoice(invoice, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء فاتورة معتمدة لم تُرحَّل (سبب إلزامي) — تخرج من موانع الإقفال."""
        invoice = self.get_object()
        try:
            cancel_approved_sales_invoice(
                invoice,
                user=request.user,
                reason=_validated(SalesInvoiceReasonSerializer, request).get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return self._invoice_action_response(invoice)

    @action(detail=True, methods=["post"], url_path="return-to-draft")
    def return_to_draft(self, request, pk=None):
        """إرجاع فاتورة معتمدة لم تُرحَّل إلى مسودة (سبب إلزامي)."""
        invoice = self.get_object()
        try:
            return_sales_invoice_to_draft(
                invoice,
                user=request.user,
                reason=_validated(SalesInvoiceReasonSerializer, request).get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        invoice = self.get_object()
        try:
            reject_sales_invoice(
                invoice,
                user=request.user,
                reason=_validated(SalesInvoiceReasonSerializer, request).get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=False, methods=["get"], url_path="pending-approval")
    def pending_approval(self, request):
        """قائمة انتظار الاعتماد: فواتير بانتظار مدير يعتمدها."""
        invoices = (
            self.get_queryset()
            .filter(
                status=SalesInvoice.Status.PENDING_APPROVAL,
            )
            .order_by("invoice_date", "pk")
        )
        return Response(self.get_serializer(invoices, many=True).data)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        invoice = self.get_object()
        # التجاوز الصريح لحد الائتمان: يحتاج إذن اعتماد المبيعات
        # (retail:approve) + إقرار واضح من المستخدم.
        payload = _validated(SalesInvoicePostSerializer, request)
        allow_over_limit = payload.get("allow_over_limit", False)
        if allow_over_limit and not user_has_permission(request.user, invoice.company, "retail", "approve"):
            return Response(
                {"detail": "تجاوز حد الائتمان يحتاج صلاحية اعتماد المبيعات."}, status=status.HTTP_403_FORBIDDEN
            )
        try:
            warehouse, location = _posting_warehouse_and_location(invoice, payload)
            post_sales_invoice(
                invoice,
                created_by=request.user,
                allow_over_limit=allow_over_limit,
                warehouse=warehouse,
                location=location,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        # العكس قرار خطير: سبب مكتوب مطلوب ويُسجَّل في التدقيق (الترحيل
        # نفسه يطلب تأكيدًا؛ العكس كان يمرّ بلا سبب ولا أثر في السجل).
        payload = _validated(SalesInvoiceReverseSerializer, request)
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            return Response(
                {"detail": "عكس الفاتورة يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        invoice = self.get_object()
        try:
            reverse_sales_invoice(
                invoice,
                created_by=request.user,
                reason=reason,
                unit_cost_override=payload.get("unit_cost"),
                entry_date=payload.get("entry_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return self._invoice_action_response(invoice)

    @action(detail=True, methods=["post"], url_path="reverse-with-returns")
    def reverse_with_returns(self, request, pk=None):
        """عكس فاتورة مع مرتجعاتها المرحّلة في مسار واحد."""
        from .services import reverse_sales_invoice_and_returns

        # L-020: نفس شرط العكس المفرد — هذا المسار يعكس المرتجعات أيضًا.
        reason = str(_validated(SalesInvoiceReasonSerializer, request).get("reason") or "").strip()
        if not reason:
            return Response(
                {"detail": "عكس الفاتورة مع مرتجعاتها يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        invoice = self.get_object()
        payload = _validated(SalesInvoiceReasonSerializer, request)
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            return Response(
                {"detail": "عكس الفاتورة مع مرتجعاتها يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            reverse_sales_invoice_and_returns(
                invoice,
                created_by=request.user,
                reason=reason,
                unit_cost_override=payload.get("unit_cost"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return self._invoice_action_response(invoice)

    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        """بيانات إيصال الطباعة: الفاتورة + البنود + الدفعات + الشركة."""

        invoice = self.get_object()
        company = invoice.company
        data = self.get_serializer(invoice).data
        data["company_name"] = company.name
        data["company_tax_number"] = company.tax_number
        data["company_phone"] = company.phone
        data["company_address"] = company.address
        return Response(data)


class PosSaleView(APIView):
    """بيع سريع: {company, branch, payment_method, treasury_account,
    items:[{product, quantity, discount_amount?}], payments?:[{method, treasury_account, amount}],
    invoice_discount?}."""

    required_permission = ("retail", "post")

    def post(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        payload = _validated(PosSaleSerializer, request, context={"request": request})
        branch = payload["branch"]
        if not can_view_all_branches(request.user, company) and branch.pk != request.user.branch_id:
            return Response({"detail": "ليس لديك صلاحية البيع في هذا الفرع."}, status=status.HTTP_403_FORBIDDEN)
        try:
            warehouse, location = _resolve_posting_warehouse(
                company, branch, payload.get("warehouse"), payload.get("location")
            )
            invoice = pos_sale(
                company=company,
                branch=branch,
                payment_method=payload["payment_method"],
                treasury_account=payload.get("treasury_account"),
                items=payload["items"],
                payments=payload.get("payments"),
                customer=payload.get("customer"),
                invoice_discount=payload.get("invoice_discount") or "0",
                created_by=request.user,
                warehouse=warehouse,
                location=location,
                can_override_price=user_has_permission(request.user, company, "retail", "approve"),
                price_overrides=payload.get("price_overrides"),
                override_reason=payload.get("override_reason"),
            )
        except PaymentLineError as exc:
            # رفض يخص سطر دفع (طريقة لا تطابق نوع الحساب، أو نقد على غير درج
            # الجلسة): يُعرض تحت مفتاح payments مثل حارس المسلسل، فتقرأه
            # الشاشة في مكانه بدل رسالة عامة.
            return Response({"payments": [str(exc)]}, status=status.HTTP_400_BAD_REQUEST)
        except (ValueError, Product.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


class PosPreviewView(APIView):
    """إجماليات سلة نقطة البيع قبل البيع: {branch?, items, invoice_discount?, customer?,
    price_overrides?}.

    الشاشة تعرض ما سيُسجَّل في الدفتر لا نسخة محلية من المعادلة (FE-04):
    التحليل هنا هو نفسه الذي يجريه الترحيل، والسعر والنسبة من الكتالوج.
    لا يكتب شيئًا ولا يفتح جلسة.
    """

    required_permission = ("retail", "post")

    def post(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        payload = _validated(PosPreviewSerializer, request, context={"request": request})
        try:
            totals = preview_pos_sale(
                company=company,
                items=payload["items"],
                customer=payload.get("customer"),
                invoice_discount=payload.get("invoice_discount") or "0",
                price_overrides=payload.get("price_overrides"),
                can_override_price=user_has_permission(request.user, company, "retail", "approve"),
            )
        except (ValueError, Product.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(totals)


# ---------------------------------------------------------------------------
# سجل التدقيق لمستندات سلسلة البيع (عرض سعر، أمر بيع، مرتجع)
# ---------------------------------------------------------------------------


class AuditedDocumentMixin:
    """إنشاء/تعديل/حذف مستند ببنود يمر عبر الهوك الموحد log_model_change.

    القيم القديمة والجديدة تشمل رأس المستند وبنوده (سطر نصي لكل بند).
    تسجيل التدقيق لا يغيّر سلوك الحفظ أو الحذف؛ فشله يُرجع الطلب كله.
    """

    audit_resource = None
    audit_fields = ()
    audit_line_fields = ("quantity", "unit_price", "tax_rate", "discount_amount", "line_total")

    def _audit_fields(self):
        return tuple(self.audit_fields) + ("audit_lines",)

    def _audit_prepare(self, obj):
        """أرفق ببنود المستند قواميس منظمة بترتيب الإدخال قبل أخذ اللقطة."""
        rows = []
        for line in obj.lines.select_related("product").order_by("pk"):
            row = {"product": line.product_id, "product_name": line.product.name if line.product_id else ""}
            for name in self.audit_line_fields:
                row[name] = getattr(line, name)
            rows.append(row)
        obj.audit_lines = rows
        return obj

    def audit_document_log(
        self, obj, action, *, user=None, before=None, details=None, object_id=None, label=None, resource_type=None
    ):
        self._audit_prepare(obj)
        return log_model_change(
            instance=obj,
            fields=self._audit_fields(),
            action=action,
            resource_type=resource_type or self.audit_resource,
            user=user or self.request.user,
            company=obj.company,
            object_id=object_id,
            label=label if label is not None else display_number(obj),
            before=before,
            details=details,
        )

    def perform_create(self, serializer):
        super().perform_create(serializer)
        obj = type(serializer.instance).objects.get(pk=serializer.instance.pk)
        self.audit_document_log(obj, "create")

    def perform_update(self, serializer):
        current = type(serializer.instance).objects.get(pk=serializer.instance.pk)
        before = audit_values(self._audit_prepare(current), self._audit_fields())
        super().perform_update(serializer)
        obj = type(serializer.instance).objects.get(pk=serializer.instance.pk)
        self.audit_document_log(obj, "update", before=before)

    def perform_destroy(self, instance):
        # بعد الترحيل لا حذف: التصحيح بالعكس أو الإلغاء (قرار المالك ١٢/٢٠٢٦).
        # المستند اللي لم يُرقَّم بعد (مسودة أو مرفوض قبل الإرسال) يُحذف بحرية.
        if (getattr(instance, "number", "") or "").strip():
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن حذف مستند بعد ترحيله — اعكسه أو ألغِه بدل الحذف.")
        self.audit_document_log(instance, "delete")
        super().perform_destroy(instance)

    def audit_status_change(self, obj, action, from_status, **extra):
        """حدث انتقال حالة (إرسال/قبول/رفض/تأكيد/إلغاء) بعد نجاحه."""
        details = {"from_status": from_status, "to_status": obj.status}
        details.update(extra)
        return self.audit_document_log(obj, action, details=details)


class SalesQuotationViewSet(AuditedDocumentMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource = "sales_quotation"

    def perform_destroy(self, instance):
        """عرض السعر: المسودة فقط تُحذف (كان الـViewSet بلا حماية حالة)."""
        from rest_framework.exceptions import ValidationError as DRFValidationError

        if instance.status != SalesQuotation.Status.DRAFT:
            raise DRFValidationError({"detail": "لا يمكن حذف عرض سعر غير مسودة — ارفضه أو ألغِه بدل الحذف."})
        return super().perform_destroy(instance)

    audit_fields = (
        "customer",
        "branch",
        "quotation_date",
        "valid_until",
        "price_list",
        "status",
        "subtotal",
        "discount_total",
        "tax_total",
        "total",
        "notes",
    )
    queryset = SalesQuotation.objects.select_related("customer", "branch").prefetch_related("lines__product").all()
    serializer_class = SalesQuotationSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "send": ("retail", "edit"),
        "accept": ("retail", "approve"),
        "reject": ("retail", "edit"),
        "convert_to_order": ("retail", "create"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        quotation = self.get_object()
        if quotation.status != SalesQuotation.Status.DRAFT:
            return Response(
                {"detail": "لا يمكن إرسال عرض بهذه الحالة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        previous = quotation.status
        # رقم العرض يُمنح عند الإرسال (أول خروج من المسودة).
        assign_number(quotation, "quotation_counter", "QUOT")
        quotation.status = SalesQuotation.Status.SENT
        quotation.save(update_fields=["number", "status"])
        self.audit_status_change(quotation, "send", previous)
        return Response(self.get_serializer(quotation).data)

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        quotation = self.get_object()
        previous = quotation.status
        try:
            accept_quotation(quotation, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        self.audit_status_change(quotation, "accept", previous)
        return Response(self.get_serializer(quotation).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        quotation = self.get_object()
        if quotation.status not in (
            SalesQuotation.Status.DRAFT,
            SalesQuotation.Status.SENT,
        ):
            return Response(
                {"detail": "لا يمكن رفض عرض بهذه الحالة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        previous = quotation.status
        quotation.status = SalesQuotation.Status.REJECTED
        quotation.save(update_fields=["status"])
        self.audit_status_change(quotation, "reject", previous)
        return Response(self.get_serializer(quotation).data)

    @action(detail=True, methods=["post"])
    def convert_to_order(self, request, pk=None):
        from .serializers import SalesOrderSerializer

        quotation = self.get_object()
        previous = quotation.status
        try:
            order = convert_quotation_to_order(quotation, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        self.audit_status_change(
            quotation,
            "convert",
            previous,
            target={"resource_type": "sales_order", "object_id": order.pk, "number": order.number},
        )
        # الأمر المُنشأ يُسجَّل إنشاؤه بمصدره (العرض) كأي مستند جديد.
        self.audit_document_log(
            order,
            "create",
            resource_type="sales_order",
            details={"source": "sales_quotation", "quotation": quotation.number},
        )
        return Response(SalesOrderSerializer(order).data, status=status.HTTP_201_CREATED)


class SalesOrderViewSet(
    DocumentHistoryMixin, AuditedDocumentMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    audit_resource = "sales_order"
    history_resource_type = "sales_order"

    def perform_destroy(self, instance):
        """أمر البيع: المسودة فقط تُحذف — المؤكد/المفوتر/الملغي يُلغى أو يُعكس.

        الأمر المؤكد يحجز كميات على المخزون ويربطه بأوامر بيع؛ حذفه يترك
        الحجز معلّقًا بلا مستند.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError

        if instance.status != SalesOrder.Status.DRAFT:
            raise DRFValidationError({"detail": "لا يمكن حذف أمر بيع غير مسودة — ألغِه أو اعكسه بدل الحذف."})
        assert_not_treasury_linked(instance, label="أمر البيع")
        return super().perform_destroy(instance)

    audit_fields = (
        "customer",
        "branch",
        "quotation",
        "order_date",
        "price_list",
        "status",
        "subtotal",
        "discount_total",
        "tax_total",
        "total",
        "notes",
    )
    queryset = (
        SalesOrder.objects.select_related("customer", "branch", "quotation").prefetch_related("lines__product").all()
    )
    serializer_class = SalesOrderSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "confirm": ("retail", "edit"),
        "cancel": ("retail", "edit"),
        "convert_to_invoice": ("retail", "create"),
        "history": RETAIL_READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "order_date")
        return self.apply_branch_filter(qs)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        order = self.get_object()
        if order.status != SalesOrder.Status.DRAFT:
            return Response(
                {"detail": "لا يمكن تأكيد أمر بهذه الحالة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        previous = order.status
        # رقم الأمر يُمنح عند التأكيد (أول خروج من المسودة).
        assign_number(order, "sales_order_counter", "SO")
        order.status = SalesOrder.Status.CONFIRMED
        order.save(update_fields=["number", "status"])
        # حجز كميات الأمر: أمر مؤكد يحمي كميته من بيعها لعميل آخر.
        reserve_sales_order(order, actor=request.user)
        self.audit_status_change(order, "confirm", previous)
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        order = self.get_object()
        # إلغاء أمر فُوتر أو سُلّم منه جزء يترك فواتير/مخزونًا على أمر ملغي.
        if (
            order.status == SalesOrder.Status.INVOICED
            or order.lines.filter(Q(invoiced_quantity__gt=0) | Q(delivered_quantity__gt=0)).exists()
        ):
            return Response(
                {"detail": "لا يمكن إلغاء أمر تم فوترته أو تسليم جزء منه."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        previous = order.status
        order.status = SalesOrder.Status.CANCELLED
        order.save(update_fields=["status"])
        release_sales_order_reservations(order, actor=request.user)
        self.audit_status_change(order, "cancel", previous)
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"])
    def convert_to_invoice(self, request, pk=None):
        order = self.get_object()
        previous = order.status
        payload = _validated(SalesOrderConvertSerializer, request)
        # تحويل جزئي: {lines: [{line, quantity}]} — الغائب وحده يعني كل
        # المتبقي. [] طلب صريح بلا سطور ويرفضه المدقق (400)، فلا يسقط هنا
        # إلى «فوترة الأمر كله».
        lines_payload = payload.get("lines")
        line_quantities = {row["line"]: row["quantity"] for row in lines_payload} if lines_payload else None
        try:
            invoice = convert_order_to_invoice(
                order,
                created_by=request.user,
                invoice_date=payload.get("invoice_date") or None,
                branch=self.get_active_branch(),
                line_quantities=line_quantities,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        self.audit_status_change(
            order,
            "convert",
            previous,
            target={"resource_type": "sales_invoice", "object_id": invoice.pk, "number": invoice.number},
        )
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


class SalesReturnViewSet(
    DocumentHistoryMixin, AuditedDocumentMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "sales_return"
    audit_resource = "sales_return"
    audit_fields = (
        "customer",
        "branch",
        "sales_invoice",
        "treasury_account",
        "return_date",
        "status",
        "subtotal",
        "discount_total",
        "tax_total",
        "total",
        "notes",
    )
    queryset = (
        SalesReturn.objects.select_related("customer", "branch", "journal_entry")
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = SalesReturnSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name", "sales_invoice__number"]

    def perform_destroy(self, instance):
        """مرتجع البيع: المسودة فقط تُحذف — والمرحّل لا يُحذف أبدًا.

        كان الـViewSet بلا أي حماية: حذف مرتجع **مرحّل** يمرّ، و
        `SalesReturn.journal_entry` بـ`SET_NULL` (retail/models.py:1535)
        فيبقى القيد بلا مستند وتُحذف بنود المرتجع وحركات المخزون — والمرتجع
        نفسه قد يكون ردّ نقدية فعلية من الخزينة (فيه `treasury_account`).
        التصحيح: عكس المرتجع، لا محوه.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError

        if instance.status != SalesReturn.Status.DRAFT:
            raise DRFValidationError({"detail": "لا يمكن حذف مرتجع بيع غير مسودة — اعكسه بقيد عكسي بدل الحذف."})
        assert_not_treasury_linked(instance, label="مرتجع البيع")
        return super().perform_destroy(instance)

    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "history": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "reverse": ("retail", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "return_date")
        return self.apply_branch_filter(qs)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        """ترحيل المرتجع — وخيار معالجة الزائد عن رصيد العميل.

        الشاشة ترسل excess_to_customer_advance=True فيُقيَّد الزائد التزام
        مقدمة (2140) بمستنده بدل رصيد دائن على 1100. طلب بلا الحقل يبقى
        على السلوك القائم (False)، فلا يتغير أي عميل API لا يرسله.
        """
        sales_return = self.get_object()
        options = SalesReturnPostSerializer(data=request.data)
        options.is_valid(raise_exception=True)
        try:
            post_sales_return(
                sales_return,
                created_by=request.user,
                branch=self.get_active_branch(),
                excess_to_customer_advance=options.validated_data["excess_to_customer_advance"],
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(sales_return).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        sales_return = self.get_object()
        try:
            reverse_sales_return(
                sales_return,
                created_by=request.user,
                branch=self.get_active_branch(),
                entry_date=request.data.get("entry_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(sales_return).data)


class ProductExchangeViewSet(
    DocumentHistoryMixin, AuditedDocumentMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """استبدال منتج: مرتجع + بديل، والفرق وحده يُحصَّل أو يُرد (بند هـ٣)."""

    history_resource_type = "product_exchange"
    audit_resource = "product_exchange"
    # بند الاستبدال بلا خصم سطري: الحقول تُسمّى صراحةً بدل قائمة المستندات
    # الأخرى، وإلا قرأ المدقق حقلًا غير موجود على البند.
    audit_line_fields = ("side", "quantity", "unit_price", "tax_rate", "line_total")
    audit_fields = (
        "customer",
        "branch",
        "sales_invoice",
        "treasury_account",
        "exchange_date",
        "status",
        "difference",
        "notes",
    )
    queryset = (
        ProductExchange.objects.select_related(
            "customer",
            "branch",
            "sales_invoice",
            "sales_return",
            "replacement_invoice",
            "receipt",
        )
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = ProductExchangeSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name", "sales_invoice__number"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "history": RETAIL_READ,
        "report": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "reverse": ("retail", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "exchange_date")
        return self.apply_branch_filter(qs)

    def perform_destroy(self, instance):
        """المسودة وحدها تُحذف: المرحّل أثر في الدفاتر، تصحيحه بالعكس."""
        if instance.status != ProductExchange.Status.DRAFT:
            raise DRFValidationError({"detail": "لا يمكن حذف استبدال مرحّل — اعكسه بدلًا من حذفه."})
        super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        exchange = self.get_object()
        try:
            post_product_exchange(exchange, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(exchange).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        exchange = self.get_object()
        try:
            reverse_product_exchange(
                exchange,
                created_by=request.user,
                branch=self.get_active_branch(),
                reason=request.data.get("reason") or "",
                entry_date=request.data.get("entry_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(exchange).data)

    @action(detail=False, methods=["get"])
    def report(self, request):
        """تقرير الاستبدالات: تاريخ · عميل · الصنفان · الفرق.

        صف لكل استبدال مع نصّي الطرفين وقيمتيهما والفرق، فيُقرأ التقرير
        من نداء واحد بلا فتح كل مستند.
        """
        rows = []
        for exchange in self.get_queryset().prefetch_related("lines__product"):
            returned = [line for line in exchange.lines.all() if line.side == ProductExchangeLine.Side.RETURNED]
            replacement = [line for line in exchange.lines.all() if line.side == ProductExchangeLine.Side.REPLACEMENT]

            def _items(lines):
                return "، ".join(f"{line.product.name} × {line.quantity}" for line in lines)

            rows.append(
                {
                    "id": exchange.pk,
                    "number": display_number(exchange),
                    "exchange_date": exchange.exchange_date,
                    "customer": exchange.customer_id,
                    "customer_name": exchange.customer.name if exchange.customer_id else "",
                    "status": exchange.status,
                    "returned_items": _items(returned),
                    "replacement_items": _items(replacement),
                    "returned_total": exchange.returned_total,
                    "replacement_total": exchange.replacement_total,
                    "difference": exchange.difference,
                    "sales_invoice_number": exchange.sales_invoice.number if exchange.sales_invoice_id else "",
                }
            )
        return Response(rows)


class CustomerReceiptViewSet(DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    def _with_invoice_status(self, data):
        """حالة سداد كل فاتورة مخصَّصة على السند — نداء واحد للصفحة."""
        from core.settlement_status import attach_status, invoice_payment_statuses

        items = data.get("results") if isinstance(data, dict) and "results" in data else data
        if not isinstance(items, list):
            items = [data]
        ids = {row.get("invoice") for item in items for row in item.get("allocations") or []}
        if not ids:
            return data
        statuses = invoice_payment_statuses(self.get_company(), "sales", ids)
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

    history_resource_type = "customer_receipt"
    queryset = CustomerReceipt.objects.select_related(
        "customer", "branch", "treasury_account", "treasury_transaction__journal_entry"
    ).all()
    serializer_class = CustomerReceiptSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": either(RETAIL_READ, ("partners", "view")),
        "retrieve": either(RETAIL_READ, ("partners", "view")),
        "history": either(RETAIL_READ, ("partners", "view")),
        "create": either(("retail", "create"), ("partners", "create")),
        "reverse": either(("retail", "reverse"), ("partners", "reverse")),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_date_range(qs, self.request, "receipt_date")
        return self.apply_branch_filter(qs)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fill_branch(serializer, self)
        company = self.get_company()
        self._idempotent_replay = False
        data = serializer.validated_data
        key = (data.get("idempotency_key") or "").strip()

        def replay_response(existing):
            expected_hash = customer_receipt_idempotency_payload_hash(
                branch=data.get("branch"),
                customer=data["customer"],
                treasury_account=data["treasury_account"],
                amount=data.get("amount"),
                receipt_date=data.get("receipt_date"),
                notes=data.get("notes", ""),
                allocations=data.get("allocations_input"),
                manual_allocations=data.get("manual_allocations", False),
                currency=data.get("currency"),
                amount_fc=data.get("amount_fc"),
            )
            if existing.idempotency_payload_hash != expected_hash:
                return Response(
                    {"detail": "مفتاح عدم التكرار مستخدم لإيصال ببيانات مختلفة."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)

        if key:
            existing = CustomerReceipt.objects.filter(company=company, idempotency_key=key).first()
            if existing is not None:
                return replay_response(existing)
        try:
            self.perform_create(serializer)
        except IntegrityError:
            # طلبان متزامنان بالمفتاح نفسه: قيد الشركة/المفتاح هو الحارس.
            existing = CustomerReceipt.objects.filter(company=company, idempotency_key=key).first() if key else None
            if existing is None:
                raise
            return replay_response(existing)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if self._idempotent_replay:
            return Response(serializer.data, status=status.HTTP_200_OK)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        receipt = serializer.save(company=company)
        if getattr(receipt, "_idempotent_replay", False):
            self._idempotent_replay = True
            return
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="customer_receipt",
            object_id=receipt.pk,
            branch=getattr(receipt, "branch", None),
            label=display_number(receipt),
            details={"amount": str(receipt.amount), "customer": receipt.customer.name if receipt.customer_id else ""},
        )

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس إيصال تحصيل: القيد والخزينة والمستند في معاملة واحدة."""
        from .services import reverse_customer_receipt

        try:
            receipt = reverse_customer_receipt(self.get_object(), created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(receipt).data)


# ---------------------------------------------------------------------------
# لقطات سجل التدقيق لمستندات المخزون: مسودة التحويل، والتسوية، وجلسة الجرد
# — قديم ← جديد على مستوى الرأس والبنود معًا (تعديل البنود وحده حدث).
# ---------------------------------------------------------------------------
_TRANSFER_AUDIT_FIELDS = (
    "from_branch",
    "to_branch",
    "from_warehouse",
    "to_warehouse",
    "transfer_date",
    "notes",
)
_TRANSFER_HEADER_LABELS = {
    "from_branch": "من فرع",
    "to_branch": "إلى فرع",
    "from_warehouse": "من مخزن",
    "to_warehouse": "إلى مخزن",
    "transfer_date": "التاريخ",
    "notes": "الملاحظات",
}
_TRANSFER_LINE_LABELS = (
    ("quantity", "الكمية"),
    ("batch", "التشغيلة"),
    ("serial_numbers", "السيريالات"),
)

_ADJUSTMENT_AUDIT_FIELDS = ("branch", "kind", "adjustment_date", "notes")
_ADJUSTMENT_HEADER_LABELS = {
    "branch": "الفرع",
    "kind": "النوع",
    "adjustment_date": "التاريخ",
    "notes": "الملاحظات",
}
_ADJUSTMENT_LINE_LABELS = (
    ("system_quantity", "الكمية الدفترية"),
    ("counted_quantity", "الكمية الفعلية"),
)

_COUNT_AUDIT_FIELDS = ("branch", "count_date", "notes")
_COUNT_HEADER_LABELS = {
    "branch": "الفرع",
    "count_date": "التاريخ",
    "notes": "الملاحظات",
}
_COUNT_LINE_LABELS = (("counted_quantity", "الكمية المعدودة"),)


def _line_text(line, line_labels):
    """نص بند واحد للعرض في قائمة التغييرات."""
    return "، ".join(f"{label} {line.get(attr) or '—'}" for attr, label in line_labels)


def _snapshot_changes(old, new, header_labels, line_labels, line_key=("product", "batch")):
    """قائمة تغييرات قديم ← جديد بين لقطتين (رأس + بنود) بأسماء عربية."""
    changes = []
    for field, label in header_labels.items():
        if str(old.get(field)) != str(new.get(field)):
            changes.append(
                {
                    "field": label,
                    "old": "" if old.get(field) is None else str(old.get(field)),
                    "new": "" if new.get(field) is None else str(new.get(field)),
                }
            )
    old_lines = {tuple(line.get(key) for key in line_key): line for line in old.get("lines", [])}
    new_lines = {tuple(line.get(key) for key in line_key): line for line in new.get("lines", [])}
    for key in sorted(set(old_lines) | set(new_lines), key=str):
        before = old_lines.get(key)
        after = new_lines.get(key)
        name = (after or before or {}).get("product_name", "")
        if before is None:
            changes.append({"field": f"بند «{name}»", "old": "", "new": _line_text(after, line_labels)})
        elif after is None:
            changes.append({"field": f"بند «{name}»", "old": _line_text(before, line_labels), "new": ""})
        else:
            for attr, label in line_labels:
                if str(before.get(attr)) != str(after.get(attr)):
                    changes.append(
                        {
                            "field": f"بند «{name}» — {label}",
                            "old": str(before.get(attr) or ""),
                            "new": str(after.get(attr) or ""),
                        }
                    )
    return changes


def _transfer_snapshot(transfer) -> dict:
    """لقطة تحويل مخزون (رأس + بنود) لمقارنة قديم ← جديد في سجل التدقيق."""
    return {
        "from_branch": transfer.from_branch_id,
        "to_branch": transfer.to_branch_id,
        "from_warehouse": transfer.from_warehouse_id,
        "to_warehouse": transfer.to_warehouse_id,
        "transfer_date": str(transfer.transfer_date),
        "notes": transfer.notes or "",
        "lines": [
            {
                "product": line.product_id,
                "product_name": line.product.name,
                "quantity": str(line.quantity),
                "batch": line.batch_id,
                "serial_numbers": sorted(str(serial) for serial in (line.serial_numbers or [])),
            }
            for line in transfer.lines.select_related("product").all()
        ],
    }


def _adjustment_snapshot(adjustment) -> dict:
    """لقطة تسوية مخزون (رأس + بنود بكمياتها الدفترية والفعلية)."""
    return {
        "branch": adjustment.branch_id,
        "kind": adjustment.kind,
        "adjustment_date": str(adjustment.adjustment_date),
        "notes": adjustment.notes or "",
        "lines": [
            {
                "product": line.product_id,
                "product_name": line.product.name,
                "batch": line.batch_id,
                "system_quantity": str(line.system_quantity),
                "counted_quantity": str(line.counted_quantity),
            }
            for line in adjustment.lines.select_related("product").all()
        ],
    }


def _count_session_snapshot(session) -> dict:
    """لقطة جلسة جرد (رأس + بنود بكمياتها الدفترية والمعدودة)."""
    return {
        "branch": session.branch_id,
        "count_date": str(session.count_date),
        "notes": session.notes or "",
        "lines": [
            {
                "product": line.product_id,
                "product_name": line.product.name,
                "batch": line.batch_id,
                "system_quantity": str(line.system_quantity),
                "counted_quantity": "" if line.counted_quantity is None else str(line.counted_quantity),
            }
            for line in session.lines.select_related("product").all()
        ],
    }


class StockTransferViewSet(DocumentHistoryMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "stock_transfer"
    queryset = (
        StockTransfer.objects.select_related(
            "from_branch", "to_branch", "from_warehouse", "to_warehouse", "transit_warehouse"
        )
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = StockTransferSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        # سجل التحويل يُقرأ بصلاحية قراءة المستند نفسه، لا بصلاحية تدقيق عامة.
        "history": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "ship": ("retail", "post"),
        "receive": ("retail", "post"),
        "reverse": ("retail", "reverse"),
        "receipts": RETAIL_READ,
    }

    def apply_branch_filter(self, qs):
        # التحويل يخص فرعين: يظهر لمستخدم الفرع المحدود إذا كان فرعه
        # هو المصدر أو الوجهة، ولا يظهر تحويل بين فرعين آخرين أصلًا
        # (فيكون فتحه بمعرّفه 404 عبر get_object أيضًا).
        branch = self.get_active_branch()
        if branch is None:
            if can_view_all_branches(self.request.user, company_from_request(self.request)):
                return qs
            return qs.none()
        return qs.filter(Q(from_branch=branch) | Q(to_branch=branch))

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        # مسودة تحويل: تُسجّل بمن أنشأها وبنودها — الترحيل والشحن
        # والاستلام لهم سجلاتهم المنفصلة كما هي.
        super().perform_create(serializer)
        transfer = serializer.instance
        log_model_change(
            instance=transfer,
            fields=_TRANSFER_AUDIT_FIELDS,
            action="create",
            resource_type="stock_transfer",
            user=self.request.user,
            label=display_number(transfer),
            details={"lines": _transfer_snapshot(transfer)["lines"]},
        )

    def perform_update(self, serializer):
        # تعديل المسودة (وغالبًا تعديل البنود وحدها) حدث مستقل: تُقارن
        # اللقطة قبل الحفظ بالحالة بعده، فالكميات القديمة والجديدة محفوظة.
        before = _transfer_snapshot(self.get_object())
        transfer = serializer.save()
        fresh = StockTransfer.objects.prefetch_related("lines__product").get(pk=transfer.pk)
        changes = _snapshot_changes(
            before,
            _transfer_snapshot(fresh),
            _TRANSFER_HEADER_LABELS,
            _TRANSFER_LINE_LABELS,
        )
        if changes:
            log_action(
                user=self.request.user,
                company=transfer.company,
                action="update",
                resource_type="stock_transfer",
                object_id=transfer.pk,
                branch=getattr(transfer, "branch", None),
                label=display_number(transfer),
                details={"changes": changes},
            )

    def perform_destroy(self, instance):
        if instance.status != StockTransfer.Status.DRAFT:
            raise ValueError("لا يمكن حذف تحويل بعد ترحيله أو شحنه.")
        # اللقطة قبل الحذف: البنود تُحذف معه، والحدث يبقى بعدها.
        snapshot = _transfer_snapshot(instance)
        transfer_id, company, label = instance.pk, instance.company, display_number(instance)
        result = super().perform_destroy(instance)
        log_action(
            user=self.request.user,
            company=company,
            action="delete",
            resource_type="stock_transfer",
            object_id=transfer_id,
            label=label,
            details={"snapshot": snapshot},
        )
        return result

    def _branch_guard(self, request, required_branch_id, message):
        if not can_view_all_branches(request.user, company_from_request(request)) and (
            request.user.branch_id != required_branch_id
        ):
            return Response({"detail": message}, status=status.HTTP_403_FORBIDDEN)
        return None

    @action(detail=True, methods=["post"])
    def ship(self, request, pk=None):
        """شحن التحويل (خطوة أولى): إلى المخزن العابر «في الطريق»."""
        transfer = self.get_object()
        denied = self._branch_guard(request, transfer.from_branch_id, "الشحن من فرع المصدر فقط.")
        if denied is not None:
            return denied
        try:
            ship_stock_transfer(
                transfer,
                created_by=request.user,
                shipped_date=_validated(StockTransferShipSerializer, request).get("shipped_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تحويل مرحّل/مستلم بمستند عكسي مرتبط (بند ٩)."""
        transfer = self.get_object()
        # العكس يعيد البضاعة من الوجهة إلى المصدر: من يملك الوجهة
        # (حائز البضاعة الآن) أو كل الفروع.
        denied = self._branch_guard(request, transfer.to_branch_id, "عكس التحويل من فرع الوجهة فقط.")
        if denied is not None:
            return denied
        body = _validated(StockTransferReverseSerializer, request)
        from .services import reverse_stock_transfer

        try:
            reversal = reverse_stock_transfer(transfer, created_by=request.user, reason=body.get("reason") or "")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(reversal).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        """استلام التحويل المشحون (خطوة ثانية): تأكيد كميات الوجهة.

        الجسم: {receipt_date?, received_by_name?, close_transfer?,
        notes?, lines: [{transfer_line, quantity_received,
        serial_numbers?}]}
        """
        transfer = self.get_object()
        denied = self._branch_guard(request, transfer.to_branch_id, "الاستلام في فرع الوجهة فقط.")
        if denied is not None:
            return denied
        try:
            payload = _validated(StockTransferReceiveSerializer, request)
            receipt = receive_stock_transfer(
                transfer,
                lines_data=payload["lines"],
                receipt_date=payload.get("receipt_date") or None,
                received_by=request.user,
                received_by_name=payload.get("received_by_name") or "",
                close_transfer=payload.get("close_transfer", False),
                notes=payload.get("notes") or "",
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        data = self.get_serializer(self.get_object()).data
        data["receipt"] = StockTransferReceiptSerializer(receipt).data
        return Response(data)

    @action(detail=True, methods=["get"])
    def receipts(self, request, pk=None):
        transfer = self.get_object()
        qs = (
            StockTransferReceipt.objects.filter(transfer=transfer)
            .prefetch_related("lines__transfer_line__product")
            .order_by("receipt_date", "id")
        )
        return Response(StockTransferReceiptSerializer(qs, many=True).data)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        transfer = self.get_object()
        denied = self._branch_guard(request, transfer.from_branch_id, "ترحيل التحويل من فرع المصدر فقط.")
        if denied is not None:
            return denied
        try:
            from warehouses.models import Warehouse

            company = self.get_company()

            payload = _validated(StockTransferPostSerializer, request)

            def explicit_warehouse(key, branch, label):
                # مخزن صريح غير صالح يُرفض — لا يتحول لافتراضي بصمت.
                warehouse_id = payload.get(key)
                if not warehouse_id:
                    return None
                warehouse = Warehouse.objects.filter(pk=warehouse_id, company=company).first()
                if warehouse is None:
                    raise ValueError(f"{label} غير موجود في هذه الشركة.")
                if warehouse.branch_id != branch.pk:
                    raise ValueError(f"{label} لا ينتمي إلى فرع التحويل.")
                return warehouse

            from_warehouse = explicit_warehouse("from_warehouse", transfer.from_branch, "مخزن المصدر")
            to_warehouse = explicit_warehouse("to_warehouse", transfer.to_branch, "مخزن الوجهة")
            post_stock_transfer(
                transfer, created_by=request.user, from_warehouse=from_warehouse, to_warehouse=to_warehouse
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(transfer).data)


class StockAdjustmentViewSet(DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "stock_adjustment"
    queryset = (
        StockAdjustment.objects.select_related("branch", "journal_entry").prefetch_related("lines__product").all()
    )
    serializer_class = StockAdjustmentSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "history": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "approve"),
        "reverse": ("retail", "approve"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def destroy(self, request, *args, **kwargs):
        # المرحّلة لا تُحذف: القيد وحركات المخزون تبقى معلّقة بلا مستند
        # يفسرها. التسوية الخاطئة تُعالج بتسوية معاكسة، لا بمحو المستند.
        instance = self.get_object()
        if instance.status == StockAdjustment.Status.POSTED:
            return Response(
                {"detail": "لا يمكن حذف تسوية مرحّلة — لها قيد وحركات مخزون. أنشئ تسوية معاكسة بدل الحذف."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        adjustment = serializer.save(company=self.get_company(), created_by=self.request.user)
        log_model_change(
            instance=adjustment,
            fields=_ADJUSTMENT_AUDIT_FIELDS,
            action="create",
            resource_type="stock_adjustment",
            user=self.request.user,
            label=display_number(adjustment),
            details={"lines": _adjustment_snapshot(adjustment)["lines"]},
        )

    def perform_update(self, serializer):
        before = _adjustment_snapshot(self.get_object())
        adjustment = serializer.save()
        fresh = StockAdjustment.objects.prefetch_related("lines__product").get(pk=adjustment.pk)
        changes = _snapshot_changes(
            before,
            _adjustment_snapshot(fresh),
            _ADJUSTMENT_HEADER_LABELS,
            _ADJUSTMENT_LINE_LABELS,
        )
        if changes:
            log_action(
                user=self.request.user,
                company=adjustment.company,
                action="update",
                resource_type="stock_adjustment",
                object_id=adjustment.pk,
                branch=getattr(adjustment, "branch", None),
                label=display_number(adjustment),
                details={"changes": changes},
            )

    def perform_destroy(self, instance):
        snapshot = _adjustment_snapshot(instance)
        adjustment_id, company, label = instance.pk, instance.company, display_number(instance)
        result = super().perform_destroy(instance)
        log_action(
            user=self.request.user,
            company=company,
            action="delete",
            resource_type="stock_adjustment",
            object_id=adjustment_id,
            label=label,
            details={"snapshot": snapshot},
        )
        return result

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        adjustment = self.get_object()
        from core.services import assert_not_self_approval

        try:
            assert_not_self_approval(
                adjustment.company_id,
                adjustment.created_by_id,
                request.user,
                "لا يجوز أن يعتمد منشئ تسوية المخزون تسويته.",
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        try:
            # تمرير المعرفات كما هي للخدمة: هي تتحقق من وجود المخزن
            # والموقع وتبعيتهما، فلا يتحول معرف خاطئ صامتًا إلى تسوية فرع.
            payload = _validated(StockAdjustmentPostSerializer, request)
            post_stock_adjustment(
                adjustment,
                created_by=request.user,
                warehouse=payload.get("warehouse") or None,
                location=payload.get("location") or None,
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(adjustment).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسوية مرحّلة بمستند عكسي مرتبط (M-089)."""
        from .serializers import StockAdjustmentReverseSerializer
        from .services import reverse_stock_adjustment

        adjustment = self.get_object()
        try:
            reason = _validated(StockAdjustmentReverseSerializer, request).get("reason", "")
            reversal = reverse_stock_adjustment(adjustment, user=request.user, reason=reason)
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(reversal).data, status=status.HTTP_201_CREATED)


class PosSessionViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PosSession.objects.select_related("branch", "treasury_account").all()
    serializer_class = PosSessionSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "close": ("retail", "post"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        from rest_framework.exceptions import ValidationError

        from core.models import Branch

        company = self.get_company()
        branch = serializer.validated_data["branch"]
        with transaction.atomic():
            # قفل الفرع يُسلسل فتح ورديتين متزامنتين: الثانية ترى الأولى
            # بعد الالتزام فتُرفض (لا فحص بلا قفل ولا قيد فريد جزئي).
            Branch.objects.select_for_update().get(pk=branch.pk)
            # وردية لكل درج: القيد على (الفرع، حساب الخزينة) لا على الفرع
            # وحده — فرع فيه كاشيرين يفتح ورديتين على درجين مختلفين، وتقرير
            # Z لكل درج (M-037).
            account = serializer.validated_data.get("treasury_account")
            if (
                account is not None
                and PosSession.objects.filter(
                    company=company,
                    branch_id=branch.pk,
                    treasury_account=account,
                    status=PosSession.Status.OPEN,
                ).exists()
            ):
                raise ValidationError("يوجد درج مفتوح بالفعل على هذا الحساب في هذا الفرع — أقفله أولًا.")
            # حساب الوردية على فرعها نفسه: حساب بلا فرع يظهر في كل الفروع
            # فيُعدّ درجه في كل وردية (عدّ مزدوج) — M-037.
            if account is not None and account.branch_id != branch.pk:
                # استثناء الإعداد الأول: شركة بفرع واحد وحساب درج بلا فرع
                # ولم تُستخدم في وردية قبلها — يُقبل بدل إقفال الشاشة.
                single_branch_setup = (
                    account.branch_id is None
                    and company.branches.count() == 1
                    and not PosSession.objects.filter(treasury_account=account).exists()
                )
                if not single_branch_setup:
                    raise ValidationError(
                        "حساب خزينة الوردية يجب أن يكون على فرع الوردية نفسه — الحساب بلا فرع يُعدّ في كل "
                        "الفروع فيتضاعف عدّ النقدية. اربط الحساب بالفرع أو اختر حسابًا عليه."
                    )
            serializer.save(company=company, opened_by=self.request.user)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):

        session = self.get_object()
        counted = _validated(PosSessionCloseSerializer, request)["counted_cash"]
        # إقفال وردية فتحها غيرك بلا ضابط: أي مستخدم يملك retail:post كان
        # يقفل درج غيره ويعدّل مطابقته (M-037). الحارس هنا.
        if session.opened_by_id and session.opened_by_id != request.user.pk:
            from core.permissions import can_view_all_branches
            from permissions.services import user_has_permission

            if not (
                user_has_permission(request.user, session.company, "retail", "approve")
                or can_view_all_branches(request.user, session.company)
            ):
                return Response(
                    {
                        "detail": "إقفال وردية فتحها غيرك يحتاج صلاحية اعتماد المبيعات (retail:approve) — "
                        "اطلب من مدير الفرع إقفالها أو عدّها."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
        try:
            close_pos_session(session, counted_cash=counted, closed_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(session).data)


class ZReportView(APIView):
    """تقرير الإغلاق اليومي (Z): GET ?company=&branch=&date=YYYY-MM-DD"""

    required_permission = ("retail", "view")

    def get(self, request):
        import datetime

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        # تقرير وردية (M-038): ?session=<id> يقرأ لقطة الإقفال المحفوظة على
        # الجلسة — نفس أرقام الإقفال، ولا تتغير بعكس مستند لاحق.
        session_id = request.query_params.get("session")
        if session_id:
            from core.permissions import can_view_all_branches

            session = PosSession.objects.filter(company=company, pk=session_id).select_related("branch").first()
            if session is None:
                return Response({"detail": "الجلسة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
            if not can_view_all_branches(request.user, company) and session.branch_id != getattr(
                request.user, "branch_id", None
            ):
                return Response({"detail": "ليس لديك صلاحية عرض وردية فرع آخر."}, status=status.HTTP_403_FORBIDDEN)
            if session.status != PosSession.Status.CLOSED or not session.z_report:
                return Response(
                    {"detail": "الوردية لم تُقفل بعد — تقرير Z يُقرأ بعد الإقفال."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            data = dict(session.z_report)
            data.update({"session": session.pk, "branch_name": session.branch.name, "closed_by": session.closed_by_id})
            return Response(data)
        branch_id = request.query_params.get("branch")
        if not branch_id:
            return Response({"detail": "الفرع مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            branch = Branch.objects.get(pk=branch_id, company=company)
        except Branch.DoesNotExist:
            return Response({"detail": "الفرع غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        # الفرع المطلوب داخل نطاق المستخدم: فحص تبعية الفرع للشركة وحده
        # كان يسمح لمستخدم فرع بقراءة مبيعات ونقدية فرع آخر برقمه.
        active_branch = branch_from_request(request)
        if active_branch is not None and active_branch.pk != branch.pk:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("ليس لديك صلاحية عرض بيانات فرع آخر.")
        date_str = request.query_params.get("date") or str(clock_today())
        try:
            report_date = datetime.date.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "التاريخ غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        payload = z_report(company=company, branch=branch, report_date=report_date)
        exported = export_response(request, payload, "z-report", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


# ---------------------------------------------------------------------------
# الحزمة (ب): تشغيلات/سيريالات، أذونات تسليم، جرد فعلي
# ---------------------------------------------------------------------------


class ProductBatchViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """تشغيلات المنتجات: نطاق الفرع النشط.

    التشغيلة تحمل كمية وتاريخ انتهاء وفرعًا؛ والشركة وحدها كانت
    النطاق فتُقرأ تشغيلة فرع آخر وكميته وتاريخ انتهائه.
    """

    queryset = ProductBatch.objects.select_related("product", "branch").all()
    serializer_class = ProductBatchSerializer
    permission_map = {"list": RETAIL_READ, "retrieve": RETAIL_READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        expiring = self.request.query_params.get("expiring")
        if expiring == "1":
            import datetime

            qs = qs.filter(
                quantity__gt=0,
                expiry_date__isnull=False,
                expiry_date__lte=clock_today() + datetime.timedelta(days=30),
            )
        return qs.order_by("expiry_date", "id")


class ProductSerialViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """سيريالات المنتجات: نطاق الفرع النشط (السيريال مملوك لفرع)."""

    queryset = ProductSerial.objects.select_related("product", "branch").all()
    serializer_class = ProductSerialSerializer
    permission_map = {"list": RETAIL_READ, "retrieve": RETAIL_READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        stat = self.request.query_params.get("status")
        if stat:
            qs = qs.filter(status=stat)
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(serial_number__icontains=search)
        return qs.order_by("serial_number")


class DeliveryNoteViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = DeliveryNote.objects.select_related("sales_order", "branch").prefetch_related("lines__product").all()
    serializer_class = DeliveryNoteSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "cancel": ("retail", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "delivery_date")
        order = self.request.query_params.get("sales_order")
        if order:
            qs = qs.filter(sales_order_id=order)
        return self.apply_branch_filter(qs.order_by("-delivery_date", "-id"))

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())

    def perform_destroy(self, instance):
        if instance.status != DeliveryNote.Status.DRAFT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن حذف إذن تسليم مرحّل أو ملغى — التصحيح بالعكس.")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        note = self.get_object()
        try:
            post_delivery_note(note, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(note).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        note = self.get_object()
        try:
            cancel_delivery_note(note, created_by=request.user, entry_date=request.data.get("entry_date") or None)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(note).data)


class StockCountSessionViewSet(DocumentHistoryMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """جلسات الجرد: نطاق الفرع النشط قراءة وإنشاءً وتعديلًا.

    مرشح ?branch= الاختياري لم يكن قيدًا أمنيًا، والفرع كان يُقبل كما
    يُرسل، فتفتح جلسة جرد على فرع آخر (واعتمادها يسوّي مخزونه).
    """

    history_resource_type = "stock_count_session"

    queryset = (
        StockCountSession.objects.select_related("branch", "adjustment")
        .prefetch_related("lines__product", "lines__batch")
        .all()
    )
    serializer_class = StockCountSessionSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "history": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "start": ("retail", "post"),
        "submit_count": ("retail", "edit"),
        "approve": ("retail", "approve"),
        "cancel": ("retail", "edit"),
        "reverse": ("retail", "approve"),
        "variances": RETAIL_READ,
        "add_line": ("retail", "edit"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "count_date")
        return qs.order_by("-count_date", "-id")

    def perform_create(self, serializer):
        session = serializer.save(company=self.get_company(), created_by=self.request.user)
        log_model_change(
            instance=session,
            fields=_COUNT_AUDIT_FIELDS,
            action="create",
            resource_type="stock_count_session",
            user=self.request.user,
            label=display_number(session),
            details={"lines": _count_session_snapshot(session)["lines"]},
        )

    def perform_update(self, serializer):
        before = _count_session_snapshot(self.get_object())
        session = serializer.save()
        fresh = StockCountSession.objects.prefetch_related("lines__product").get(pk=session.pk)
        changes = _snapshot_changes(
            before,
            _count_session_snapshot(fresh),
            _COUNT_HEADER_LABELS,
            _COUNT_LINE_LABELS,
        )
        if changes:
            log_action(
                user=self.request.user,
                company=session.company,
                action="update",
                resource_type="stock_count_session",
                object_id=session.pk,
                branch=getattr(session, "branch", None),
                label=display_number(session),
                details={"changes": changes},
            )

    def perform_destroy(self, instance):
        if instance.status != StockCountSession.Status.DRAFT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن حذف جلسة جرد بعد بدء العدّ — ألغِها بدل حذفها.")
        snapshot = _count_session_snapshot(instance)
        session_id, company, label = instance.pk, instance.company, display_number(instance)
        result = super().perform_destroy(instance)
        log_action(
            user=self.request.user,
            company=company,
            action="delete",
            resource_type="stock_count_session",
            object_id=session_id,
            label=label,
            details={"snapshot": snapshot},
        )
        return result

    @action(detail=True, methods=["post"], url_path="lines")
    def add_line(self, request, pk=None):
        """إضافة بند لجلسة مسودة بعد إنشائها."""
        from .models import Product, ProductBatch, StockCountLine

        session = self.get_object()
        if session.status != StockCountSession.Status.DRAFT:
            return Response({"detail": "لا تُضاف بنود لجلسة جرد ليست مسودة."}, status=status.HTTP_400_BAD_REQUEST)
        payload = _validated(StockCountAddLineSerializer, request)
        product = Product.objects.filter(pk=payload["product"], company=session.company).first()
        if product is None:
            return Response({"detail": "المنتج غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        batch = None
        if payload.get("batch"):
            batch = ProductBatch.objects.filter(pk=payload["batch"], company=session.company).first()
            if batch is None:
                return Response({"detail": "التشغيلة غير موجودة في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
            if batch.product_id != product.pk:
                return Response(
                    {"detail": "تشغيلة بند الجرد لا تخص المنتج المختار."}, status=status.HTTP_400_BAD_REQUEST
                )
            if batch.branch_id != session.branch_id:
                return Response({"detail": "تشغيلة بند الجرد ليست في فرع الجلسة."}, status=status.HTTP_400_BAD_REQUEST)
        if product.tracking_mode == Product.TrackingMode.BATCH and batch is None:
            return Response(
                {"detail": "المنتج متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        existing = StockCountLine.objects.filter(session=session, product=product, batch=batch).first()
        old_counted = existing.counted_quantity if existing is not None else None
        line, _created = StockCountLine.objects.update_or_create(
            session=session,
            product=product,
            batch=batch,
            defaults={"counted_quantity": payload.get("counted_quantity")},
        )
        # بند يُضاف أو كميته تتغيّر في مسودة الجرد حدث مستقل — لا تعديل
        # على مستند جرد بلا أثر.
        log_action(
            user=request.user,
            company=session.company,
            action="update",
            resource_type="stock_count_session",
            object_id=session.pk,
            branch=getattr(session, "branch", None),
            label=display_number(session),
            details={
                "changes": [
                    {
                        "field": f"بند «{product.name}» — الكمية المعدودة",
                        "old": "" if old_counted is None else str(old_counted),
                        "new": "" if line.counted_quantity is None else str(line.counted_quantity),
                    }
                ]
            },
        )
        session.refresh_from_db()
        return Response(self.get_serializer(session).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        session = self.get_object()
        try:
            start_count_session(session, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(session).data)

    @action(detail=True, methods=["post"], url_path="submit-count")
    def submit_count(self, request, pk=None):
        """إدخال الكميات المعدودة (أعمى): [{line_id, counted_quantity}] —
        يحفظ العدّ ثم ينقل الجلسة للمراجعة."""
        session = self.get_object()
        counts = _validated(StockCountSubmitSerializer, request)["counts"]
        try:
            save_counted_quantities(session, counts=counts, user=request.user)
            submit_count_session(session, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(session).data)

    @action(detail=True, methods=["get"])
    def variances(self, request, pk=None):
        session = self.get_object()
        return Response(count_session_variances(session))

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        session = self.get_object()
        try:
            approve_count_session(
                session,
                created_by=request.user,
                reason=str(_validated(StockCountApproveSerializer, request).get("reason") or "").strip(),
                branch=self.get_active_branch(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        session.refresh_from_db()
        return Response(
            {
                "session": self.get_serializer(session).data,
                "adjustment_id": session.adjustment_id,
                "adjustment_number": session.adjustment.number if session.adjustment_id else None,
            }
        )

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس جلسة جرد معتمدة: التسوية الناتجة + أرصدة التشغيلات معًا."""
        session = self.get_object()
        from .services import reverse_count_session

        try:
            reverse_count_session(
                session,
                user=request.user,
                reason=str(_validated(StockCountApproveSerializer, request).get("reason") or "").strip(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        session.refresh_from_db()
        return Response(self.get_serializer(session).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        session = self.get_object()
        try:
            cancel_count_session(session, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(session).data)


class InventoryValuationAssessmentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """تقييمات مخزون NRV: إنشاء مسودة ثم ترحيل (تخفيض + قيد) أو عكس دقيق."""

    queryset = InventoryValuationAssessment.objects.select_related(
        "branch", "warehouse", "product", "journal_entry"
    ).all()
    serializer_class = InventoryValuationAssessmentSerializer
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "reverse": ("retail", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        product = self.request.query_params.get("product")
        if product:
            qs = qs.filter(product_id=product)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.status != InventoryValuationAssessment.Status.DRAFT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن حذف تقييم NRV بعد ترحيله — اعكسه بدلًا من ذلك.")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        assessment = self.get_object()
        try:
            post_nrv_assessment(assessment, created_by=request.user, branch=self.get_active_branch())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(assessment).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        assessment = self.get_object()
        try:
            reverse_nrv_assessment(
                assessment,
                created_by=request.user,
                branch=self.get_active_branch(),
                entry_date=request.data.get("entry_date") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(assessment).data)


def _assert_same_advance_payload(existing, data):
    """نفس مفتاح عدم التكرار لا يُقبل إلا بنفس البيانات (بند ٢٧).

    إعادة الإرسال الحقيقية (ضغطتان، إعادة محاولة بعد انقطاع) تحمل نفس
    الحقول فتُعيد السجل القائم. اختلاف أي حقل مرجعي أو مالي يعني طلبًا
    آخر بالمفتاح نفسه، وإعادة السجل القديم تُسقط الطلب الجديد بصمت.
    """
    checks = (
        ("customer", "العميل", True),
        ("treasury_account", "حساب الخزينة", True),
        ("ledger_account", "حساب الالتزام", True),
        ("contract", "عقد الخدمة", True),
        ("amount", "المبلغ", False),
        ("notes", "الملاحظات", False),
        ("service_start_date", "بداية مدة الخدمة", False),
        ("service_months", "عدد شهور الخدمة", False),
    )
    changed = []
    for field, label, is_fk in checks:
        # الحقل غير المرسل يعني «الافتراضي» فلا يُقارن بقيمة محسوبة.
        if field not in data:
            continue
        sent = data.get(field)
        if is_fk:
            sent = getattr(sent, "pk", None)
            current = getattr(existing, f"{field}_id", None)
        else:
            current = getattr(existing, field, None)
        if field == "notes":
            sent = (sent or "").strip()
            current = (current or "").strip()
        if sent is None and current is None:
            continue
        if sent != current:
            changed.append(label)
    if changed:
        raise DRFValidationError(
            "المفتاح نفسه مستخدم ببيانات مختلفة ("
            + "، ".join(changed)
            + ") — طلبان مختلفان لا يحملان مفتاحًا واحدًا؛ صحّح المفتاح أو البيانات."
        )


class CustomerAdvanceViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """دفعات مقدمة من العملاء: إنشاء + اعتراف بالإيراد + عكس."""

    queryset = (
        CustomerAdvance.objects.select_related("customer", "branch", "treasury_account")
        .prefetch_related(
            "recognitions",
            "refunds",
            Prefetch(
                "allocations",
                queryset=CustomerAdvanceAllocation.objects.select_related(
                    "invoice", "created_by", "journal_entry"
                ).order_by("-allocation_date", "-id"),
            ),
        )
        .all()
    )
    serializer_class = CustomerAdvanceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        # دفعة مقدمة من عميل: ذمم مدينة (2140) — تُقبل من التجزئة أو الشراكات.
        "list": either(RETAIL_READ, ("partners", "view")),
        "retrieve": either(RETAIL_READ, ("partners", "view")),
        "create": either(("retail", "create"), ("partners", "create")),
        "schedule": either(RETAIL_READ, ("partners", "view")),
        "post_line": either(("retail", "post"), ("partners", "post")),
        "recognize": either(("retail", "post"), ("partners", "post")),
        "allocate": either(("retail", "post"), ("partners", "post")),
        "refund": either(("retail", "post"), ("partners", "post")),
        "auto_allocation_lock": either(("retail", "post"), ("partners", "post")),
        "reverse": either(("retail", "reverse"), ("partners", "reverse")),
        "reverse_allocation": either(("retail", "reverse"), ("partners", "reverse")),
        "reverse_refund": either(("retail", "reverse"), ("partners", "reverse")),
        # عكس اعتراف بالإيراد على مقدمة: عكس قيد — صلاحية العكس.
        "reverse_recognition": either(("retail", "reverse"), ("partners", "reverse")),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = self.apply_branch_filter(filter_by_date_range(qs, self.request, "advance_date"))
        # ?customer=<id> يحصر المقدمات في عميل واحد. كان الباراميتر يُتجاهل
        # (SearchFilter وحده)، فتظهر مقدمات عميل آخر لعميل لا يملك أي مقدمة
        # — وتحذير «عنده مقدمة غير مخصصة» يقود المحاسب إلى تخصيص خاطئ.
        customer = (self.request.query_params.get("customer") or "").strip()
        if customer:
            if not customer.isdigit():
                return qs.none()
            qs = qs.filter(customer_id=int(customer))
        return qs

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        advance = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="customer_advance",
            object_id=advance.pk,
            branch=getattr(advance, "branch", None),
            label=display_number(advance),
            details={"amount": str(advance.amount), "customer": advance.customer.name},
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company = self.get_company()
        key = (serializer.validated_data.get("idempotency_key") or "").strip()
        if key:
            existing = CustomerAdvance.objects.filter(company=company, idempotency_key=key).first()
            if existing is not None:
                _assert_same_advance_payload(existing, serializer.validated_data)
                return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
        try:
            self.perform_create(serializer)
        except IntegrityError:
            # سباق: طلبان بنفس المفتاح في اللحظة نفسها — القيد الفريد يمنع
            # الثاني فتُلغى حركته ومعاملته، ونُعيد السجل الذي نجح بدل 500.
            existing = CustomerAdvance.objects.filter(company=company, idempotency_key=key).first() if key else None
            if existing is None:
                raise
            _assert_same_advance_payload(existing, serializer.validated_data)
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    @action(detail=True, methods=["post"])
    def recognize(self, request, pk=None):
        # كود حساب الإيراد الافتراضي من الربط (4000 إن لم يُربط) — لا محفورًا.
        def _resolved_revenue_code(company):
            from accounting.services import linked_account_code

            return linked_account_code(company, "default_revenue_account", "4000")

        from .services import recognize_customer_advance

        advance = self.get_object()
        try:
            payload = _validated(CustomerAdvanceRecognizeSerializer, request, context=self.get_serializer_context())
            # الاعتراف بلا فاتورة مستند إليها يحتاج صلاحية «اعتماد»،
            # ومع الفاتورة يكفي صلاحية الإنشاء (المسار القديم شغال).
            invoice = payload.get("sales_invoice")
            allow_unlinked = user_has_permission_in_request(request, advance.company, "retail", "approve")
            recognize_customer_advance(
                advance,
                amount=payload["amount"],
                recognition_date=payload.get("recognition_date") or None,
                revenue_account_code=payload.get("revenue_account_code") or _resolved_revenue_code(advance.company),
                notes=payload.get("notes") or "",
                created_by=request.user,
                sales_invoice=invoice,
                allow_unlinked=allow_unlinked,
                tax_rate=payload.get("tax_rate"),
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["get"])
    def schedule(self, request, pk=None):
        """جدول إطفاء الدفعة المقدمة: السطور بحالتها وإجمالياتها (بند ٢٦)."""
        advance = self.get_object()
        lines = list(advance.schedule_lines.order_by("sequence"))
        data = CustomerAdvanceScheduleLineSerializer(lines, many=True).data
        posted = [line for line in lines if line.status == CustomerAdvanceScheduleLine.Status.POSTED]
        pending = [line for line in lines if line.status == CustomerAdvanceScheduleLine.Status.PENDING]
        return Response(
            {
                "advance": advance.pk,
                "number": advance.number,
                "service_start_date": advance.service_start_date,
                "service_months": advance.service_months,
                "lines": data,
                "totals": {
                    "lines": len(lines),
                    "posted_lines": len(posted),
                    "pending_lines": len(pending),
                    "posted_amount": str(sum((line.amount for line in posted), Decimal("0"))),
                    "pending_amount": str(sum((line.amount for line in pending), Decimal("0"))),
                },
            }
        )

    @action(detail=True, methods=["post"], url_path="post-line")
    def post_line(self, request, pk=None):
        """ترحيل سطر إطفاء: يعترف بإيراد شهره فقط (مدين 2140 / دائن الإيراد)."""
        from .services import post_advance_schedule_line

        advance = self.get_object()
        try:
            payload = _validated(CustomerAdvanceSchedulePostSerializer, request, context=self.get_serializer_context())
            lines = advance.schedule_lines.order_by("sequence")
            if payload.get("line_id") is not None:
                line = lines.filter(pk=payload["line_id"]).first()
            else:
                line = lines.filter(period_year=payload["period_year"], period_month=payload["period_month"]).first()
            if line is None:
                return Response(
                    {"detail": "سطر الإطفاء غير موجود في جدول هذه الدفعة."}, status=status.HTTP_404_NOT_FOUND
                )
            post_advance_schedule_line(line, created_by=request.user)
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def allocate(self, request, pk=None):
        """تخصيص جزء/كل الدفعة على فاتورة مرحّلة: مدين 2140 / دائن 1100."""
        from .services import allocate_customer_advance

        advance = self.get_object()
        try:
            payload = _validated(CustomerAdvanceAllocateSerializer, request, context=self.get_serializer_context())
            invoice = payload["invoice"]
            if invoice.company_id != advance.company_id:
                raise ValueError("فاتورة التخصيص لا تنتمي إلى شركة الدفعة المقدمة.")
            allocate_customer_advance(
                advance,
                invoice=invoice,
                amount=payload["amount"],
                allocation_date=payload.get("allocation_date") or None,
                notes=payload.get("notes") or "",
                created_by=request.user,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="auto-allocation-lock")
    def auto_allocation_lock(self, request, pk=None):
        """قفل/فتح خروج الدفعة من التخصيص التلقائي (يُسجَّل في التدقيق)."""
        from .services import set_customer_advance_auto_allocation_lock

        advance = self.get_object()
        try:
            payload = _validated(
                CustomerAdvanceAutoAllocationLockSerializer, request, context=self.get_serializer_context()
            )
            set_customer_advance_auto_allocation_lock(advance, locked=payload["locked"], created_by=request.user)
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def refund(self, request, pk=None):
        """رد جزئي/كلي من الدفعة المقدمة: مدين 2140 / دائن الخزينة."""
        from .services import refund_customer_advance

        advance = self.get_object()
        try:
            payload = _validated(CustomerAdvanceRefundRequestSerializer, request, context=self.get_serializer_context())
            refund_customer_advance(
                advance,
                amount=payload["amount"],
                refund_date=payload.get("refund_date") or None,
                treasury_account=payload.get("treasury_account"),
                notes=payload.get("notes") or "",
                created_by=request.user,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="allocations/(?P<allocation_id>[0-9]+)/reverse")
    def reverse_allocation(self, request, pk=None, allocation_id=None):
        from .services import reverse_customer_advance_allocation

        advance = self.get_object()
        allocation = CustomerAdvanceAllocation.objects.filter(pk=allocation_id, advance=advance).first()
        if allocation is None:
            return Response({"detail": "التخصيص غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        try:
            reverse_customer_advance_allocation(
                allocation, created_by=request.user, entry_date=request.data.get("entry_date") or None
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="refunds/(?P<refund_id>[0-9]+)/reverse")
    def reverse_refund(self, request, pk=None, refund_id=None):
        from .services import reverse_customer_advance_refund

        advance = self.get_object()
        refund = CustomerAdvanceRefund.objects.filter(pk=refund_id, advance=advance).first()
        if refund is None:
            return Response({"detail": "الرد غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        try:
            reverse_customer_advance_refund(
                refund, created_by=request.user, entry_date=request.data.get("entry_date") or None
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        from .services import reverse_customer_advance

        advance = self.get_object()
        try:
            reverse_customer_advance(
                advance, created_by=request.user, entry_date=request.data.get("entry_date") or None
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="recognitions/(?P<recognition_id>[0-9]+)/reverse")
    def reverse_recognition(self, request, pk=None, recognition_id=None):
        from .services import reverse_customer_advance_recognition

        advance = self.get_object()
        recognition = CustomerAdvanceRecognition.objects.filter(pk=recognition_id, advance=advance).first()
        if recognition is None:
            return Response({"detail": "الاعتراف غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        try:
            reverse_customer_advance_recognition(
                recognition, created_by=request.user, entry_date=request.data.get("entry_date") or None
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class SalesmanCommissionViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """نسب عمولة المندوبين لكل شركة (ه٢) — والرصيد المستحق مع كل صف."""

    queryset = SalesmanCommission.objects.select_related("salesman", "company").all()
    serializer_class = SalesmanCommissionSerializer
    filter_backends = [SearchFilter]
    search_fields = ["salesman__username", "salesman__full_name_ar"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "edit"),
        "update": ("retail", "edit"),
        "partial_update": ("retail", "edit"),
        "destroy": ("retail", "edit"),
    }


class SalesmanCommissionSettlementViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سداد عمولة مندوب من الخزينة (ه٢): إنشاء السند يُرحّله.

    الترحيل في الخدمة نفسها التي تستخدمها الاختبارات: مدين حساب العمولة
    المستحقة / دائن الخزينة، ولا يتجاوز المستحق للمندوب.
    """

    queryset = SalesmanCommissionSettlement.objects.select_related(
        "salesman", "treasury_account", "branch", "journal_entry"
    ).all()
    serializer_class = SalesmanCommissionSettlementSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "salesman__username", "salesman__full_name_ar"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": RETAIL_READ,
        "retrieve": RETAIL_READ,
        "create": ("retail", "post"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_date_range(qs, self.request, "settlement_date")
        return self.apply_branch_filter(qs)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fill_branch(serializer, self)
        settlement = serializer.save(company=self.get_company(), created_by=request.user)
        try:
            post_commission_settlement(settlement, created_by=request.user)
        except ValueError as exc:
            settlement.delete()
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(settlement).data, status=status.HTTP_201_CREATED)
