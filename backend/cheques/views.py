"""واجهات الشيكات — التسجيل بلا قيد، والتحصيل/الارتداد/الإلغاء
إجراءات صريحة من المحاسب؛ المشاهد يعرض فقط."""
import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import CompanyScopedMixin
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .serializers import ChequeSerializer
from .services import (
    bounce_cheque,
    cancel_cheque,
    clear_cheque,
    create_cheque,
    due_cheques,
    refresh_due_cheques,
)

READ = ("cheques", "view")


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


class ChequeViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Cheque.objects.select_related(
        "customer", "supplier", "treasury_account", "journal_entry",
        "reversal_entry", "company",
    )
    serializer_class = ChequeSerializer
    filter_backends = [SearchFilter]
    search_fields = [
        "cheque_number", "bank_name", "customer__name", "supplier__name",
        "related_invoice_number",
    ]
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {
        "list": READ, "retrieve": READ, "due": READ,
        "create": ("cheques", "create"),
        "partial_update": ("cheques", "edit"),
        "clear": ("cheques", "post"),
        "bounce": ("cheques", "reverse"),
        "cancel": ("cheques", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        company = self.get_company()
        if company is not None:
            refresh_due_cheques(company)
        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "due_date")
        partner = self.request.query_params.get("partner")
        if partner:
            qs = qs.filter(customer__name__icontains=partner) | qs.filter(
                supplier__name__icontains=partner)
        due = self.request.query_params.get("due")
        if due == "today":
            import datetime

            qs = qs.filter(due_date=datetime.date.today(),
                           status__in=(Cheque.Status.PENDING, Cheque.Status.DUE))
        elif due == "overdue":
            import datetime

            qs = qs.filter(due_date__lt=datetime.date.today(),
                           status__in=(Cheque.Status.PENDING, Cheque.Status.DUE))
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        data = request.data
        customer = supplier = account = None
        if data.get("customer"):
            try:
                customer = Customer.objects.get(pk=data["customer"], company=company)
            except (Customer.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "العميل غير موجود."},
                                status=status.HTTP_400_BAD_REQUEST)
        if data.get("supplier"):
            try:
                supplier = Supplier.objects.get(pk=data["supplier"], company=company)
            except (Supplier.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "المورّد غير موجود."},
                                status=status.HTTP_400_BAD_REQUEST)
        if data.get("treasury_account"):
            try:
                account = TreasuryAccount.objects.get(
                    pk=data["treasury_account"], company=company)
            except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب البنك غير موجود."},
                                status=status.HTTP_400_BAD_REQUEST)
        try:
            cheque = create_cheque(
                company=company, kind=data.get("kind"),
                cheque_number=data.get("cheque_number"),
                bank_name=data.get("bank_name"),
                amount=data.get("amount"),
                issue_date=data.get("issue_date"),
                due_date=data.get("due_date"),
                customer=customer, supplier=supplier,
                related_invoice_id=data.get("related_invoice_id") or None,
                related_invoice_number=data.get("related_invoice_number") or "",
                treasury_account=account,
                notes=data.get("notes") or "",
                created_by=request.user,
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(ChequeSerializer(cheque).data,
                        status=status.HTTP_201_CREATED)

    @_service_error
    def partial_update(self, request, *args, **kwargs):
        """تعديل بيانات شيك قبل تحصيله — لا يمسّ الحالة ولا المبالغ
        بعد التحصيل."""
        cheque = self.get_object()
        if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE):
            return Response(
                {"detail": "لا يمكن تعديل شيك بعد تحصيله أو ارتداده أو إلغائه."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        allowed = {"bank_name", "notes", "related_invoice_number",
                   "treasury_account"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        if "treasury_account" in data:
            if data["treasury_account"]:
                try:
                    account = TreasuryAccount.objects.get(
                        pk=data["treasury_account"], company=self.get_company())
                except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                    return Response({"detail": "حساب البنك غير موجود."},
                                    status=status.HTTP_400_BAD_REQUEST)
                if account.kind != TreasuryAccount.Kind.BANK:
                    return Response(
                        {"detail": "حساب البنك يجب أن يكون من نوع بنك."},
                        status=status.HTTP_400_BAD_REQUEST)
                cheque.treasury_account = account
            else:
                cheque.treasury_account = None
            data.pop("treasury_account")
        for field in ("bank_name", "notes", "related_invoice_number"):
            if field in data:
                setattr(cheque, field, data[field])
        cheque.save()
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def clear(self, request, pk=None):
        cheque = self.get_object()
        account = None
        if request.data.get("treasury_account"):
            try:
                account = TreasuryAccount.objects.get(
                    pk=request.data["treasury_account"],
                    company=self.get_company())
            except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب البنك غير موجود."},
                                status=status.HTTP_400_BAD_REQUEST)
        cheque = clear_cheque(
            cheque, user=request.user, treasury_account=account,
            clear_date=request.data.get("clear_date") or None,
            allocations=request.data.get("allocations"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def bounce(self, request, pk=None):
        cheque = self.get_object()
        cheque = bounce_cheque(cheque, user=request.user)
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        cheque = self.get_object()
        cheque = cancel_cheque(cheque, user=request.user)
        return Response(ChequeSerializer(cheque).data)

    @action(detail=False, methods=["get"])
    def due(self, request):
        company = self.get_company()
        if company is None:
            return Response({"due_today": [], "overdue": [], "due_soon": []})
        groups = due_cheques(company)
        return Response({
            key: ChequeSerializer(qs, many=True).data
            for key, qs in groups.items()
        })
