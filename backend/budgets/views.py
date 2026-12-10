"""واجهات الموازنات: سطور الموازنة وتقرير مخطط مقابل فعلي."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from accounting.services import get_account
from core.models import FiscalYear
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin, company_from_request

from .models import MAX_BUDGET_AMOUNT, BudgetLine
from .serializers import BudgetLineSerializer
from .services import budget_vs_actual

READ = ("budgets", "view")
MANAGE = ("budgets", "manage")


class BudgetLineViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سطور الموازنة إعداد للشركة كلها (بلا حقل فرع) — الكتابة بصلاحية كل الفروع."""

    settings_action = "تعديل الموازنات"
    queryset = BudgetLine.objects.select_related("account", "fiscal_year").all()
    serializer_class = BudgetLineSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "save_grid": MANAGE,
    }

    def perform_create(self, serializer):
        self.assert_company_wide_write("تعديل الموازنات")
        serializer.save(company=self.get_company())

    @action(detail=False, methods=["post"], url_path="save-grid")
    def save_grid(self, request):
        """حفظ شبكة موازنة دفعة واحدة:
        {fiscal_year, lines: [{account (كود أو معرّف), month, amount}]}.
        مبلغ صفر يحذف السطر إن وُجد.
        """
        # حفظ شبكة الموازنة يكتب موازنة الشركة كلها (بلا حقل فرع) —
        # نفس حارس تعديل الموازنات، لا تكفيه budgets:manage وحدها.
        self.assert_company_wide_write("تعديل الموازنات")
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        fy_id = request.data.get("fiscal_year")
        lines = request.data.get("lines")
        if lines is None:
            lines = []
        if not isinstance(lines, list):
            return Response({"detail": "صفوف الموازنة يجب أن تكون قائمة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
        except (FiscalYear.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "السنة المالية غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        # تحقق كامل من كل الصفوف قبل أي كتابة: صف واحد غير صحيح
        # يرفض الدفعة كلها، فلا حفظ جزئي ولا حذف جزئي.
        from accounting.models import ChartOfAccount

        errors = []
        parsed = []
        seen = set()
        for index, raw in enumerate(lines, start=1):
            if not isinstance(raw, dict):
                errors.append(f"الصف {index}: بيانات الصف غير صحيحة.")
                continue
            month = raw.get("month")
            amount = raw.get("amount")
            account_ref = raw.get("account")
            if month is None or amount is None or account_ref is None or account_ref == "":
                errors.append(f"الصف {index}: الحساب والشهر والمبلغ مطلوبة.")
                continue
            if isinstance(month, bool) or isinstance(amount, bool):
                errors.append(f"الصف {index}: الشهر والمبلغ يجب أن يكونا رقمين.")
                continue
            try:
                if isinstance(month, float) and not month.is_integer():
                    raise ValueError
                month = int(str(month).strip())
                amount = Decimal(str(amount))
            except (TypeError, ValueError, InvalidOperation):
                errors.append(f"الصف {index}: الشهر أو المبلغ غير صحيح.")
                continue
            if month < 1 or month > 12:
                errors.append(f"الصف {index}: الشهر يجب أن يكون 1..12.")
                continue
            if not amount.is_finite() or amount < 0:
                errors.append(f"الصف {index}: المبلغ يجب أن يكون صفرًا أو أكبر.")
                continue
            if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) or amount > MAX_BUDGET_AMOUNT:
                errors.append(f"الصف {index}: المبلغ غير صحيح.")
                continue
            if isinstance(account_ref, str):
                try:
                    account = get_account(company, account_ref)
                except ValueError:
                    errors.append(f"الصف {index}: الحساب غير موجود في هذه الشركة.")
                    continue
            else:
                try:
                    account = ChartOfAccount.objects.get(pk=account_ref, company=company)
                except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
                    errors.append(f"الصف {index}: الحساب غير موجود في هذه الشركة.")
                    continue
            key = (account.pk, month)
            if key in seen:
                errors.append(f"الصف {index}: صف مكرر لنفس الحساب والشهر.")
                continue
            seen.add(key)
            parsed.append((account, month, amount))
        if errors:
            return Response(
                {"detail": "لم يُحفظ أي صف: " + " ".join(errors), "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        saved = 0
        with transaction.atomic():
            for account, month, amount in parsed:
                if amount == 0:
                    BudgetLine.objects.filter(
                        company=company, fiscal_year=fiscal_year, account=account, month=month
                    ).delete()
                    continue
                BudgetLine.objects.update_or_create(
                    company=company,
                    fiscal_year=fiscal_year,
                    account=account,
                    month=month,
                    defaults={"amount": amount},
                )
                saved += 1
        return Response({"saved": saved})


class BudgetReportView(APIView):
    """تقرير موازنة مقابل فعلي — GET ?company=&fiscal_year=&month=."""

    required_permission = READ

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        fy_id = request.query_params.get("fiscal_year")
        month = request.query_params.get("month")
        try:
            fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
        except (FiscalYear.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "السنة المالية غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        up_to_month = None
        if month:
            try:
                up_to_month = int(month)
                if up_to_month < 1 or up_to_month > 12:
                    raise ValueError
            except ValueError:
                return Response({"detail": "الشهر يجب أن يكون 1..12."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(budget_vs_actual(company, fiscal_year, up_to_month))
