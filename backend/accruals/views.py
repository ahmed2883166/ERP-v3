"""واجهات المصروفات المستحقة والمقدمة — permission_map لموديول accruals."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from accounting.models import ChartOfAccount
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, assert_treasury_in_branch, branch_from_request
from permissions.permissions import ModulePermission
from treasury.models import TreasuryAccount

from .models import Accrual, AccrualPayment, Amortization, Prepayment
from .serializers import (
    AccrualPaymentSerializer,
    AccrualSerializer,
    AmortizationSerializer,
    PrepaymentSerializer,
)
from .services import (
    accrual_installment_rows,
    amortize_prepayment,
    pay_accrual,
    record_accrual,
    record_prepayment,
    reverse_accrual,
    reverse_accrual_payment,
    reverse_amortization,
    reverse_prepayment,
    run_amortization,
    set_accrual_installments,
)

READ = ("accruals", "view")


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
        except TypeError as exc:
            raise DRFValidationError("بيانات الطلب غير صحيحة.") from exc

    return wrapper


def _require_branch(request):
    """فرع الحركة إلزامي: لا قيد مالي بلا فرع إلا قيد الشركة الواحد.

    مصدر الفرع هو المستخدم (الفرع النشط في الترويسة/الاستعلام أو فرعه)،
    ولا يُقبل None — وإلا خرج القيد بلا فرع فسقط من ميزان كل فرع ولم
    يظهر إلا في ميزان الشركة.
    """
    branch = branch_from_request(request)
    if branch is None:
        raise DRFValidationError({"branch": "اختر الفرع — كل حركة مالية تُسجَّل على فرع."})
    return branch


def _expense_account(request, company):
    try:
        return ChartOfAccount.objects.get(pk=request.data.get("expense_account"), company=company)
    except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
        return None


def _treasury_account(request, company, key="treasury_account"):
    try:
        return TreasuryAccount.objects.get(pk=request.data.get(key), company=company)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        return None


class AccrualViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Accrual.objects.select_related("expense_account", "company").prefetch_related(
        "payments", "installments__payment_allocations__payment"
    )
    serializer_class = AccrualSerializer
    filter_backends = [SearchFilter]
    search_fields = ["description", "expense_account__name_ar", "expense_account__code"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("accruals", "create"),
        "pay": ("accruals", "post"),
        "reverse": ("accruals", "reverse"),
        "installments": READ,  # POST يُفحص داخل الإجراء (create)
    }

    def get_queryset(self):
        # عزل الفرع في القائمة والتفاصيل: استحقاق فرع آخر لا يظهر
        # لمستخدم محدود بفرع (ولا يُدفع/يُعكس بالمعرّف).
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "record_date")
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        """تسجيل مصروف مستحق (مدين المصروف / دائن 2120)."""
        company = self.get_company()
        account = _expense_account(request, company)
        if account is None:
            return Response({"detail": "حساب المصروف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        accrual = record_accrual(
            company=company,
            expense_account=account,
            amount=request.data.get("amount"),
            description=request.data.get("description") or "",
            due_date=request.data.get("due_date"),
            record_date=request.data.get("record_date"),
            created_by=request.user,
            branch=_require_branch(request),
        )
        return Response(self.get_serializer(accrual).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """دفع (جزئي أو كامل) من الاستحقاق — مدين 2120 / دائن الخزينة."""
        accrual = self.get_object()
        company = self.get_company()
        treasury_account = _treasury_account(request, company)
        if treasury_account is None:
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الفرع: مستخدم محدود بفرع لا يدفع استحقاقًا من خزينة فرع
        # آخر ولو عرف رقم حسابها (نفس قاعدة الخزينة والعهد والنثريات).
        assert_treasury_in_branch(treasury_account, branch_from_request(request))
        payment = pay_accrual(
            accrual,
            treasury_account=treasury_account,
            amount=request.data.get("amount"),
            payment_date=request.data.get("payment_date"),
            created_by=request.user,
            branch=branch_from_request(request),
        )
        return Response(AccrualPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسجيل استحقاق بلا دفعات (عكس قيد التسجيل)."""
        accrual = self.get_object()
        accrual = reverse_accrual(
            accrual.pk,
            actor=request.user,
            reversal_date=request.data.get("reversal_date") or request.data.get("entry_date") or None,
        )
        return Response(self.get_serializer(accrual).data)

    @_service_error
    @action(detail=True, methods=["get", "post"], url_path="installments")
    def installments(self, request, pk=None):
        """جدول الأقساط: GET عرض، POST ضبط/استبدال (مجموعه = الإجمالي)."""
        accrual = self.get_object()
        if request.method == "POST":
            from permissions.services import user_has_permission

            if not user_has_permission(request.user, accrual.company, "accruals", "create"):
                return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
            set_accrual_installments(accrual, request.data.get("installments"), actor=request.user)
            accrual.refresh_from_db()
        return Response(
            {
                "accrual": accrual.pk,
                "amount": str(accrual.amount),
                "paid_amount": str(accrual.paid_amount),
                "remaining_balance": str(accrual.remaining_balance),
                "installments": accrual_installment_rows(accrual),
            },
            status=status.HTTP_201_CREATED if request.method == "POST" else status.HTTP_200_OK,
        )


class AccrualPaymentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AccrualPayment.objects.select_related("accrual", "treasury_account", "company")
    serializer_class = AccrualPaymentSerializer
    # الدفعة فرعُها فرعُ حساب الخزينة الذي صُرفت منه: قائمة وسجلًا
    # وعكسًا. بلا هذا النطاق كان محاسب فرع يقرأ دفعات فرع آخر
    # ويعكسها (وقد كانت الواجهة شركةً فقط).
    branch_field = "treasury_account__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("accruals", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس دفعة استحقاق (حركة خزينة مقابلة)."""
        payment = self.get_object()
        payment = reverse_accrual_payment(payment.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(payment).data)


class PrepaymentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Prepayment.objects.select_related("expense_account", "treasury_account", "company").prefetch_related(
        "amortizations"
    )
    serializer_class = PrepaymentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["description", "expense_account__name_ar", "expense_account__code"]
    http_method_names = ["get", "post", "head", "options"]
    # المقدم فرعُه فرعُ الخزينة التي صُرف منها: قراءةً وعكسًا واستهلاكًا.
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("accruals", "create"),
        "amortize": ("accruals", "post"),
        "schedule": READ,
        "reverse": ("accruals", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "record_date")
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        """تسجيل مصروف مقدم (مدين 1300 / دائن الخزينة)."""
        company = self.get_company()
        account = _expense_account(request, company)
        if account is None:
            return Response({"detail": "حساب المصروف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        treasury_account = _treasury_account(request, company)
        if treasury_account is None:
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الفرع: صرف المصروف المقدم من خزينة فرع آخر مرفوض لمستخدم
        # محدود بفرع.
        branch = _require_branch(request)
        assert_treasury_in_branch(treasury_account, branch)
        raw_start = request.data.get("start_month")
        if not raw_start:
            return Response(
                {"detail": "تاريخ بداية المصروف المقدم (start_month) مطلوب."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        start_month = self._parse_date(raw_start)
        if start_month is None:
            return Response(
                {"detail": "تاريخ بداية المصروف المقدم غير صحيح — أدخل التاريخ بصيغة YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        prep = record_prepayment(
            company=company,
            expense_account=account,
            total_amount=request.data.get("total_amount"),
            months=request.data.get("months"),
            start_month=start_month,
            description=request.data.get("description") or "",
            treasury_account=treasury_account,
            record_date=request.data.get("record_date"),
            created_by=request.user,
            branch=branch,
        )
        return Response(self.get_serializer(prep).data, status=status.HTTP_201_CREATED)

    @staticmethod
    def _parse_date(value):
        import datetime

        if not value:
            return None
        try:
            return datetime.date.fromisoformat(str(value)[:10])
        except ValueError:
            return None

    @_service_error
    @action(detail=True, methods=["post"])
    def amortize(self, request, pk=None):
        """استهلاك شهر واحد من المصروف المقدم."""
        prep = self.get_object()
        row = amortize_prepayment(
            prep,
            request.data.get("year"),
            request.data.get("month"),
            created_by=request.user,
            branch=branch_from_request(request),
        )
        return Response(AmortizationSerializer(row).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def schedule(self, request, pk=None):
        """جدول الاستهلاك شهرًا بشهر (المبلغ + هل استُهلك)."""
        prep = self.get_object()
        return Response(
            {
                "prepayment": prep.id,
                "total_amount": str(prep.total_amount),
                "months": prep.months,
                "months_amortized": prep.months_amortized,
                "remaining_balance": str(prep.remaining_balance),
                "schedule": prep.schedule(),
            }
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسجيل مصروف مقدم بلا أقساط (حركة خزينة مقابلة)."""
        prep = self.get_object()
        prep = reverse_prepayment(prep.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(prep).data)


class AmortizationViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Amortization.objects.select_related("prepayment", "company", "journal_entry")
    serializer_class = AmortizationSerializer
    # القسط فرعُه فرعُ خزينة مقدمه (عبر المصروف المقدم).
    branch_field = "prepayment__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("accruals", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس قسط استهلاك (عكس قيد القسط)."""
        row = self.get_object()
        row = reverse_amortization(
            row.pk,
            actor=request.user,
            reversal_date=request.data.get("reversal_date") or request.data.get("entry_date") or None,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(row).data)


class AmortizationRunView(APIView):
    """تشغيل استهلاك شهر لكل المصروفات المقدمة النشطة."""

    permission_classes = [ModulePermission]
    required_permission = ("accruals", "post")

    @_service_error
    def post(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "حدد الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        result = run_amortization(
            company,
            request.data.get("year"),
            request.data.get("month"),
            user=request.user,
            branch=branch_from_request(request),
        )
        return Response(result)
