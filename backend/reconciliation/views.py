"""واجهات مطابقة البنك — المحاسب يطابَق ويكمل؛ المشاهد يعرض فقط."""
import functools
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from accounting.models import JournalEntry
from core.permissions import CompanyScopedMixin
from treasury.models import TreasuryAccount

from .models import BankReconciliation, StatementLine
from .serializers import (
    BankReconciliationDetailSerializer,
    BankReconciliationSerializer,
    StatementLineSerializer,
)
from .services import (
    _summary_for_api,
    add_statement_line,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    delete_statement_line,
    match_statement_line,
    reopen_reconciliation,
    unmatch_statement_line,
)

READ = ("reconciliation", "view")


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else str(exc)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc
    return wrapper


class BankReconciliationViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = BankReconciliation.objects.select_related(
        "treasury_account", "company", "completed_by", "created_by",
    )
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    permission_map = {
        "list": READ, "retrieve": READ,
        "create": ("reconciliation", "create"),
        "partial_update": ("reconciliation", "edit"),
        "destroy": ("reconciliation", "delete"),
        "add_statement_line": ("reconciliation", "edit"),
        "delete_statement_line": ("reconciliation", "edit"),
        "match": ("reconciliation", "edit"),
        "unmatch": ("reconciliation", "edit"),
        "complete": ("reconciliation", "post"),
        "reopen": ("reconciliation", "post"),
    }

    def get_serializer_class(self):
        if self.action == "retrieve":
            return BankReconciliationDetailSerializer
        return BankReconciliationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        account = self.request.query_params.get("treasury_account")
        if account:
            qs = qs.filter(treasury_account_id=account)
        year = self.request.query_params.get("year")
        if year:
            qs = qs.filter(year=year)
        month = self.request.query_params.get("month")
        if month:
            qs = qs.filter(month=month)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        try:
            account = TreasuryAccount.objects.get(
                pk=request.data.get("treasury_account"), company=company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            recon = create_reconciliation(
                company=company, treasury_account=account,
                year=int(request.data.get("year") or 0),
                month=int(request.data.get("month") or 0),
                statement_balance=request.data.get("statement_balance"),
                created_by=request.user,
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(BankReconciliationSerializer(recon).data,
                        status=status.HTTP_201_CREATED)

    @_service_error
    def partial_update(self, request, *args, **kwargs):
        """تعديل رصيد كشف البنك — مسودة فقط."""
        recon = self.get_object()
        if recon.status != BankReconciliation.Status.DRAFT:
            return Response(
                {"detail": "المطابقة مكتملة ومقفلة — أعد فتحها أولًا للتعديل."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        balance = request.data.get("statement_balance")
        if balance is None:
            return Response({"detail": "أدخل رصيد كشف البنك."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            recon.statement_balance = Decimal(str(balance))
            recon.full_clean(exclude=["treasury_account", "company"])
            recon.save(update_fields=["statement_balance"])
        except (DjangoValidationError, ValueError, InvalidOperation) as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(BankReconciliationSerializer(recon).data)

    @_service_error
    def destroy(self, request, *args, **kwargs):
        recon = self.get_object()
        if recon.status != BankReconciliation.Status.DRAFT:
            return Response(
                {"detail": "لا يمكن حذف مطابقة مكتملة — أعد فتحها أولًا."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @_service_error
    @action(detail=True, methods=["post"], url_path="statement-lines")
    def add_statement_line(self, request, pk=None):
        recon = self.get_object()
        line = add_statement_line(
            recon=recon,
            line_date=request.data.get("line_date"),
            description=request.data.get("description") or "",
            amount=request.data.get("amount"),
            user=request.user,
        )
        return Response(StatementLineSerializer(line).data,
                        status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["delete"],
            url_path=r"statement-lines/(?P<line_id>[^/.]+)")
    def delete_statement_line(self, request, pk=None, line_id=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=line_id)
        except (StatementLine.DoesNotExist, ValueError):
            return Response({"detail": "بند الكشف غير موجود."},
                            status=status.HTTP_404_NOT_FOUND)
        delete_statement_line(recon=recon, line=line)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @_service_error
    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(
                pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            entry = JournalEntry.objects.get(
                pk=request.data.get("journal_entry"))
        except (JournalEntry.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "القيد الدفتري غير موجود."},
                            status=status.HTTP_400_BAD_REQUEST)
        line = match_statement_line(
            recon=recon, line=line, journal_entry=entry, user=request.user)
        return Response(StatementLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def unmatch(self, request, pk=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(
                pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."},
                            status=status.HTTP_400_BAD_REQUEST)
        line = unmatch_statement_line(recon=recon, line=line)
        return Response(StatementLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        recon = self.get_object()
        recon = complete_reconciliation(recon, user=request.user)
        summary = compute_summary(recon)
        return Response({
            "detail": "اكتملت المطابقة بفرق صفر.",
            "reconciliation": BankReconciliationSerializer(recon).data,
            "summary": _summary_for_api(summary),
        })

    @_service_error
    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        recon = self.get_object()
        recon = reopen_reconciliation(recon, user=request.user)
        return Response({
            "detail": "أُعيد فتح المطابقة.",
            "reconciliation": BankReconciliationSerializer(recon).data,
        })
