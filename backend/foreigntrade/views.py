"""واجهات الاستيراد والتصدير — الانتقالات والترحيل عبر services.py فقط."""

import datetime
import functools
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_from_request,
    company_from_request,
    write_branch_from_request,
)
from retail.serializers import SalesInvoiceSerializer

from .models import (
    AccruedCostSettlement,
    CustomsDeclaration,
    LetterOfCredit,
    Shipment,
    ShipmentCost,
    ShipmentLine,
)
from .serializers import (
    AccruedCostSettlementSerializer,
    CustomsDeclarationSerializer,
    LetterOfCreditSerializer,
    ShipmentCostSerializer,
    ShipmentLineSerializer,
    ShipmentSaleSerializer,
    ShipmentSerializer,
)
from .services import (
    allocate_costs,
    apply_supplier_payment_to_shipment,
    arrive_shipment,
    cancel_shipment,
    close_letter_of_credit,
    create_export_invoice,
    create_invoice_from_shipment,
    deliver_export_shipment,
    dispatch_shipment,
    open_letter_of_credit,
    receive_export_shipment,
    settle_letter_of_credit,
    post_customs_declaration,
    post_value_delta,
    profitability_report,
    receive_shipment,
    reverse_shipment_receipt,
    settle_foreign_supplier,
    shipment_supplier_balance,
    shipment_profitability,
)

READ = ("foreigntrade", "view")
CREATE = ("foreigntrade", "create")
EDIT = ("foreigntrade", "edit")
DELETE = ("foreigntrade", "delete")
POST = ("foreigntrade", "post")
REVERSE = ("foreigntrade", "reverse")
APPROVE = ("foreigntrade", "approve")

BASE_PERMISSIONS = {
    "list": READ,
    "retrieve": READ,
    "create": CREATE,
    "update": EDIT,
    "partial_update": EDIT,
    "destroy": DELETE,
}


