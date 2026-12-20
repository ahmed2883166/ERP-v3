"""واجهات الموازنات: سطور الموازنة وتقرير مخطط مقابل فعلي."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from accounting.services import get_account
from audit.mixins import AuditLogMixin
from audit.services import log_action
from core.models import FiscalYear
from reports.exporting import export_response
from core.permissions import (
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    company_from_request,
    report_branch_from_request,
)

from .models import MAX_BUDGET_AMOUNT, BudgetLine
from .serializers import BudgetLineSerializer
from .services import budget_vs_actual

READ = ("budgets", "view")
MANAGE = ("budgets", "manage")
# رسالة واحدة لرفض الكتابة في سنة مقفلة: الشبكة وسطورها القياسية.
CLOSED_YEAR_DETAIL = "السنة المالية مقفلة — أعد فتحها أولًا لتعديل موازنتها."


def _audit_amount(amount):
    """مبلغ سطر الموازنة كما يُسجَّل في التدقيق: دائمًا بخانتين عشريتين."""
    return Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class BudgetLineViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سطور الموازنة إعداد للشركة كلها (بلا حقل فرع) — الكتابة بصلاحية كل الفروع."""

    settings_action = "تعديل الموازنات"
    # الموازنة رقم معلن يُقارن به الصرف الفعلي: تغييرها بلا أثر يفتح باب التلاعب (16 ديسمبر، ٦/٩).
    audit_resource_type = "budget_line"
    audit_fields = ("fiscal_year", "account", "month", "amount")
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
        line = serializer.save(company=self.get_company())
        self.log_audit("create", line)

    def get_queryset(self):
        """سطور سنة مالية واحدة: `?fiscal_year=` إلزامي في القائمة.

        شبكة الموازنة مفتاحها (الحساب، الشهر) داخل السنة المالية، فسطور
        كل السنين في قائمة واحدة تدمج في الواجهة مبالغ سنة بمبالغ سنة
        أخرى في العمود نفسه؛ والحفظ بعدها يكتب المبلغ المدموج في السنة
        المختارة، فينتقل رقم سنة إلى سنة. الشركة مقصورة أصلًا في
        CompanyScopedMixin، والسنة تُقصَر هنا.
        """
        queryset = super().get_queryset()
        fiscal_year = self.request.query_params.get("fiscal_year")
        if not fiscal_year:
            if self.action == "list":
                raise ValidationError({"detail": "السنة المالية مطلوبة لعرض سطور الموازنة: ?fiscal_year=<id>."})
            return queryset
        try:
            fiscal_year_id = int(fiscal_year)
        except (TypeError, ValueError):
            raise ValidationError({"detail": "السنة المالية غير صحيحة."})
        return queryset.filter(fiscal_year_id=fiscal_year_id)

    def perform_destroy(self, instance):
        # سنة مقفلة: حذف سطر موازنة تعديلٌ لموازنتها المعلنة كإضافة سطر
        # أو تعديله؛ الحارس في المُسلسل يغطي الإنشاء والتعديل، والحذف
        # يمر من هنا بلا مُسلسل فلا بد من فحصه.
        if instance.fiscal_year.is_closed:
            raise ValidationError({"detail": CLOSED_YEAR_DETAIL})
        super().perform_destroy(instance)

    @action(detail=False, methods=["post"], url_path="save-grid")
    def save_grid(self, request):
        """حفظ شبكة موازنة دفعة واحدة:
        {fiscal_year, lines: [{account (كود أو معرّف), month, amount}]}.
        مبلغ صفر يحذف السطر إن وُجد.
        الرد: `saved` عدد السطور المكتوبة، و`deleted` عدد المحذوفة (صفوف
        حقيقية في القاعدة، لا خلايا أُرسلت بصفر).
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
        # سنة مقفلة: أرقامها اعتُمدت وأُغلق قيدها، فتعديل موازنتها بعد
        # الإقفال يغيّر رقابة سنة مقفلة بلا أثر محاسبي مقابل. تُرفض
        # الدفعة كلها قبل التحقق من الصفوف (نفس نتيجة أي رفض آخر).
        if fiscal_year.is_closed:
            return Response({"detail": CLOSED_YEAR_DETAIL}, status=status.HTTP_400_BAD_REQUEST)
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
            # الحد الأقصى قبل quantize: مبلغ بأس كبير («1e50») يُخرج quantize
            # عن دقة سياق Decimal فيرمي InvalidOperation = خطأ 500، والمقارنة
            # بالحد الأقصى رقم عادي لا ترمي. فحص الخانتين العشرية بعد ذلك
            # يعمل على مبلغ داخل الحد فأمان.
            if amount > MAX_BUDGET_AMOUNT:
                errors.append(f"الصف {index}: المبلغ أكبر من المسموح.")
                continue
            if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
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
        deleted = 0
        # ترتيب الكتابة ثابت (حساب ثم شهر) لا ترتيب الطلب: حفظان متزامنان
        # لنفس السنة بترتيبين مختلفين كانا يقفلان صفوفًا في اتجاهين متعاكسين
        # فيقتل PostgreSQL أحدهما بجمود (deadlock = خطأ 500).
        parsed.sort(key=lambda row: (row[0].pk, row[1]))
        with transaction.atomic():
            # قفل صف السنة المالية قبل أي كتابة: كل كتابة موازنة لهذه السنة
            # تمر من هنا، فيتسلسل الحفظان المتزامنان بدل أن يتصادما على
            # unique_together (company, fiscal_year, account, month).
            # والفحص بعد القفل يغلق نافذة إقفال السنة بين التحقق أعلاه
            # والكتابة: سنة أُقفلت في هذه اللحظة تُرفض هنا لا تُكتب.
            fiscal_year = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk)
            if fiscal_year.is_closed:
                return Response({"detail": CLOSED_YEAR_DETAIL}, status=status.HTTP_400_BAD_REQUEST)
            for account, month, amount in parsed:
                label = f"{fiscal_year.name} — {account.code} — شهر {month}"
                if amount == 0:
                    # المبلغ صفر يحذف سطر الشهر؛ المحذوف يُعدّ وحده ولا يدخل
                    # في `saved` (صفر يعني «لم يُكتب سطر»): عدّاد واحد يخلط
                    # الكتابة بالحذف يعطي المستخدم رقمًا لا يطابق ما حدث.
                    existing = (
                        BudgetLine.objects.select_for_update()
                        .filter(company=company, fiscal_year=fiscal_year, account=account, month=month)
                        .first()
                    )
                    if existing is None:
                        continue
                    removed = existing
                    existing.delete()
                    deleted += 1
                    # الحذف من الشبكة تعديلٌ لموازنة معلنة كالكتابة تمامًا:
                    # يُسجّل بالحدث نفسه ومنه يُعرف المبلغ الذي كان.
                    log_action(
                        user=getattr(request, "user", None),
                        company=company,
                        action="delete",
                        resource_type="budget_line",
                        object_id=removed.pk,
                        label=label,
                        details={
                            "snapshot": {
                                "fiscal_year": fiscal_year.pk,
                                "account": account.pk,
                                "month": month,
                                "amount": str(_audit_amount(removed.amount)),
                            }
                        },
                    )
                    continue
                # الحفظ من الشبكة كان يكتب الموازنة بلا أي أثر: تعديل رقم
                # مقارنةً به يُصرف كان يختفي بلا سجل (بند ١٦٠). كل صف
                # مكتوب يُسجّل هنا كما يسجّله مزيج الواجهة على مسار CRUD.
                line = (
                    BudgetLine.objects.select_for_update()
                    .filter(company=company, fiscal_year=fiscal_year, account=account, month=month)
                    .first()
                )
                if line is None:
                    line = BudgetLine.objects.create(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        amount=amount,
                    )
                    log_action(
                        user=getattr(request, "user", None),
                        company=company,
                        action="create",
                        resource_type="budget_line",
                        object_id=line.pk,
                        label=label,
                        details={
                            "snapshot": {
                                "fiscal_year": fiscal_year.pk,
                                "account": account.pk,
                                "month": month,
                                "amount": str(_audit_amount(amount)),
                            }
                        },
                    )
                elif line.amount != amount:
                    before = str(_audit_amount(line.amount))
                    line.amount = amount
                    line.save(update_fields=["amount"])
                    log_action(
                        user=getattr(request, "user", None),
                        company=company,
                        action="update",
                        resource_type="budget_line",
                        object_id=line.pk,
                        label=label,
                        details={
                            "changes": [
                                {"field": "amount", "key": "amount", "old": before, "new": str(_audit_amount(amount))}
                            ]
                        },
                    )
                saved += 1
        return Response({"saved": saved, "deleted": deleted})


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
        branch = report_branch_from_request(request)
        payload = budget_vs_actual(company, fiscal_year, up_to_month, branch=branch)
        # التصدير من نفس النتيجة المعروضة (نفس السنة المالية والشهر والفرع).
        exported = export_response(request, payload, "budget-report", company=company, branch=branch)
        return exported if exported is not None else Response(payload)
