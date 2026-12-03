"""واجهات التقارير التجارية (قراءة فقط)."""
import datetime

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import Company

# ملاحظة: ModulePermission كلاس افتراضي في REST_FRAMEWORK — يكفي تعريف
# permission_map على كل View لفرض (الموديول:الإجراء).

from . import services


def _get_company(request):
    company_id = request.query_params.get("company")
    if not company_id:
        return None, Response(
            {"detail": "حدد الشركة (company)."},
            status=status.HTTP_400_BAD_REQUEST)
    try:
        return Company.objects.get(pk=company_id), None
    except Company.DoesNotExist:
        return None, Response(
            {"detail": "الشركة غير موجودة."},
            status=status.HTTP_404_NOT_FOUND)


def _parse_date(value, default):
    if not value:
        return default
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


class _ReportView(APIView):
    permission_map = {"get": ("reports", "view")}

    def _period(self, request):
        date_from = _parse_date(
            request.query_params.get("date_from"),
            datetime.date.today().replace(day=1),
        )
        date_to = _parse_date(
            request.query_params.get("date_to"), datetime.date.today())
        if date_from is None or date_to is None:
            return None, None, Response(
                {"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."},
                status=status.HTTP_400_BAD_REQUEST)
        return date_from, date_to, None


class IncomeStatementView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        return Response(services.income_statement(company, date_from, date_to))


class BalanceSheetView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"),
                            datetime.date.today())
        if as_of is None:
            return Response(
                {"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."},
                status=status.HTTP_400_BAD_REQUEST)
        return Response(services.balance_sheet(company, as_of))


class ArAgingView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"),
                            datetime.date.today())
        if as_of is None:
            return Response(
                {"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."},
                status=status.HTTP_400_BAD_REQUEST)
        return Response(services.ar_aging(company, as_of))


class SalesByProductView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        return Response(services.sales_by_product(company, date_from, date_to))


class SalesByCustomerView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        return Response(services.sales_by_customer(company, date_from, date_to))


class SalesByPeriodView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        group = request.query_params.get("group", "month")
        if group not in ("day", "month"):
            return Response(
                {"detail": "group يجب أن تكون day أو month."},
                status=status.HTTP_400_BAD_REQUEST)
        return Response(
            services.sales_by_period(company, date_from, date_to, group=group))


class StockReportView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch_id = request.query_params.get("branch") or None
        return Response(services.stock_report(company, branch_id=branch_id))
