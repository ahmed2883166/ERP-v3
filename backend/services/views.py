"""واجهات الخدمات العامة — انتقالات الحالة والفوترة عبر services.py فقط."""

import datetime
import functools

from accounting.models import JournalEntry
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import CharField, OuterRef, Prefetch, Subquery
from django.db.models.functions import Cast
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import log_action
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, branch_from_request, write_branch_from_request
from hr.models import Employee
from reports.exporting import export_response
from retail.serializers import SalesInvoiceSerializer

from .models import ServiceBillingCycle, ServiceContract, ServiceOrder, ServiceWorkOrderMaterial
from .serializers import (
    ServiceBillingCycleSerializer,
    ServiceContractSerializer,
    ServiceOrderSerializer,
    ServiceWorkOrderMaterialSerializer,
)
from .services import (
    activate_contract,
    assign_order,
    cancel_contract,
    cancel_order,
    complete_contract,
    complete_order,
    consume_order_materials,
    create_invoice_from_orders,
    generate_billing_cycle,
    generate_due_invoices,
    release_billing_cycle,
    release_invoiced_order,
    renew_contract,
    reopen_order,
    return_order_material,
    service_reports,
    terminate_contract,
    start_order,
    technician_labor_allocation,
)

READ = ("services", "view")
CREATE = ("services", "create")
EDIT = ("services", "edit")
DELETE = ("services", "delete")
POST = ("services", "post")
BASE_PERMISSIONS = {
    "list": READ,
    "retrieve": READ,
    "create": CREATE,
    "update": EDIT,
    "partial_update": EDIT,
    "destroy": DELETE,
}


def _service_error(func):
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
    """معرّف رقمي من query params — نص غير رقمي يرد 400 لا 500."""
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


def _fresh_data(serializer_class, obj):
    obj.refresh_from_db()
    if hasattr(obj, "_prefetched_objects_cache"):
        obj._prefetched_objects_cache.clear()
    return serializer_class(obj).data


class ServiceContractViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = ServiceContract.objects.select_related("branch", "customer").all()
    serializer_class = ServiceContractSerializer
    filter_backends = [SearchFilter]
    search_fields = ["title", "service_type", "category", "customer__name"]
    permission_map = {
        **BASE_PERMISSIONS,
        "activate": EDIT,
        "complete": EDIT,
        "cancel": EDIT,
        "generate_cycle": POST,
        "generate_due_invoices": POST,
        "cycles": READ,
        "renew": EDIT,
        "terminate": POST,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "start_date")
        customer = self.request.query_params.get("customer")
        if customer:
            qs = qs.filter(customer_id=_int_param(customer, "customer"))
        billing_mode = self.request.query_params.get("billing_mode")
        if billing_mode:
            qs = qs.filter(billing_mode=billing_mode)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        if (
            instance.status != ServiceContract.Status.DRAFT
            or instance.orders.exists()
            or instance.billing_cycles.exists()
        ):
            raise DRFValidationError("لا يمكن حذف عقد له أوامر أو دورات أو ليس مسودة — ألغِه بدل الحذف.")
        instance.delete()

    @action(detail=True, methods=["post"])
    @_service_error
    def activate(self, request, pk=None):
        contract = activate_contract(self.get_object().pk, actor=request.user)
        return Response(_fresh_data(ServiceContractSerializer, contract))

    @action(detail=True, methods=["post"])
    @_service_error
    def complete(self, request, pk=None):
        contract = complete_contract(self.get_object().pk, actor=request.user)
        return Response(_fresh_data(ServiceContractSerializer, contract))

    @action(detail=True, methods=["post"])
    @_service_error
    def cancel(self, request, pk=None):
        contract = cancel_contract(self.get_object().pk, actor=request.user)
        return Response(_fresh_data(ServiceContractSerializer, contract))

    @action(detail=True, methods=["post"])
    @_service_error
    def renew(self, request, pk=None):
        """تجديد بسعر جديد: عقد جديد يبدأ بعد نهاية القديم (MH-009)."""
        renewed = renew_contract(
            self.get_object().pk,
            start_date=_parse_date(request.data.get("start_date"), "start_date"),
            price=request.data.get("price"),
            end_date=_parse_date(request.data.get("end_date"), "end_date"),
            actor=request.user,
        )
        return Response(_fresh_data(ServiceContractSerializer, renewed), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_service_error
    def terminate(self, request, pk=None):
        """إنهاء منتصف الفترة بتسوية إشعار دائن على الأيام غير المستخدمة (MH-009)."""
        result = terminate_contract(
            self.get_object().pk,
            termination_date=_parse_date(request.data.get("termination_date"), "termination_date"),
            reason=request.data.get("reason") or "",
            actor=request.user,
        )
        return Response(
            {
                "contract": _fresh_data(ServiceContractSerializer, result["contract"]),
                "settlement": str(result["settlement"]),
                "credit_note": result["credit_note"].pk if result["credit_note"] is not None else None,
                "credit_note_number": result["credit_note"].number if result["credit_note"] is not None else None,
            }
        )

    @action(detail=True, methods=["get"])
    def cycles(self, request, pk=None):
        contract = self.get_object()
        cycles = contract.billing_cycles.select_related("branch", "contract__customer", "sales_invoice")
        return Response(ServiceBillingCycleSerializer(cycles, many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-cycle")
    @_service_error
    def generate_cycle(self, request, pk=None):
        contract = self.get_object()
        period_day = _parse_date(request.data.get("period") or request.data.get("period_start"), "period")
        invoice_date = _parse_date(request.data.get("invoice_date"), "invoice_date")
        # خدمي 12: فوترة جزئية اختيارية حتى تاريخ منقضٍ، بسقف متبقي الشهر.
        through_date = _parse_date(request.data.get("through_date"), "through_date")
        cycle, created = generate_billing_cycle(
            contract.pk,
            period_day=period_day,
            invoice_date=invoice_date,
            actor=request.user,
            through_date=through_date,
        )
        return Response(
            ServiceBillingCycleSerializer(cycle).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="generate-due-invoices")
    @_service_error
    def generate_due_invoices(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        as_of = _parse_date(request.data.get("as_of"), "as_of")
        result = generate_due_invoices(
            company=company, as_of=as_of, actor=request.user, branch=write_branch_from_request(request)
        )
        return Response(result)


class ServiceOrderViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    # قيد أمر الشغل مربوط بمصدره لا بمفتاح على الأمر، فمعرّفه ورقمه يجيان
    # من Subquery واحد على القائمة كلها — بلا استعلام لكل صف.
    _WIP_ENTRY = JournalEntry.objects.filter(
        source_type="service_wip_transfer",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    # قيد ردّ الخامة كمان بمصدره (service_material_return) — يُقرأ بـSubquery
    # على بنود الأمر نفسها، فيصل مع الـprefetch بلا استعلام لكل بند.
    _RETURN_ENTRY = JournalEntry.objects.filter(
        source_type="service_material_return",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    queryset = (
        ServiceOrder.objects.select_related("branch", "customer", "contract", "technician", "sales_invoice")
        .prefetch_related(
            Prefetch(
                "materials",
                queryset=ServiceWorkOrderMaterial.objects.select_related(
                    "product", "warehouse", "journal_entry"
                ).annotate(
                    return_journal_id=Subquery(_RETURN_ENTRY.values("id")[:1]),
                    return_journal_number=Subquery(_RETURN_ENTRY.values("number")[:1]),
                ),
            )
        )
        .annotate(
            wip_journal_id=Subquery(_WIP_ENTRY.values("id")[:1]),
            wip_journal_number=Subquery(_WIP_ENTRY.values("number")[:1]),
        )
        .all()
    )
    serializer_class = ServiceOrderSerializer
    filter_backends = [SearchFilter]
    search_fields = ["title", "description", "customer__name", "technician__full_name_ar", "contract__title"]
    permission_map = {
        **BASE_PERMISSIONS,
        "assign": EDIT,
        "start": EDIT,
        "complete": EDIT,
        "reopen": EDIT,
        "cancel": EDIT,
        "consume_materials": POST,
        "return_material": POST,
        "create_invoice": POST,
        "release_invoice": POST,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "scheduled_date")
        for param, field in (
            ("customer", "customer_id"),
            ("contract", "contract_id"),
            ("technician", "technician_id"),
        ):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: _int_param(value, param)})
        priority = self.request.query_params.get("priority")
        if priority:
            qs = qs.filter(priority=priority)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_update(self, serializer):
        """تعديل أمر شغل — مع أثر لِما يغيّر الفوترة أو المسؤولية.

        الفني و«خارج نطاق الاشتراك» يغيّران من يُحمَّل عليه العمل وهل يُفوتر،
        وهما كانا يمرّان بعد الإنجاز بلا أي أثر في سجل التدقيق: شاشة تقول
        فنيًا والسجل يقول غيره، أو أمر صار «خارج النطاق» بعد تنفيذه فيُفوتر
        مرتين (مرة داخل الاشتراك ومرة فوقه). التغيير يبقى مسموحًا (تصحيح
        بشري وارد) لكن يُسجَّل من غيّره ومن ماذا إلى ماذا (L-042).
        """
        order = serializer.instance
        before = {
            "technician": order.technician_id,
            "bill_outside_subscription": order.bill_outside_subscription,
            "status": order.status,
        }
        saved = serializer.save()
        changes = {}
        if saved.technician_id != before["technician"]:
            changes["technician"] = {"from": before["technician"], "to": saved.technician_id}
        if saved.bill_outside_subscription != before["bill_outside_subscription"]:
            changes["bill_outside_subscription"] = {
                "from": before["bill_outside_subscription"],
                "to": saved.bill_outside_subscription,
            }
        if not changes:
            return
        # الأثر مطلوب لما بعد التنفيذ خصوصًا (تغيير يمس الفوترة أو المسؤولية
        # بعد أن صار للأمر رقم وقيمة)؛ قبله التعديل جزء من إعداد الأمر.
        if before["status"] not in (ServiceOrder.Status.DONE, ServiceOrder.Status.INVOICED):
            return
        if "technician" in changes:
            log_action(
                user=self.request.user,
                company=saved.company,
                action="update",
                resource_type="service_order",
                object_id=saved.pk,
                label=saved.title,
                details={"event": "technician_change", **changes["technician"]},
                document=saved,
            )
        if "bill_outside_subscription" in changes:
            log_action(
                user=self.request.user,
                company=saved.company,
                action="update",
                resource_type="service_order",
                object_id=saved.pk,
                label=saved.title,
                details={"event": "billing_scope_change", **changes["bill_outside_subscription"]},
                document=saved,
            )

    def perform_destroy(self, instance):
        if instance.status != ServiceOrder.Status.DRAFT or instance.materials.filter(consumed=True).exists():
            raise DRFValidationError("لا يمكن حذف أمر ليس مسودة أو له خامات مصروفة — ألغِه بدل الحذف.")
        instance.delete()

    def _order_response(self, order):
        fresh = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(fresh).data)

    @action(detail=True, methods=["post"])
    @_service_error
    def assign(self, request, pk=None):
        order = self.get_object()
        technician = Employee.objects.filter(pk=request.data.get("technician"), company=order.company).first()
        if technician is None:
            raise DRFValidationError({"technician": "الفني غير موجود في هذه الشركة."})
        return self._order_response(assign_order(order.pk, technician, actor=request.user))

    @action(detail=True, methods=["post"])
    @_service_error
    def start(self, request, pk=None):
        return self._order_response(start_order(self.get_object().pk, actor=request.user))

    @action(detail=True, methods=["post"])
    @_service_error
    def complete(self, request, pk=None):
        order = complete_order(
            self.get_object().pk,
            actual_hours=request.data.get("actual_hours"),
            completion_notes=request.data.get("completion_notes"),
            # تاريخ الإنجاز المحاسبي: يُدخَل عند التسجيل المتأخر؛ افتراضيًا
            # «النهاردة» من الساعة المركزية.
            completed_date=_parse_date(request.data.get("completed_date"), "completed_date"),
            actor=request.user,
        )
        return self._order_response(order)

    @action(detail=True, methods=["post"])
    @_service_error
    def reopen(self, request, pk=None):
        return self._order_response(reopen_order(self.get_object().pk, actor=request.user))

    @action(detail=True, methods=["post"])
    @_service_error
    def cancel(self, request, pk=None):
        return self._order_response(cancel_order(self.get_object().pk, actor=request.user))

    @action(detail=True, methods=["post"], url_path="consume-materials")
    @_service_error
    def consume_materials(self, request, pk=None):
        order = self.get_object()
        consume_order_materials(
            order.pk,
            actor=request.user,
            material_ids=request.data.get("material_ids"),
            issue_date=_parse_date(request.data.get("issue_date"), "issue_date"),
        )
        return self._order_response(order)

    @action(detail=True, methods=["post"], url_path="return-material")
    @_service_error
    def return_material(self, request, pk=None):
        """ردّ خامة مصروفة (كلها أو جزءًا منها) وإرجاعها للمخزون (M-107)."""
        order = self.get_object()
        material_id = request.data.get("material") or request.data.get("material_id")
        if material_id in (None, ""):
            raise DRFValidationError({"material": "حدّد الخامة المطلوب ردّها."})
        return_order_material(
            order.pk,
            _int_param(material_id, "material"),
            quantity=request.data.get("quantity"),
            reason=request.data.get("reason") or "",
            actor=request.user,
        )
        return self._order_response(order)

    @action(detail=False, methods=["post"], url_path="create-invoice")
    @_service_error
    def create_invoice(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        invoice = create_invoice_from_orders(
            company=company,
            order_ids=request.data.get("order_ids") or request.data.get("orders"),
            invoice_date=_parse_date(request.data.get("invoice_date"), "invoice_date"),
            actor=request.user,
            branch=write_branch_from_request(request),
        )
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="release-invoice")
    @_service_error
    def release_invoice(self, request, pk=None):
        return self._order_response(release_invoiced_order(self.get_object().pk, actor=request.user))


class ServiceWorkOrderMaterialViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = ServiceWorkOrderMaterial.objects.select_related(
        "order", "product", "warehouse", "location", "batch"
    ).all()
    serializer_class = ServiceWorkOrderMaterialSerializer
    company_field = "order__company"
    branch_field = "order__branch"
    permission_map = BASE_PERMISSIONS

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        order = self.request.query_params.get("order")
        if order:
            qs = qs.filter(order_id=_int_param(order, "order"))
        return qs

    def perform_create(self, serializer):
        # نطاق الشركة/الفرع من أمر الشغل نفسه — لا إنشاء على أمر شركة أخرى.
        order = serializer.validated_data["order"]
        if order.company_id != self.get_company().pk:
            raise DRFValidationError({"order": "أمر الشغل لا يتبع هذه الشركة."})
        branch = self.get_active_branch()
        if branch is not None and order.branch_id not in (None, branch.pk):
            raise DRFValidationError({"order": "أمر الشغل لا يتبع الفرع النشط."})
        serializer.save(created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.consumed:
            raise DRFValidationError("الخامة مصروفة من المخزون — لا يمكن حذفها.")
        instance.delete()


class ServiceBillingCycleViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = ServiceBillingCycle.objects.select_related("branch", "contract__customer", "sales_invoice").all()
    serializer_class = ServiceBillingCycleSerializer
    permission_map = {"list": READ, "retrieve": READ, "release": POST}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "period_start")
        contract = self.request.query_params.get("contract")
        if contract:
            qs = qs.filter(contract_id=_int_param(contract, "contract"))
        return qs

    @action(detail=True, methods=["post"])
    @_service_error
    def release(self, request, pk=None):
        cycle = release_billing_cycle(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)


class ServiceReportsView(APIView):
    required_permission = READ

    def get(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            date_from = _parse_date(request.query_params.get("date_from"), "date_from")
            date_to = _parse_date(request.query_params.get("date_to"), "date_to")
        except DRFValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = service_reports(
            company=company,
            branch=branch,
            date_from=date_from,
            date_to=date_to,
        )
        exported = export_response(request, payload, "service-reports", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class TechnicianLaborView(APIView):
    """توزيع تكلفة عمالة الفنيين على أوامر الشغل والعقود بالساعات (تحليل ربحية).

    قراءة فقط: لا قيد ولا ترحيل. **أداة إدارية على مستوى الشركة**: تحتاج
    ``services:view`` **و«كل الفروع»** (`core:branch_all`)، لأن التكلفة
    والمعدل على مستوى الشركة — مستخدم مقيّد بفرع كان يرى أسماء وتكاليف
    مرتبات موظفي كل الفروع. تمرير ``branch`` يضيّق **الأوامر** فقط، ويُفصح
    عن ذلك في ``note_ar``.
    """

    required_permission = READ

    def get(self, request):
        from core.permissions import can_view_all_branches, company_from_request
        from hr.models import PayrollCycle

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        # الفحص قبل أي استعلام: مستخدم مقيّد بفرع لا يفرّق بين «دورة موجودة
        # في شركتي» (403) و«غير موجودة» (404) — كلاهما 403 بلا تسريب وجود.
        if not can_view_all_branches(request.user, company):
            return Response(
                {"detail": "توزيع عمالة الفنيين أداة إدارية على مستوى الشركة — تحتاج صلاحية كل الفروع."},
                status=status.HTTP_403_FORBIDDEN,
            )
        raw_cycle = request.query_params.get("cycle")
        if not raw_cycle:
            return Response({"detail": "cycle مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            cycle_id = int(raw_cycle)
        except (TypeError, ValueError):
            return Response({"cycle": "معرّف الدورة غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        cycle = PayrollCycle.objects.filter(pk=cycle_id, company=company).first()
        if cycle is None:
            return Response({"detail": "دورة الرواتب غير موجودة في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        branch = branch_from_request(request)
        return Response(technician_labor_allocation(cycle, branch=branch))
