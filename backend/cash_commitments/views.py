"""واجهات الالتزامات النقدية المجدولة — permission_map لموديول cash_commitments."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from accounting.models import ChartOfAccount
from core.list_filters import filter_by_date_range, filter_by_status
from core.models import Currency
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    assert_treasury_in_branch,
    branch_from_request,
)
from treasury.models import TreasuryAccount

from .models import CashCommitment, CashCommitmentPayment
from .serializers import (
    CashCommitmentPaymentSerializer,
    CashCommitmentSerializer,
)
from .services import (
    cancel_commitment,
    create_commitment,
    monthly_planning,
    pay_commitment,
    reverse_payment,
)

READ = ("cash_commitments", "view")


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


class CashCommitmentViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = CashCommitment.objects.select_related("currency", "payable_account", "company").prefetch_related(
        "payments"
    )
    serializer_class = CashCommitmentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["title", "description", "payable_account__code", "payable_account__name_ar"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("cash_commitments", "create"),
        "pay": ("cash_commitments", "post"),
        "cancel": ("cash_commitments", "post"),
        "planning": READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        kind = self.request.query_params.get("type")
        if kind:
            qs = qs.filter(type=kind)
        qs = filter_by_status(qs, self.request)
        return filter_by_date_range(qs, self.request, "due_date")

    @_service_error
    def create(self, request, *args, **kwargs):
        """إنشاء التزام نقدي مجدول — بلا قيد (جدول تخطيط فقط).

        body: {type, title, description, amount, currency,
               exchange_rate, due_date, payable_account}
        """
        # التزام نقدي على مستوى الشركة (الموديل بلا حقل فرع): إنشاؤه من فرع
        # واحد يضيف سطورًا في خطة نقد الشركة كلها، فيحتاج نطاق الشركة.
        self.assert_company_wide_write("إنشاء التزام نقدي يخص الشركة كلها")
        company = self.get_company()
        currency = None
        try:
            currency = Currency.objects.get(pk=request.data.get("currency"))
        except (Currency.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "العملة غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payable_account = ChartOfAccount.objects.get(pk=request.data.get("payable_account"), company=company)
        except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الحساب المستحق غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        commitment = create_commitment(
            company=company,
            type=request.data.get("type") or CashCommitment.Type.OTHER,
            title=request.data.get("title") or "",
            description=request.data.get("description") or "",
            amount=request.data.get("amount"),
            currency=currency,
            exchange_rate=request.data.get("exchange_rate"),
            due_date=request.data.get("due_date"),
            payable_account=payable_account,
            created_by=request.user,
        )
        return Response(self.get_serializer(commitment).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء التزام لم يعد قائمًا — body: {reason}."""
        commitment = self.get_object()
        commitment = cancel_commitment(commitment, reason=request.data.get("reason") or "", user=request.user)
        return Response(self.get_serializer(commitment).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """دفعة (جزئية أو كاملة) من التزام — مدين المستحق / دائن الخزينة.

        body: {amount (بعملة الالتزام), treasury_account,
               payment_date, exchange_rate (لعملة أجنبية)}
        """
        commitment = self.get_object()
        company = self.get_company()
        try:
            treasury_account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(treasury_account, branch_from_request(request))
        payment = pay_commitment(
            commitment,
            amount=request.data.get("amount"),
            treasury_account=treasury_account,
            payment_date=request.data.get("payment_date"),
            exchange_rate=request.data.get("exchange_rate"),
            created_by=request.user,
            branch=branch_from_request(request),
        )
        return Response(CashCommitmentPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=False, methods=["get"])
    def planning(self, request):
        """تقرير التخطيط النقدي الشهري — ?year=2027 (افتراضيًا السنة الحالية)."""
        company = self.get_company()
        return Response(
            monthly_planning(company, year=request.query_params.get("year"), branch=branch_from_request(request))
        )


class CashCommitmentPaymentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CashCommitmentPayment.objects.select_related("commitment", "treasury_account", "company")
    serializer_class = CashCommitmentPaymentSerializer
    # الدفعة فرعُها فرعُ حساب الخزينة الذي دُفعت منه: قائمة وسجلًا
    # وعكسًا. كانت الواجهة شركةً فقط، فتقرأ قائمة الدفعات دفعات
    # فروع أخرى رغم أن حساب خزينتها محدّد بفرع.
    branch_field = "treasury_account__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("cash_commitments", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        commitment = self.request.query_params.get("commitment")
        if commitment:
            qs = qs.filter(commitment_id=commitment)
        qs = filter_by_status(qs, self.request)
        return filter_by_date_range(qs, self.request, "payment_date")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس دفعة التزام (حركة خزينة مقابلة تعيد المبلغ للخزينة)."""
        payment = self.get_object()
        # نطاق الفرع: العكس يعيد المبلغ إلى حساب خزينة الدفعة نفسها،
        # فلا يعكسه مستخدم فرع على حساب فرع آخر.
        assert_treasury_in_branch(payment.treasury_account, branch_from_request(request))
        payment = reverse_payment(payment.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(payment).data)
