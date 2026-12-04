"""واجهات الموازنات: سطور الموازنة وتقرير مخطط مقابل فعلي."""
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from accounting.services import get_account
from core.models import FiscalYear
from core.permissions import CompanyScopedMixin, company_from_request

from .models import BudgetLine
from .serializers import BudgetLineSerializer
from .services import budget_vs_actual

READ = ("budgets", "view")
MANAGE = ("budgets", "manage")


class BudgetLineViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = BudgetLine.objects.select_related(
        "account", "fiscal_year").all()
    serializer_class = BudgetLineSerializer
    permission_map = {
        "list": READ, "retrieve": READ,
        "create": MANAGE, "update": MANAGE, "partial_update": MANAGE,
        "destroy": MANAGE, "save_grid": MANAGE,
    }

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    @action(detail=False, methods=["post"], url_path="save-grid")
    def save_grid(self, request):
        """حفظ شبكة موازنة دفعة واحدة:
        {fiscal_year, lines: [{account (كود أو معرّف), month, amount}]}.
        مبلغ صفر يحذف السطر إن وُجد.
        """
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        fy_id = request.data.get("fiscal_year")
        lines = request.data.get("lines") or []
        try:
            fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
        except (FiscalYear.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "السنة المالية غير موجودة."},
                            status=status.HTTP_400_BAD_REQUEST)
        saved = 0
        for raw in lines:
            month = raw.get("month")
            amount = raw.get("amount")
            if month is None or amount is None:
                continue
            try:
                month = int(month)
                from decimal import Decimal

                amount = Decimal(str(amount))
            except (TypeError, ValueError):
                continue
            if month < 1 or month > 12 or amount < 0:
                continue
            account = raw.get("account")
            if isinstance(account, str):
                try:
                    account = get_account(company, account)
                except ValueError:
                    continue
            else:
                from accounting.models import ChartOfAccount

                try:
                    account = ChartOfAccount.objects.get(
                        pk=account, company=company)
                except ChartOfAccount.DoesNotExist:
                    continue
            if amount == 0:
                BudgetLine.objects.filter(
                    company=company, fiscal_year=fiscal_year,
                    account=account, month=month).delete()
                continue
            BudgetLine.objects.update_or_create(
                company=company, fiscal_year=fiscal_year,
                account=account, month=month,
                defaults={"amount": amount})
            saved += 1
        return Response({"saved": saved})


class BudgetReportView(APIView):
    """تقرير موازنة مقابل فعلي — GET ?company=&fiscal_year=&month=."""

    required_permission = READ

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        fy_id = request.query_params.get("fiscal_year")
        month = request.query_params.get("month")
        try:
            fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
        except (FiscalYear.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "السنة المالية غير موجودة."},
                            status=status.HTTP_400_BAD_REQUEST)
        up_to_month = None
        if month:
            try:
                up_to_month = int(month)
                if up_to_month < 1 or up_to_month > 12:
                    raise ValueError
            except ValueError:
                return Response({"detail": "الشهر يجب أن يكون 1..12."},
                                status=status.HTTP_400_BAD_REQUEST)
        return Response(budget_vs_actual(company, fiscal_year, up_to_month))