def _trade_error(func):
    """أخطاء الخدمة (عربية) تخرج 400 لا 500."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


def _int_param(value, field):
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise DRFValidationError({field: "قيمة غير صالحة."}) from exc


def _parse_date(value, field):
    if value in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise DRFValidationError({field: "تاريخ غير صحيح."}) from exc


def _parse_decimal(value, field):
    """رقم عشري اختياري من الطلب — الخطأ 400 باسم الحقل لا 500 من الخدمة."""
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise DRFValidationError({field: "قيمة رقمية غير صالحة."}) from exc


def _fresh(serializer_class, obj):
    obj.refresh_from_db()
    if hasattr(obj, "_prefetched_objects_cache"):
        obj._prefetched_objects_cache.clear()
    return Response(serializer_class(obj).data)


class ShipmentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = (
        Shipment.objects.select_related("branch", "supplier", "warehouse", "currency", "journal_entry")
        .prefetch_related("lines__product", "costs", "sales__invoice")
        .all()
    )
    serializer_class = ShipmentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "reference", "bill_of_lading_no", "supplier__name", "origin_country", "arrival_port"]
    permission_map = {
        **BASE_PERMISSIONS,
        "allocate": EDIT,
        "dispatch_shipment": POST,
        "arrive": POST,
        "receive": POST,
        "cancel": EDIT,
        "post_value_delta": POST,
        "profitability": READ,
        "sales": READ,
        "create_invoice": POST,
        "receive_export": POST,
        "deliver": POST,
        "create_export_invoice": POST,
        # بند ٣ في إعادة فحص ٢٤ ديسمبر: أربعة أفعال مالية في الشحنة كانت
        # غائبة عن الخريطة، فيرفضها الحارس 403 لمدير الشركة العادي
        # (سداد المورد وربط المقدمة وعكس الاستلام ورصيد المورد) — وتنجح
        # بمستخدم خارق وحده. الأفعال الثلاثة الكاتبة تحتاج foreigntrade:post
        # ورصيد المورد قراءة.
        "settle_supplier": POST,
        "supplier_balance": READ,
        "reverse_receipt": POST,
        "apply_supplier_payment": POST,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "shipping_date")
        for param, field in (("supplier", "supplier_id"), ("currency", "currency_id")):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: _int_param(value, param)})
        direction = self.request.query_params.get("direction")
        if direction:
            qs = qs.filter(direction=direction)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.received_at is not None or instance.sales.exists():
            raise DRFValidationError("شحنة مستلمة أو صدرت منها فاتورة لا تُحذف — ألغِها بدل الحذف.")
        if instance.status not in {Shipment.Status.DRAFT, Shipment.Status.CANCELLED}:
            raise DRFValidationError("لا تُحذف إلا شحنة مسودة أو ملغاة.")
        instance.delete()

    @action(detail=True, methods=["post"])
    @_trade_error
    def allocate(self, request, pk=None):
        shipment = self.get_object()
        # إعادة التوزيع بعد الاستلام تكتب فوق تكلفة الوحدة الواقعة المخزّنة
        # في البنود، بينما المخزون والقيود تحمل التكلفة القديمة — فينحرف
        # المستند عن الدفتر بلا أي مستند عكسي. التوزيع قبل الاستلام فقط.
        if shipment.received_at is not None:
            raise DRFValidationError(
                "الشحنة مستلمة — تكلفتها الواقعة مثبتة في المخزون والقيود؛ صحّح بتسوية مخزون بدل إعادة التوزيع."
            )
        result = allocate_costs(shipment)
        return Response(result)

    # الاسم ليس «dispatch»: هذا اسم طريقة ViewSet.dispatch في DRF، فتسمية
    # الأكشن به كانت تُغطّيها وتمرّر WSGIRequest بدل self لكل طلب على
    # /api/foreigntrade/shipments/ (AttributeError: 'WSGIRequest' object has
    # no attribute 'query_params'). url_path يحفظ الرابط الظاهر كما هو.
    @action(detail=True, methods=["post"], url_path="dispatch")
    @_trade_error
    def dispatch_shipment(self, request, pk=None):
        shipment = dispatch_shipment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"])
    @_trade_error
    def arrive(self, request, pk=None):
        shipment = arrive_shipment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            arrival_date=_parse_date(request.data.get("arrival_date"), "arrival_date"),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"])
    @_trade_error
    def receive(self, request, pk=None):
        shipment = self.get_object()
        warehouse = None
        warehouse_id = request.data.get("warehouse")
        if warehouse_id:
            from warehouses.models import Warehouse

            warehouse = Warehouse.objects.filter(pk=warehouse_id, company=self.get_company()).first()
            if warehouse is None:
                raise DRFValidationError({"warehouse": "المخزن غير موجود في هذه الشركة."})
        shipment = receive_shipment(
            shipment.pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            warehouse=warehouse,
            movement_date=_parse_date(request.data.get("movement_date"), "movement_date"),
            # استلام جزئي (بند ٣٨): {"<line id>": "40"} — كانت الكمية
            # المطلوبة تُتجاهل صامتًا وتُستلم الشحنة كاملة.
            quantities=request.data.get("quantities") or None,
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"])
    @_trade_error
    def cancel(self, request, pk=None):
        shipment = cancel_shipment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"], url_path="settle-supplier")
    @_trade_error
    def settle_supplier(self, request, pk=None):
        """سداد مورد أجنبي على الشحنة — بفرق عملة محقق."""
        from treasury.models import TreasuryAccount

        treasury = TreasuryAccount.objects.filter(
            pk=request.data.get("treasury_account"), company=self.get_company()
        ).first()
        if treasury is None:
            raise DRFValidationError({"treasury_account": "حساب السداد غير موجود في هذه الشركة."})
        payment = settle_foreign_supplier(
            self.get_object().pk,
            company=self.get_company(),
            amount_fc=request.data.get("amount_fc"),
            rate=request.data.get("rate"),
            payment_date=_parse_date(request.data.get("payment_date"), "payment_date"),
            treasury_account=treasury,
            actor=request.user,
            branch_scope=branch_from_request(request),
            notes=(request.data.get("notes") or "").strip(),
        )
        shipment = payment.shipment
        return Response(
            {
                "id": payment.pk,
                "amount_fc": str(payment.amount_fc),
                "rate": str(payment.rate),
                "amount_base": str(payment.amount_base),
                "journal_entry": payment.journal_entry_id,
                "balance": shipment_supplier_balance(shipment),
            }
        )

    @action(detail=True, methods=["get"], url_path="supplier-balance")
    def supplier_balance(self, request, pk=None):
        return Response(shipment_supplier_balance(self.get_object()))

    @action(detail=True, methods=["post"], url_path="reverse-receipt")
    @_trade_error
    def reverse_receipt(self, request, pk=None):
        """عكس استلام شحنة: إرجاع المخزون وعكس القيد وإعادة الشحنة إلى «وصلت»."""
        shipment = reverse_shipment_receipt(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            reason=(request.data.get("reason") or "").strip(),
            entry_date=_parse_date(request.data.get("entry_date"), "entry_date"),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"], url_path="apply-supplier-payment")
    @_trade_error
    def apply_supplier_payment(self, request, pk=None):
        """مقدمة/شيك مورّد على الحساب يُحتسب سدادًا لهذه الشحنة (بند ١ و١٢).

        بلا هذا الربط تُقفل المقدمة 2000 في الدفتر ويبقى متبقي الشحنة
        كاملًا، فيُقبل سداد ثانٍ — سداد مزدوج فعلي.
        """
        apply_supplier_payment_to_shipment(
            self.get_object().pk,
            company=self.get_company(),
            payment_id=_int_param(request.data.get("payment"), "payment"),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
            notes=(request.data.get("notes") or "").strip(),
        )
        return _fresh(ShipmentSerializer, self.get_object())

    @action(detail=True, methods=["post"], url_path="post-value-delta")
    @_trade_error
    def post_value_delta(self, request, pk=None):
        """ترحيل فرق تعديل القيمة بعد الاستلام (M-043)."""
        shipment = post_value_delta(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            entry_date=_parse_date(request.data.get("entry_date"), "entry_date"),
            reason=(request.data.get("reason") or "").strip(),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["get"])
    def profitability(self, request, pk=None):
        # FT-10: تاريخ قطع اختياري ?as_of=YYYY-MM-DD
        as_of = _parse_date(request.query_params.get("as_of"), "as_of")
        return Response(shipment_profitability(self.get_object(), as_of=as_of))

    @action(detail=True, methods=["get"])
    def sales(self, request, pk=None):
        sales = self.get_object().sales.select_related("invoice").prefetch_related("lines__shipment_line__product")
        return Response(ShipmentSaleSerializer(sales, many=True).data)

    @action(detail=True, methods=["post"], url_path="create-invoice")
    @_trade_error
    def create_invoice(self, request, pk=None):
        company = self.get_company()
        customer = None
        customer_id = request.data.get("customer")
        if customer_id:
            from partners.models import Customer

            customer = Customer.objects.filter(pk=customer_id, company=company).first()
            if customer is None:
                raise DRFValidationError({"customer": "العميل غير موجود في هذه الشركة."})
        invoice = create_invoice_from_shipment(
            self.get_object().pk,
            company=company,
            lines=request.data.get("lines") or [],
            actor=request.user,
            customer=customer,
            invoice_date=_parse_date(request.data.get("invoice_date"), "invoice_date"),
            branch_scope=write_branch_from_request(request),
            notes=request.data.get("notes") or "",
            # FT-11: الخصم والعملة وسعر الصرف كانت تُسقَط هنا بصمت — الخصم
            # يخرج صفرًا فيزيد إيراد ربحية الشحنة، وطلب USD يخرج بعملة
            # الشركة وبإجمالي غير صحيح. الخدمة تقبلها منذ البداية؛ الواجهة
            # لم تكن تمرّرها.
            discount_total=_parse_decimal(request.data.get("discount_total"), "discount_total"),
            currency=request.data.get("currency") or None,
            exchange_rate=_parse_decimal(request.data.get("exchange_rate"), "exchange_rate"),
        )
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="receive-export")
    @_trade_error
    def receive_export(self, request, pk=None):
        """استلام شحنة تصدير: تحميل بضاعة موجودة في المخزن (بلا شراء ولا ذمة مورّد)."""
        from warehouses.models import Warehouse

        warehouse = None
        warehouse_id = request.data.get("warehouse")
        if warehouse_id:
            warehouse = Warehouse.objects.filter(pk=warehouse_id, company=self.get_company()).first()
            if warehouse is None:
                raise DRFValidationError({"warehouse": "المخزن غير موجود في هذه الشركة."})
        shipment = receive_export_shipment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            warehouse=warehouse,
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"])
    @_trade_error
    def deliver(self, request, pk=None):
        """تسليم/صرف شحنة تصدير: خروج البضاعة بتكلفتها الفعلية واستحقاق تكاليف التصدير."""
        shipment = deliver_export_shipment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            delivery_date=_parse_date(request.data.get("delivery_date"), "delivery_date"),
            notes=(request.data.get("notes") or "").strip(),
        )
        return _fresh(ShipmentSerializer, shipment)

    @action(detail=True, methods=["post"], url_path="create-export-invoice")
    @_trade_error
    def create_export_invoice(self, request, pk=None):
        """فاتورة تصدير بعملة الشحنة وسعر صرفها، وذمة على عميل الشحنة."""
        invoice = create_export_invoice(
            self.get_object().pk,
            company=self.get_company(),
            lines=request.data.get("lines") or None,
            actor=request.user,
            invoice_date=_parse_date(request.data.get("invoice_date"), "invoice_date"),
            branch_scope=write_branch_from_request(request),
            notes=request.data.get("notes") or "",
            discount_total=request.data.get("discount_total"),
        )
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


class ShipmentLineViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ShipmentLine.objects.select_related("product", "shipment").all()
    serializer_class = ShipmentLineSerializer
    filter_backends = [SearchFilter]
    search_fields = ["product__name", "description"]
    permission_map = {
        **BASE_PERMISSIONS,
    }
    company_field = "shipment__company"
    # فرع البند فرع شحنته: بلا هذا كان مستخدم فرع يقرأ ويعدّل بنود شحنات
    # فرع آخر في نفس الشركة (القائمة كانت مصفّاة بالشركة فقط).
    branch_field = "shipment__branch"

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        shipment = self.request.query_params.get("shipment")
        if shipment:
            qs = qs.filter(shipment_id=_int_param(shipment, "shipment"))
        return qs

    def perform_destroy(self, instance):
        # الحذف لا يمرّ على ``ShipmentLineSerializer.validate`` (التحقق
        # للتعديل والإنشاء فقط)، فبند شحنة مستلمة كان يُحذف بـDELETE
        # عادي: تختفي كميته وتكلفته من المستند بينما المخزون والقيود
        # تحملها — فينحرف تقرير الشحنة عن الدفتر بلا أي عكس.
        shipment = instance.shipment
        if shipment.received_at is not None:
            raise DRFValidationError("بند شحنة مستلمة لا يُحذف — صحّح بتسوية مخزون.")
        if shipment.status != Shipment.Status.DRAFT:
            raise DRFValidationError("بند شحنة خارج المسودة لا يُحذف — أعدها مسودة أو ألغِ الشحنة.")
        instance.delete()


class ShipmentCostViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ShipmentCost.objects.select_related("shipment").all()
    serializer_class = ShipmentCostSerializer
    filter_backends = [SearchFilter]
    search_fields = ["reference", "note"]
    permission_map = {
        **BASE_PERMISSIONS,
    }
    company_field = "shipment__company"
    # فرع البند فرع شحنته: بلا هذا كان مستخدم فرع يقرأ ويعدّل بنود شحنات
    # فرع آخر في نفس الشركة (القائمة كانت مصفّاة بالشركة فقط).
    branch_field = "shipment__branch"

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        shipment = self.request.query_params.get("shipment")
        if shipment:
            qs = qs.filter(shipment_id=_int_param(shipment, "shipment"))
        return qs

    def perform_destroy(self, instance):
        # نفس ثغرة البند: تكلفة شحنة مستلمة حُذفت بـDELETE تختفي من
        # المستند بينما قيد الاستلام رحّل قيمتها إلى المخزون و2120 —
        # فرق دائم بين المستند والدفتر بلا مستند يفسّره.
        shipment = instance.shipment
        if shipment.received_at is not None:
            raise DRFValidationError("تكلفة شحنة مستلمة لا تُحذف — صحّح بتسوية مخزون.")
        if shipment.status != Shipment.Status.DRAFT:
            raise DRFValidationError("تكلفة شحنة خارج المسودة لا تُحذف — أعدها مسودة أو ألغِ الشحنة.")
        instance.delete()


class LetterOfCreditViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = LetterOfCredit.objects.select_related("supplier", "shipment", "currency").all()
    serializer_class = LetterOfCreditSerializer
    # خريطة واحدة: كانت هناك خريطة ثانية بعدها بلا أفعال الاعتماد، فتغلب
    # عليها وتحوّل open/settle إلى 403 لمدير الشركة (بند ٣).
    permission_map = {**BASE_PERMISSIONS, "open": POST, "settle": POST, "close": EDIT}
    filter_backends = [SearchFilter]
    search_fields = ["number", "bank_name", "supplier__name"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "open_date")
        shipment = self.request.query_params.get("shipment")
        if shipment:
            qs = qs.filter(shipment_id=_int_param(shipment, "shipment"))
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    @action(detail=True, methods=["post"])
    @_trade_error
    def open(self, request, pk=None):
        """فتح الاعتماد: نقل الهامش من البنك إلى حساب الهامش بقيد حقيقي."""
        from treasury.models import TreasuryAccount

        treasury = TreasuryAccount.objects.filter(
            pk=request.data.get("treasury_account"), company=self.get_company()
        ).first()
        if treasury is None:
            raise DRFValidationError({"treasury_account": "حساب البنك غير موجود في هذه الشركة."})
        lc = open_letter_of_credit(
            self.get_object().pk,
            company=self.get_company(),
            treasury_account=treasury,
            margin_amount=request.data.get("margin_amount"),
            open_date=_parse_date(request.data.get("open_date"), "open_date"),
            actor=request.user,
            branch_scope=branch_from_request(request),
        )
        return _fresh(LetterOfCreditSerializer, lc)

    @action(detail=True, methods=["post"])
    @_trade_error
    def settle(self, request, pk=None):
        """تصفية الاعتماد: سداد المورّد من الهامش ثم البنك، وفرق العملة المحقق."""
        from treasury.models import TreasuryAccount

        treasury = None
        treasury_id = request.data.get("treasury_account")
        if treasury_id:
            treasury = TreasuryAccount.objects.filter(pk=treasury_id, company=self.get_company()).first()
            if treasury is None:
                raise DRFValidationError({"treasury_account": "حساب البنك غير موجود في هذه الشركة."})
        payment = settle_letter_of_credit(
            self.get_object().pk,
            company=self.get_company(),
            amount_fc=request.data.get("amount_fc"),
            rate=request.data.get("rate"),
            settlement_date=_parse_date(request.data.get("settlement_date"), "settlement_date"),
            treasury_account=treasury,
            actor=request.user,
            branch_scope=branch_from_request(request),
            notes=(request.data.get("notes") or "").strip(),
            entry_date=_parse_date(request.data.get("entry_date"), "entry_date"),
        )
        return Response(
            {
                "id": payment.pk,
                "amount_fc": str(payment.amount_fc),
                "rate": str(payment.rate),
                "amount_base": str(payment.amount_base),
                "journal_entry": payment.journal_entry_id,
                "letter_of_credit_status": payment.letter_of_credit.status,
                "margin_balance": str(payment.letter_of_credit.margin_balance),
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    @_trade_error
    def close(self, request, pk=None):
        """إلغاء الاعتماد ورد الهامش المتبقي إلى البنك."""
        lc = close_letter_of_credit(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
            close_date=_parse_date(request.data.get("close_date"), "close_date"),
            reason=(request.data.get("reason") or "").strip(),
        )
        return _fresh(LetterOfCreditSerializer, lc)


class AccruedCostSettlementViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سداد مستحقات التكاليف (2120) من خزينة حقيقية — بند ٤٠."""

    queryset = AccruedCostSettlement.objects.select_related(
        "shipment", "customs_declaration", "supplier", "treasury_account", "journal_entry"
    ).all()
    serializer_class = AccruedCostSettlementSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {**BASE_PERMISSIONS, "create": POST}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        shipment = self.request.query_params.get("shipment")
        if shipment:
            qs = qs.filter(shipment_id=_int_param(shipment, "shipment"))
        return qs

    def create(self, request, *args, **kwargs):
        from partners.models import Supplier
        from treasury.models import TreasuryAccount

        from .services import settle_accrued_costs

        company = self.get_company()
        treasury = TreasuryAccount.objects.filter(pk=request.data.get("treasury_account"), company=company).first()
        if treasury is None:
            raise DRFValidationError({"treasury_account": "حساب السداد غير موجود في هذه الشركة."})
        shipment = None
        if request.data.get("shipment"):
            shipment = Shipment.objects.filter(pk=request.data.get("shipment"), company=company).first()
            if shipment is None:
                raise DRFValidationError({"shipment": "الشحنة غير موجودة في هذه الشركة."})
        declaration = None
        if request.data.get("customs_declaration"):
            declaration = CustomsDeclaration.objects.filter(
                pk=request.data.get("customs_declaration"), shipment__company=company
            ).first()
            if declaration is None:
                raise DRFValidationError({"customs_declaration": "البيان الجمركي غير موجود في هذه الشركة."})
        supplier = None
        if request.data.get("supplier"):
            supplier = Supplier.objects.filter(pk=request.data.get("supplier"), company=company).first()
            if supplier is None:
                raise DRFValidationError({"supplier": "شركة الشحن غير موجودة في هذه الشركة."})
        try:
            settlement = settle_accrued_costs(
                company=company,
                treasury_account=treasury,
                amount=request.data.get("amount"),
                settlement_date=_parse_date(request.data.get("settlement_date"), "settlement_date"),
                shipment=shipment,
                customs_declaration=declaration,
                supplier=supplier,
                cost_kind=(request.data.get("cost_kind") or "").strip(),
                notes=(request.data.get("notes") or "").strip(),
                actor=request.user,
                branch_scope=write_branch_from_request(request),
                entry_date=_parse_date(request.data.get("entry_date"), "entry_date"),
            )
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from None
        return Response(AccruedCostSettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)


class CustomsDeclarationViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = CustomsDeclaration.objects.select_related("shipment", "journal_entry").all()
    serializer_class = CustomsDeclarationSerializer
    filter_backends = [SearchFilter]
    search_fields = ["declaration_no", "customs_office", "shipment__number", "shipment__reference"]
    permission_map = {
        **BASE_PERMISSIONS,
        "post_declaration": POST,
    }
    company_field = "shipment__company"
    # البيان الجمركي مستند فرع شحنته: بلا تصفية الفرع كان مستخدم فرع يقرأ
    # بيانات جمركية وضريبية لشحنات فرع آخر ويعدّلها ويحذفها.
    branch_field = "shipment__branch"

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        shipment = self.request.query_params.get("shipment")
        if shipment:
            qs = qs.filter(shipment_id=_int_param(shipment, "shipment"))
        return qs

    def perform_destroy(self, instance):
        if instance.status == CustomsDeclaration.Status.POSTED:
            raise DRFValidationError("بيان مرحّل لا يُحذف — اعكس قيده أولًا.")
        instance.delete()

    @action(detail=True, methods=["post"], url_path="post")
    @_trade_error
    def post_declaration(self, request, pk=None):
        declaration = post_customs_declaration(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=branch_from_request(request),
        )
        return _fresh(CustomsDeclarationSerializer, declaration)


