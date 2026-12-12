"""واجهات العهد — كل ViewSet يعلن permission_map لموديول custody."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from accounting.models import ChartOfAccount
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, assert_treasury_in_branch, branch_from_request
from hr.models import Employee
from treasury.models import TreasuryAccount

from .models import Custody, CustodySettlement
from .serializers import CustodySerializer, CustodySettlementSerializer
from .services import issue_custody, reverse_issue, reverse_settlement, settle_custody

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
        try:
            employee = Employee.objects.get(pk=request.data.get("employee"), company=company)
        except (Employee.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الموظف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            treasury_account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(treasury_account, branch)
        custody = issue_custody(
            company=company,
            employee=employee,
            amount=request.data.get("amount"),
            purpose=request.data.get("purpose") or "",
            treasury_account=treasury_account,
            issue_date=request.data.get("issue_date"),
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
        company = self.get_company()
        branch = branch_from_request(request)
        lines = []
        for raw in request.data.get("lines") or []:
            try:
                account = ChartOfAccount.objects.get(pk=raw.get("expense_account"), company=company)
            except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب مصروف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            lines.append(
                {
                    "expense_account": account,
                    "amount": raw.get("amount"),
                    "receipt_ref": raw.get("receipt_ref") or "",
                }
            )
        treasury_account = None
        if request.data.get("returned_amount"):
            try:
                treasury_account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=company)
            except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب الخزينة للمرتجع غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            assert_treasury_in_branch(treasury_account, branch)
        settlement = settle_custody(
            custody,
            lines=lines,
            returned_amount=request.data.get("returned_amount") or "0",
            treasury_account=treasury_account,
            settlement_date=request.data.get("settlement_date"),
            created_by=request.user,
            branch=branch,
        )
        return Response(CustodySettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)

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
            reversal_date=request.data.get("reversal_date"),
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
        "reverse": ("custody", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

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
