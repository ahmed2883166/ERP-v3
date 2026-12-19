"""واجهات العهد — كل ViewSet يعلن permission_map لموديول custody."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, assert_treasury_in_branch, branch_from_request

from .models import Custody, CustodySettlement
from .serializers import (
    CustodyCreateSerializer,
    CustodyPayablePaymentSerializer,
    CustodyReversalDateSerializer,
    CustodySerializer,
    CustodySettlementSerializer,
    CustodySettleSerializer,
    CustodyShortfallSerializer,
)
from .services import (
    close_custody_shortfall,
    custody_ledger,
    issue_custody,
    pay_employee_payable,
    reverse_issue,
    reverse_settlement,
    settle_custody,
)


def _validated(serializer_class, request, context=None):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورفض الحقول المجهولة."""
    serializer = serializer_class(data=request.data, context=context or {})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _confirmed(value):
    """تأكيد صريح: True أو None — النص "false" ليس تأكيدًا."""
    return True if value else None


READ = ("custody", "view")


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""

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


class CustodyViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Custody.objects.select_related("employee", "treasury_account", "company").prefetch_related(
        "settlements__lines", "settlements__lines__expense_account"
    )
    serializer_class = CustodySerializer
    # لا عمود فرع على العهدة: فرعها فرع الموظف المسلَّمة له.
    branch_field = "employee__branch"
    filter_backends = [SearchFilter]
    search_fields = ["purpose", "employee__full_name_ar", "employee__full_name_en", "employee__code"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("custody", "create"),
        "settle": ("custody", "post"),
        "close_shortfall": ("custody", "post"),
        "pay_payable": ("custody", "post"),
        "ledger": READ,
        "reverse_issue": ("custody", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        employee = self.request.query_params.get("employee")
        if employee:
            try:
                employee_id = int(employee)
            except (TypeError, ValueError):
                raise DRFValidationError({"employee": "قيمة الموظف غير صالحة."}) from None
            qs = qs.filter(employee_id=employee_id)
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "issue_date")
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        """صرف عهدة جديدة من الخزينة (مدين 1160 / دائن الخزينة)."""
        company = self.get_company()
        branch = branch_from_request(request)
        serializer = CustodyCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        treasury_account = data["treasury_account"]
        assert_treasury_in_branch(treasury_account, branch)
        custody = issue_custody(
            company=company,
            employee=data["employee"],
            amount=data["amount"],
            purpose=data["purpose"],
            treasury_account=treasury_account,
            ledger_account=data.get("ledger_account"),
            issue_date=data["issue_date"],
            created_by=request.user,
            branch=branch,
        )
        return Response(self.get_serializer(custody).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        """تسوية عهدة بسطور مصروفات موثقة و/أو مرتجع نقدي.

        body: {lines: [{expense_account, amount, receipt_ref}],
               returned_amount, treasury_account, settlement_date}
        """
        custody = self.get_object()
        branch = branch_from_request(request)
        serializer = CustodySettleSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        treasury_account = data.get("treasury_account")
        if treasury_account is not None:
            assert_treasury_in_branch(treasury_account, branch)
        settlement = settle_custody(
            custody,
            lines=[
                {
                    "expense_account": line["expense_account"],
                    "amount": line["amount"],
                    "receipt_ref": line.get("receipt_ref") or "",
                    # مركز تكلفة اختياري لكل سطر مصروف (16 ديسمبر).
                    "cost_center": line.get("cost_center"),
                }
                for line in data.get("lines") or []
            ],
            returned_amount=data.get("returned_amount") or "0",
            treasury_account=treasury_account,
            settlement_date=data.get("settlement_date"),
            created_by=request.user,
            branch=branch,
        )
        return Response(CustodySettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"], url_path="close-shortfall")
    def close_shortfall(self, request, pk=None):
        """إقفال عجز العهدة: تحميل المتبقي غير المسوّى على الموظف (ذمة مدينة).

        body: {amount?, reason, settlement_date?, receivable_account?}
        """
        custody = self.get_object()
        branch = branch_from_request(request)
        serializer = CustodyShortfallSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        settlement = close_custody_shortfall(
            custody,
            amount=data.get("amount"),
            reason=data["reason"],
            settlement_date=data.get("settlement_date"),
            receivable_account=data.get("receivable_account"),
            created_by=request.user,
            branch=branch,
        )
        return Response(CustodySettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=False, methods=["get"])
    def ledger(self, request):
        """كشف حساب العهدة لموظف: عهده ومصروفها ومرتجعها وعجزها ومستحقها ومسدَّده."""
        company = self.get_company()
        employee_id = request.query_params.get("employee")
        if not employee_id:
            raise DRFValidationError({"employee": "حدّد الموظف."})
        try:
            employee_id = int(employee_id)
        except (TypeError, ValueError):
            raise DRFValidationError({"employee": "قيمة الموظف غير صالحة."}) from None
        from hr.models import Employee

        employee = Employee.objects.filter(pk=employee_id, company=company).first()
        if employee is None:
            raise DRFValidationError({"employee": "الموظف غير موجود في هذه الشركة."})
        return Response(custody_ledger(company, employee, branch=self.get_active_branch()))

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_issue(self, request, pk=None):
        """عكس صرف عهدة لم تُسوَّ بعد (يبقى السجل REVERSED مربوطًا بالعكس)."""
        custody = self.get_object()
        # نطاق الفرع: العكس يردّ المبلغ إلى حساب خزينة الصرف نفسه.
        assert_treasury_in_branch(custody.treasury_account, branch_from_request(request))
        custody = reverse_issue(
            custody.pk,
            actor=request.user,
            reversal_date=_validated(CustodyReversalDateSerializer, request).get("reversal_date"),
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(custody).data)


class CustodySettlementViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CustodySettlement.objects.select_related("custody", "treasury_account", "company").prefetch_related(
        "lines"
    )
    serializer_class = CustodySettlementSerializer
    # التسوية تتبع فرع عهدتها، والعهدة تتبع فرع الموظف.
    branch_field = "custody__employee__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "pay_payable": ("custody", "post"),
        "reverse": ("custody", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"], url_path="pay-payable")
    def pay_payable(self, request, pk=None):
        """سداد مستحق الموظف من زيادة مصروفات العهدة (M-041).

        body: {treasury_account, amount?, payment_date?}
        """
        settlement = self.get_object()
        branch = branch_from_request(request)
        serializer = CustodyPayablePaymentSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        treasury_account = data["treasury_account"]
        assert_treasury_in_branch(treasury_account, branch)
        pay_employee_payable(
            settlement,
            treasury_account=treasury_account,
            amount=data.get("amount"),
            payment_date=data.get("payment_date"),
            created_by=request.user,
            branch=branch,
        )
        settlement.refresh_from_db()
        return Response(self.get_serializer(settlement).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسوية عهدة بقيد عكسي (تُستعاد العهدة كما كانت)."""
        settlement = self.get_object()
        # نطاق الفرع: عكس المرتجع النقدي يعيد المبلغ إلى حساب خزينة
        # التسوية، فلا يعكسه مستخدم فرع على حساب فرع آخر.
        assert_treasury_in_branch(settlement.treasury_account, branch_from_request(request))
        settlement = reverse_settlement(
            settlement.pk,
            actor=request.user,
            reversal_date=request.data.get("reversal_date"),
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(settlement).data)