class ProfitabilityViewSet(BranchScopedMixin, viewsets.ViewSet):
    """ربحية الشحنات — قراءة فقط، مصفّاة بفرع المستخدم.

    كانت الشركة وحدها نطاقها: مستخدم مقيّد بفرع كان يقرأ إيراد وتكلفة
    وربح شحنات فروع أخرى في نفس الشركة. التصفية بنفس mixin قوائم الشحنات
    (`ShipmentViewSet`) فلا منطق نطاق ثانٍ.
    """

    permission_map = {"list": READ}
    filter_backends = [SearchFilter]

    def list(self, request):
        """ربحية الشحنات لنطاق المستخدم، وبفترة اختيارية (بند ٢٣٦).

        الفترة تُقرأ من ``?date_from=``/``?date_to=`` على تاريخ الشحن — نفس
        حقل قائمة الشحنات. تاريخ غير صحيح أو فترة معكوسة يُرفضان 400 بدل
        تجاهلهما صامتين: تقرير مالي بفترة فُهمت غلط يعطي رقمًا غلط بلا إنذار.
        """
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        date_from = _parse_date(request.query_params.get("date_from"), "date_from")
        date_to = _parse_date(request.query_params.get("date_to"), "date_to")
        as_of = _parse_date(request.query_params.get("as_of"), "as_of")
        if date_from is not None and date_to is not None and date_from > date_to:
            return Response(
                {"detail": "فترة التقرير معكوسة: تاريخ البداية بعد تاريخ النهاية."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        scoped = self.apply_branch_filter(Shipment.objects.filter(company=company))
        ids = request.query_params.get("shipment")
        if ids:
            scoped = scoped.filter(pk=_int_param(ids, "shipment"))
        rows = profitability_report(
            company,
            shipment_ids=list(scoped.values_list("pk", flat=True)),
            date_from=date_from,
            date_to=date_to,
            as_of=as_of,
        )
        # الشحنة بلا تاريخ شحن لا تدخل تقريرًا بفترة. إسقاطها معلن في مخرج
        # التقرير نفسه لا في وصف الدالة وحدها: مستخدم يقرأ مجموعًا ناقصًا
        # بلا أن يعرف أن شحنات خرجت من الحساب يبني قرارًا على رقم غلط.
        # بلا فترة لا شيء يُسقط، فالعدّاد صفر.
        excluded = 0
        if date_from is not None or date_to is not None:
            excluded = scoped.filter(shipping_date__isnull=True).count()
        return Response(
            {
                "rows": rows,
                "included_count": len(rows),
                "excluded_without_shipping_date": excluded,
                "as_of": str(as_of) if as_of is not None else None,
            }
        )
