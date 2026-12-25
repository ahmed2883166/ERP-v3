"""واجهات صندوق النثريات — كل ViewSet يعلن permission_map لموديول petty_cash."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import DecimalField, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce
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

from .models import (
    PettyCashCount,
    PettyCashCustodianHandover,
    PettyCashExpense,
    PettyCashFund,
    PettyCashSettlement,
)
from .serializers import (
    PettyCashCountSerializer,
    PettyCashCustodianHandoverSerializer,
    PettyCashExpenseSerializer,
    PettyCashFundCreateSerializer,
    PettyCashFundSerializer,
    PettyCashSettlementSerializer,
)
from .services import (
    cancel_fund_funding,
    add_expense,
    close_fund,
    count_fund,
    handover_fund,
    petty_cash_ledger_summary,
    reverse_expense,
    reverse_settlement,
    settle_fund,
)

READ = ("petty_cash", "view")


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


def _int_param(value, label="المعرّف"):
    """معرّف رقمي من الـquery string — نص غير رقمي كان يرمي ValueError → 500."""
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DRFValidationError({label: "قيمة غير صالحة."}) from None


def _get_employee(company, pk):
    try:
        return Employee.objects.get(pk=pk, company=company)
    except (Employee.DoesNotExist, TypeError, ValueError):
        return None


def _get_treasury(company, pk):
    try:
        return TreasuryAccount.objects.get(pk=pk, company=company)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        return None


class PettyCashFundViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = PettyCashFund.objects.select_related(
        "custodian", "funding_treasury_account", "company", "branch"
    ).prefetch_related("expenses__expense_account", "settlements", "counts", "handovers")
    serializer_class = PettyCashFundSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "code", "custodian__full_name_ar", "custodian__full_name_en", "custodian__code"]
    http_method_names = ["get", "post", "head", "options"]
    # فرع الصندوق محفوظ عليه من إنشائه (لا يُشتقّ من حساب التمويل في كل قراءة).
    branch_field = "branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("petty_cash", "create"),
        "expense": ("petty_cash", "post"),
        "settle": ("petty_cash", "post"),
        "count": ("petty_cash", "post"),
        "handover": ("petty_cash", "post"),
        "close": ("petty_cash", "post"),
        "cancel_funding": ("petty_cash", "post"),
        "summary": READ,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        # تجميع الرصيد في نفس الاستعلام بدل ثلاث تجميعات لكل صندوق (N+1).
        qs = qs.annotate(
            _replenished_total=Coalesce(
                Subquery(
                    PettyCashSettlement.objects.filter(fund=OuterRef("pk"), status=PettyCashSettlement.Status.POSTED)
                    .values("fund")
                    .annotate(total=Sum("replenishment_amount"))
                    .values("total")[:1]
                ),
                0,
                output_field=DecimalField(max_digits=15, decimal_places=2),
            ),
            _spent_total=Coalesce(
                Subquery(
                    PettyCashExpense.objects.filter(fund=OuterRef("pk"), status=PettyCashExpense.Status.POSTED)
                    .values("fund")
                    .annotate(total=Sum("amount"))
                    .values("total")[:1]
                ),
                0,
                output_field=DecimalField(max_digits=15, decimal_places=2),
            ),
            _adjustments_total=Coalesce(
                Subquery(
                    PettyCashCount.objects.filter(fund=OuterRef("pk"))
                    .values("fund")
                    .annotate(total=Sum("difference"))
                    .values("total")[:1]
                ),
                0,
                output_field=DecimalField(max_digits=15, decimal_places=2),
            ),
            # فروق التسليم بين الأمناء (عجز/زيادة) جزء من الرصيد مثل فروق
            # الجرد: تجميع الجرد وحده كان يعرض في القائمة رصيدًا أكبر من
            # النقد الموجود بعد تسليم فيه عجز (5,000 بدل 4,800) — M-082.
            _handovers_total=Coalesce(
                Subquery(
                    PettyCashCustodianHandover.objects.filter(fund=OuterRef("pk"))
                    .values("fund")
                    .annotate(total=Sum("difference"))
                    .values("total")[:1]
                ),
                0,
                output_field=DecimalField(max_digits=15, decimal_places=2),
            ),
        )
        custodian = self.request.query_params.get("custodian")
        if custodian:
            qs = qs.filter(custodian_id=_int_param(custodian, "custodian"))
        return filter_by_status(qs, self.request)

    @_service_error
    def create(self, request, *args, **kwargs):
        """إنشاء صندوق نثريات وتمويله الأولي من الخزينة — عبر مسلسل الإنشاء.

        القراءة المباشرة من request.data كانت تتجاوز تحقق الحقول: حقل مجهول
        يمرّ صامتًا، ونص في خانة مبلغ يصل إلى الخدمة. المسلسل يفحص الأنواع
        والحقول المطلوبة ويرفض ما لا يعرفه، ثم تستلم الخدمة قيمًا نظيفة.
        """
        serializer = PettyCashFundCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        fund = serializer.save()
        return Response(PettyCashFundSerializer(fund).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def expense(self, request, pk=None):
        """مصروف من الصندوق (مدين المصروف / دائن 1020) — يُرفض إن تجاوز الرصيد.

        body: {expense_account, amount, description, receipt_ref, expense_date}
        """
        fund = self.get_object()
        company = self.get_company()
        branch = branch_from_request(request)
        try:
            account = ChartOfAccount.objects.get(pk=request.data.get("expense_account"), company=company)
        except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب مصروف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        # مركز التكلفة اختياري (16 ديسمبر): يُمرَّر لقيد المصروف، ومقيّد بشركة
        # الطلب — مركز من شركة أخرى يُرفض بلا كشف وجوده.
        cost_center = None
        raw_cost_center = request.data.get("cost_center")
        if raw_cost_center not in (None, ""):
            from cost_centers.models import CostCenter

            cost_center = CostCenter.objects.filter(pk=raw_cost_center, company=company).first()
            if cost_center is None:
                return Response({"detail": "مركز تكلفة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        expense = add_expense(
            fund,
            expense_account=account,
            amount=request.data.get("amount"),
            description=request.data.get("description") or "",
            receipt_ref=request.data.get("receipt_ref") or "",
            expense_date=request.data.get("expense_date"),
            created_by=request.user,
            branch=branch,
            cost_center=cost_center,
        )
        return Response(PettyCashExpenseSerializer(expense).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        """تسوية الصندوق — إعادة تعبئة من الخزينة إلى المبلغ المعتمد.

        body: {replenishment_amount (اختياري = ما يلزم), treasury_account,
               settlement_date}
        """
        fund = self.get_object()
        company = self.get_company()
        branch = branch_from_request(request)
        treasury_account = _get_treasury(company, request.data.get("treasury_account"))
        if treasury_account is None:
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(treasury_account, branch)
        settlement = settle_fund(
            fund,
            replenishment_amount=request.data.get("replenishment_amount"),
            treasury_account=treasury_account,
            settlement_date=request.data.get("settlement_date"),
            created_by=request.user,
            branch=branch,
        )
        return Response(PettyCashSettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def count(self, request, pk=None):
        """جرد الصندوق — عدّ فعلي مقابل المتوقع، والفرق يُرحَّل.

        body: {counted_amount, count_date, notes}
        """
        fund = self.get_object()
        branch = branch_from_request(request)
        count = count_fund(
            fund,
            counted_amount=request.data.get("counted_amount"),
            count_date=request.data.get("count_date"),
            notes=request.data.get("notes") or "",
            created_by=request.user,
            branch=branch,
        )
        return Response(PettyCashCountSerializer(count).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def handover(self, request, pk=None):
        """تسليم الصندوق لأمين جديد مع عدّ النقد لحظة التسليم.

        body: {to_employee, counted_amount, handover_date, notes}
        """
        fund = self.get_object()
        company = self.get_company()
        branch = branch_from_request(request)
        to_employee = _get_employee(company, request.data.get("to_employee"))
        if to_employee is None:
            return Response({"detail": "الأمين الجديد غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        record = handover_fund(
            fund,
            to_employee=to_employee,
            counted_amount=request.data.get("counted_amount"),
            handover_date=request.data.get("handover_date"),
            notes=request.data.get("notes") or "",
            created_by=request.user,
            branch=branch,
        )
        return Response(PettyCashCustodianHandoverSerializer(record).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """ملخص الصناديق مقابل حساب 1020 في الدليل (بند ٢٢٨)."""
        return Response(petty_cash_ledger_summary(self.get_company()))

    @_service_error
    @action(detail=True, methods=["post"], url_path="cancel-funding")
    def cancel_funding(self, request, pk=None):
        """إلغاء تمويل صندوق أُنشئ بالخطأ: عكس حركة التمويل وقيدها ووسم الصندوق ملغى."""
        fund = cancel_fund_funding(self.get_object(), created_by=request.user, branch=branch_from_request(request))
        fund.refresh_from_db()
        return Response(PettyCashFundSerializer(fund).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """إغلاق الصندوق — ردّ المتبقي للخزينة أولًا.

        body: {treasury_account} (مطلوب إن كان للصندوق رصيد متبقٍ)
        """
        fund = self.get_object()
        company = self.get_company()
        branch = branch_from_request(request)
        treasury_account = None
        if request.data.get("treasury_account"):
            treasury_account = _get_treasury(company, request.data.get("treasury_account"))
            if treasury_account is None:
                return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            assert_treasury_in_branch(treasury_account, branch)
        fund = close_fund(fund, treasury_account=treasury_account, created_by=request.user, branch=branch)
        return Response(self.get_serializer(fund).data)


class PettyCashExpenseViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = PettyCashExpense.objects.select_related("fund", "expense_account", "company")
    serializer_class = PettyCashExpenseSerializer
    filter_backends = [SearchFilter]
    search_fields = ["description", "receipt_ref", "fund__name", "fund__code"]
    # المصروف يتبع فرع صندوقه.
    branch_field = "fund__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("petty_cash", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        fund = self.request.query_params.get("fund")
        if fund:
            qs = qs.filter(fund_id=_int_param(fund, "fund"))
        qs = filter_by_status(qs, self.request)
        return filter_by_date_range(qs, self.request, "expense_date")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس مصروف صندوق بقيد عكسي."""
        expense = self.get_object()
        expense = reverse_expense(
            expense.pk,
            actor=request.user,
            branch=branch_from_request(request),
            entry_date=request.data.get("entry_date") or None,
        )
        return Response(self.get_serializer(expense).data)


class PettyCashSettlementViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = PettyCashSettlement.objects.select_related("fund", "treasury_account", "company")
    serializer_class = PettyCashSettlementSerializer
    # التسوية تتبع فرع صندوقها.
    branch_field = "fund__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("petty_cash", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        fund = self.request.query_params.get("fund")
        if fund:
            qs = qs.filter(fund_id=_int_param(fund, "fund"))
        qs = filter_by_status(qs, self.request)
        return filter_by_date_range(qs, self.request, "settlement_date")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسوية صندوق (حركة خزينة مقابلة تعيد المبلغ للخزينة)."""
        settlement = self.get_object()
        # نطاق الفرع: العكس يعيد المبلغ إلى حساب خزينة التسوية نفسها.
        assert_treasury_in_branch(settlement.treasury_account, branch_from_request(request))
        settlement = reverse_settlement(settlement.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(settlement).data)


class PettyCashCountViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = PettyCashCount.objects.select_related("fund", "company")
    serializer_class = PettyCashCountSerializer
    # الجرد يتبع فرع صندوقه.
    branch_field = "fund__branch"
    permission_map = {"list": READ, "retrieve": READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        fund = self.request.query_params.get("fund")
        if fund:
            qs = qs.filter(fund_id=_int_param(fund, "fund"))
        return filter_by_date_range(qs, self.request, "count_date")


class PettyCashCustodianHandoverViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = PettyCashCustodianHandover.objects.select_related("fund", "from_employee", "to_employee", "company")
    serializer_class = PettyCashCustodianHandoverSerializer
    # التسليم يتبع فرع صندوقه.
    branch_field = "fund__branch"
    permission_map = {"list": READ, "retrieve": READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        fund = self.request.query_params.get("fund")
        if fund:
            qs = qs.filter(fund_id=_int_param(fund, "fund"))
        return filter_by_date_range(qs, self.request, "handover_date")
