"""واجهات الخزينة: الحسابات والحركات (الحركة ترحّل قيدًا)."""
from decimal import Decimal

from rest_framework import status, viewsets
from rest_framework.response import Response

from accounting.models import ChartOfAccount
from core.permissions import CompanyScopedMixin

from .models import TreasuryAccount, TreasuryTransaction
from .serializers import TreasuryAccountSerializer, TreasuryTransactionSerializer
from .services import post_treasury_transaction


class TreasuryAccountViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = TreasuryAccount.objects.select_related("account", "company")
    serializer_class = TreasuryAccountSerializer
    permission_map = {
        "list": ("treasury", "view"), "retrieve": ("treasury", "view"),
        "create": ("treasury", "create"),
        "update": ("treasury", "edit"), "partial_update": ("treasury", "edit"),
        "destroy": ("treasury", "delete"),
    }

    def perform_create(self, serializer):
        # الرصيد الحالي يبدأ من الافتتاحي.
        opening = serializer.validated_data.get("opening_balance") or Decimal("0")
        company = self.get_company()
        if company is not None and "company" in serializer.fields:
            serializer.save(company=company, current_balance=opening)
        else:
            serializer.save(current_balance=opening)


class TreasuryTransactionViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = TreasuryTransaction.objects.select_related(
        "treasury_account", "counterpart_account", "journal_entry"
    )
    serializer_class = TreasuryTransactionSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"), "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
    }

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        data = request.data
        try:
            account = TreasuryAccount.objects.get(
                pk=data.get("treasury_account"), company=company
            )
        except TreasuryAccount.DoesNotExist:
            return Response(
                {"detail": "حساب الخزينة غير موجود."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        counterpart = None
        counterpart_id = data.get("counterpart_account")
        if counterpart_id:
            try:
                counterpart = ChartOfAccount.objects.get(pk=counterpart_id, company=company)
            except (ChartOfAccount.DoesNotExist, ValueError):
                return Response(
                    {"detail": "الحساب المقابل غير موجود."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            txn = post_treasury_transaction(
                company=company,
                treasury_account=account,
                kind=data.get("kind"),
                amount=data.get("amount"),
                transaction_date=data.get("transaction_date"),
                description=data.get("description") or "",
                counterpart_account=counterpart,
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            TreasuryTransactionSerializer(txn).data, status=status.HTTP_201_CREATED
        )
