"""واجهات المحاسبة: دليل الحسابات، القيود، ميزان المراجعة."""
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import Company
from core.permissions import CompanyScopedMixin, company_from_request

from .models import ChartOfAccount, JournalEntry
from .serializers import (
    ChartOfAccountSerializer,
    JournalCreateSerializer,
    JournalEntrySerializer,
)
from .services import post_journal, reverse_journal, trial_balance
from cost_centers.models import CostCenter


class ChartOfAccountViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ChartOfAccount.objects.select_related("parent")
    serializer_class = ChartOfAccountSerializer
    permission_map = {
        "list": ("accounting", "view"), "retrieve": ("accounting", "view"),
        "create": ("accounting", "create"),
        "update": ("accounting", "edit"), "partial_update": ("accounting", "edit"),
        "destroy": ("accounting", "delete"),
    }


class JournalEntryViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = JournalEntry.objects.select_related("company").prefetch_related("lines__account")
    serializer_class = JournalEntrySerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("accounting", "view"), "retrieve": ("accounting", "view"),
        "create": ("accounting", "post"),
        "reverse": ("accounting", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def create(self, request, *args, **kwargs):
        """قيد يدوي — يمر عبر post_journal (متوازن + فترة مفتوحة)."""
        serializer = JournalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        company = self.get_company()
        if company is None:
            try:
                company = Company.objects.get(pk=data["company"])
            except Company.DoesNotExist:
                return Response(
                    {"detail": "الشركة غير موجودة."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            entry = post_journal(
                company=company,
                entry_date=data["entry_date"],
                description=data.get("description") or "",
                lines=[
                    {
                        "account": ChartOfAccount.objects.get(
                            pk=line["account"], company=company
                        ),
                        "debit": line["debit"],
                        "credit": line["credit"],
                        "description": line.get("description") or "",
                        "cost_center": (
                            CostCenter.objects.get(
                                pk=line["cost_center"], company=company
                            )
                            if line.get("cost_center") else None
                        ),
                    }
                    for line in data["lines"]
                ],
                source_type=data.get("source_type") or "",
                source_id=data.get("source_id") or "",
                created_by=request.user,
            )
        except (ValueError, ChartOfAccount.DoesNotExist, CostCenter.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            JournalEntrySerializer(entry).data, status=status.HTTP_201_CREATED
        )

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس قيد مرحّل."""
        entry = self.get_object()
        try:
            new_entry = reverse_journal(entry, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(new_entry).data)


class TrialBalanceView(APIView):
    """ميزان المراجعة: GET ?company=<id>&date_from=&date_to="""

    required_permission = ("accounting", "view")

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            company_id = request.query_params.get("company")
            company = Company.objects.filter(pk=company_id).first() if company_id else None
        if company is None:
            return Response(
                {"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST
            )
        result = trial_balance(
            company,
            date_from=request.query_params.get("date_from"),
            date_to=request.query_params.get("date_to"),
        )
        return Response(result)
