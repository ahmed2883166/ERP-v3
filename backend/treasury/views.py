"""واجهات الخزينة: الحسابات والحركات (الحركة ترحّل قيدًا)."""

from decimal import Decimal

from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.decorators import action
from rest_framework.response import Response

from accounting.models import ChartOfAccount
from audit.services import log_action
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin

from .models import TreasuryAccount, TreasuryTransaction, TreasuryTransfer
from .serializers import TreasuryAccountSerializer, TreasuryTransactionSerializer, TreasuryTransferSerializer
from .services import (
    TreasuryLinkError,
    post_treasury_opening,
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
    treasury_reconciliation,
    weekly_negative_treasury_report,
    validate_treasury_account_links,
)


class TreasuryAccountViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = TreasuryAccount.objects.select_related("account", "company")
    serializer_class = TreasuryAccountSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "create"),
        "update": ("treasury", "edit"),
        "partial_update": ("treasury", "edit"),
        "destroy": ("treasury", "delete"),
        "reconciliation": ("treasury", "view"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @action(detail=False, methods=["get"])
    def reconciliation(self, request):
        """مطابقة أرصدة الخزينة مع الدليل — الفرق يُبلَّغ ولا يُخفى."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(treasury_reconciliation(company))

    def perform_create(self, serializer):
        # الرصيد الحالي يبدأ من الافتتاحي؛ والفرع من النشط (أو فرع
        # المستخدم) — حساب بلا فرع مرفوض برسالة واضحة.
        opening = serializer.validated_data.get("opening_balance") or Decimal("0")
        company = self.get_company()
        branch = serializer.validated_data.get("branch") or self.get_branch_for_create()
        if branch is None:
            raise ValidationError({"branch": "اختر الفرع لحساب الخزينة."})
        if company is not None:
            try:
                validate_treasury_account_links(
                    company=company,
                    kind=serializer.validated_data.get("kind", TreasuryAccount.Kind.CASH),
                    account=serializer.validated_data.get("account"),
                    branch=branch,
                )
            except TreasuryLinkError as exc:
                raise ValidationError({exc.field: str(exc)}) from exc
        from django.db import transaction

        with transaction.atomic():
            if company is not None and "company" in serializer.fields:
                account = serializer.save(company=company, current_balance=opening, branch=branch)
            else:
                account = serializer.save(current_balance=opening, branch=branch)
            try:
                post_treasury_opening(
                    account,
                    user=self.request.user,
                    entry_date=self.request.data.get("opening_date") or None,
                )
            except ValueError as exc:
                raise ValidationError({"opening_balance": str(exc)}) from exc


class TreasuryTransactionViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = TreasuryTransaction.objects.select_related("treasury_account", "counterpart_account", "journal_entry")
    serializer_class = TreasuryTransactionSerializer
    branch_field = "treasury_account__branch"
    filter_backends = [SearchFilter]
    search_fields = [
        "description",
        "treasury_account__name",
        "counterpart_account__name_ar",
    ]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
        "negative_weekly": ("treasury", "view"),
    }

    @action(detail=False, methods=["get"], url_path="negative-weekly")
    def negative_weekly(self, request):
        """تقرير أسبوعي بالحركات السالبة المؤكدة ومن أكّدها."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(weekly_negative_treasury_report(company))

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        # المعاملات ليس لها حقل status — النوع kind (قبض/صرف) يُفلتر عبر ?status=.
        qs = filter_by_status(qs, self.request, "kind")
        qs = filter_by_date_range(qs, self.request, "transaction_date")
        return qs

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        data = request.data
        try:
            account = TreasuryAccount.objects.get(pk=data.get("treasury_account"), company=company)
        except (TreasuryAccount.DoesNotExist, ValueError, TypeError):
            return Response(
                {"detail": "حساب الخزينة غير موجود."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # نطاق الفرع: مستخدم محدود بفرع (نشط/افتراضي) لا يرحّل قبضًا
        # أو صرفًا على حساب فرع آخر ولو عرف رقمه. الحساب بلا فرع
        # (قديم) يبقى متاحًا كظهوره في قوائم كل الفروع.
        active_branch = self.get_active_branch()
        if active_branch is not None and account.branch_id is not None and account.branch_id != active_branch.pk:
            return Response(
                {"detail": "حساب الخزينة تابع لفرع آخر خارج نطاقك."},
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
        log_action(
            user=request.user,
            company=company,
            action="post",
            resource_type="treasury_transaction",
            object_id=txn.pk,
            label=f"{account.name} — {txn.get_kind_display()}",
            details={"amount": str(txn.amount)},
        )
        return Response(TreasuryTransactionSerializer(txn).data, status=status.HTTP_201_CREATED)


class TreasuryTransferViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """تحويلات بين حسابات الخزينة: إنشاء يرحّل قيدًا، وعكس صريح."""

    queryset = TreasuryTransfer.objects.select_related("from_account", "to_account", "journal_entry")
    serializer_class = TreasuryTransferSerializer
    branch_field = "from_account__branch"
    filter_backends = [SearchFilter]
    search_fields = ["description", "from_account__name", "to_account__name"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
        "reverse": ("treasury", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request, "status")
        qs = filter_by_date_range(qs, self.request, "transfer_date")
        return qs

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        data = request.data
        accounts = {}
        active_branch = self.get_active_branch()
        for field in ("from_account", "to_account"):
            try:
                account = TreasuryAccount.objects.get(pk=data.get(field), company=company)
                if (
                    active_branch is not None
                    and account.branch_id is not None
                    and account.branch_id != active_branch.pk
                ):
                    return Response(
                        {"detail": "حساب الخزينة تابع لفرع آخر خارج نطاقك."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                accounts[field] = account
            except (TreasuryAccount.DoesNotExist, ValueError, TypeError):
                return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            transfer = post_treasury_transfer(
                company=company,
                from_account=accounts["from_account"],
                to_account=accounts["to_account"],
                amount=data.get("amount"),
                transfer_date=data.get("transfer_date"),
                description=data.get("description") or "",
                created_by=request.user,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_action(
            user=request.user,
            company=company,
            action="post",
            resource_type="treasury_transfer",
            object_id=transfer.pk,
            label=f"{transfer.from_account.name} ← {transfer.to_account.name}",
            details={"amount": str(transfer.amount)},
        )
        return Response(TreasuryTransferSerializer(transfer).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        transfer = self.get_object()
        try:
            transfer = reverse_treasury_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_action(
            user=request.user,
            company=transfer.company,
            action="reverse",
            resource_type="treasury_transfer",
            object_id=transfer.pk,
            label=f"{transfer.from_account.name} ← {transfer.to_account.name}",
            details={"amount": str(transfer.amount)},
        )
        return Response(TreasuryTransferSerializer(transfer).data)
