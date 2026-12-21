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
    assert_company_wide_admin,
    company_from_request,
    report_branch_from_request,
)

from .models import MAX_BUDGET_AMOUNT, BudgetLine, negative_budget_allowed
from .serializers import BudgetLineSerializer
from .services import (
    approve_budget,
    assert_budget_editable,
    budget_plan_payload,
    budget_revision_reason_required,
    budget_vs_actual,
    copy_budget_year,
    distribute_annual_budget,
    is_contra_budget_account,
    record_budget_revision,
    start_budget_revision,
)

READ = ("budgets", "view")
MANAGE = ("budgets", "manage")
# اعتماد الموازنة وقفلها وفتح مراجعتها صلاحية مستقلة عن إدخالها (م-1):
# من يُدخل الأرقام لا يعتمدها بنفسه بالضرورة.
APPROVE = ("budgets", "approve")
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
        "copy_year": MANAGE,
        "distribute_annual": MANAGE,
    }

    def _lock_budget_year(self, company, fiscal_year):
        """قفل صف السنة وفحص قفل الاعتماد (م-1) قبل أي كتابة سطر.

        الطلب ذري، فالقفل يبقى لنهايته ويتسلسل مع اعتماد متزامن يقفل
        السنة نفسها — لا تعديل يتسلل بين لقطة الاعتماد وقفله.
        """
        FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk, company=company)
        try:
            assert_budget_editable(company, fiscal_year)
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)})

    def _write_budget_line(self, request, company, fiscal_year, account, month, amount, branch_obj, center_obj, reason):
        """كتابة سطر واحد بتدقيق ونسخة تعديل — مسار النسخ/التوزيع (م-10)."""
        line = (
            BudgetLine.objects.select_for_update()
            .filter(
                company=company,
                fiscal_year=fiscal_year,
                account=account,
                month=month,
                branch=branch_obj,
                cost_center=center_obj,
            )
            .first()
        )
        old_amount = None if line is None else line.amount
        if old_amount == amount:
            return "unchanged"
        if line is None:
            line = BudgetLine.objects.create(
                company=company,
                fiscal_year=fiscal_year,
                account=account,
                month=month,
                amount=amount,
                branch=branch_obj,
                cost_center=center_obj,
            )
            action_name = "create"
        else:
            line.amount = amount
            line.save(update_fields=["amount"])
            action_name = "update"
        log_action(
            user=getattr(request, "user", None),
            company=company,
            action=action_name,
            resource_type="budget_line",
            object_id=line.pk,
            label=f"{fiscal_year.name} — {account.code} — شهر {month}",
            details={
                "snapshot": {
                    "fiscal_year": fiscal_year.pk,
                    "account": account.pk,
                    "month": month,
                    "amount": str(_audit_amount(amount)),
                }
            },
        )
        record_budget_revision(
            company=company,
            fiscal_year=fiscal_year,
            account=account,
            month=month,
            old_amount=old_amount,
            new_amount=amount,
            reason=reason,
            user=getattr(request, "user", None),
            source="api",
            branch=branch_obj,
            cost_center=center_obj,
        )
        return action_name

    def perform_create(self, serializer):
        self.assert_company_wide_write("تعديل الموازنات")
        self._lock_budget_year(self.get_company(), serializer.validated_data["fiscal_year"])
        line = serializer.save(company=self.get_company())
        self.log_audit("create", line)
        record_budget_revision(
            company=line.company,
            fiscal_year=line.fiscal_year,
            account=line.account,
            month=line.month,
            old_amount=None,
            new_amount=line.amount,
            reason=serializer.validated_data.get("reason", ""),
            user=self.audit_actor(),
            source="api",
            branch=line.branch,
            cost_center=line.cost_center,
        )

    def perform_update(self, serializer):
        """تعديل سطر: نسخة تعديل تحمل المبلغ القديم والجديد (بند ١٥٩).

        التدقيق وحده لا يكفي: سجل التدقيق عرض عام لكل المستندات، ونسخة
        الموازنة هي ما يُقرأ في التقرير («السطر عُدّل بعد الترحيل»).
        """
        self.assert_company_wide_write("تعديل الموازنات")
        instance = serializer.instance
        self._lock_budget_year(instance.company, serializer.validated_data.get("fiscal_year", instance.fiscal_year))
        old_amount = instance.amount
        super().perform_update(serializer)
        line = serializer.instance
        if line.amount == old_amount:
            return
        record_budget_revision(
            company=line.company,
            fiscal_year=line.fiscal_year,
            account=line.account,
            month=line.month,
            old_amount=old_amount,
            new_amount=line.amount,
            reason=serializer.validated_data.get("reason", ""),
            user=self.audit_actor(),
            source="api",
            branch=line.branch,
            cost_center=line.cost_center,
        )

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
        self._lock_budget_year(instance.company, instance.fiscal_year)
        self.assert_company_wide_write("تعديل الموازنات")
        record_budget_revision(
            company=instance.company,
            fiscal_year=instance.fiscal_year,
            account=instance.account,
            month=instance.month,
            old_amount=instance.amount,
            new_amount=None,
            reason=self.request.data.get("reason", "") if hasattr(self.request, "data") else "",
            user=self.audit_actor(),
            source="api",
            branch=instance.branch,
            cost_center=instance.cost_center,
        )
        super().perform_destroy(instance)

    @action(detail=False, methods=["post"], url_path="save-grid")
    def save_grid(self, request):
        """حفظ شبكة موازنة دفعة واحدة:
        {fiscal_year, lines: [{account (كود أو معرّف), month, amount, reason}]}.

        **مبلغ صفر سطر حقيقي يقفل الصرف** على الحساب في الشهر (قرار ٢٠
        ديسمبر ٢٠٢٦): «ممنوع الصرف» لا يُعبَّر عنه بحذف السطر، لأن الحذف
        يعني «لا سقف». مسح سطر الموازنة يبقى بزر الحذف على شاشة السطر.

        كل صف مكتوب يُسجَّل حدث تدقيق **ونسخة تعديل** (قديم ← جديد +
        الفاعل + الوقت). وتعديل سطر شهر عليه تجاوز قائم يحتاج `reason`
        مكتوبًا، وإلا اختفى التجاوز بتعديل رقم (بند ١٥٩).

        الرد: `saved` سطور مكتوبة، `frozen` منها بصفر (تجميد)، و`deleted`
        يبقى صفرًا — الشبكة لا تحذف.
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
        # موازنة معتمدة مقفلة (م-1): الشبكة لا تكتب فوقها — مراجعة أولًا.
        try:
            assert_budget_editable(company, fiscal_year)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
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
            if month is None or account_ref is None or account_ref == "":
                errors.append(f"الصف {index}: الحساب والشهر والمبلغ مطلوبة.")
                continue
            if isinstance(month, bool) or isinstance(amount, bool):
                errors.append(f"الصف {index}: الشهر والمبلغ يجب أن يكونا رقمين.")
                continue
            # عملة أجنبية (م-15): المبلغ الأساسي يُشتق من الأصلي × السعر.
            currency_obj = None
            amount_fc = None
            planned_rate = None
            if raw.get("currency") not in (None, ""):
                from core.models import Currency

                currency_obj = (
                    Currency.objects.filter(pk=raw.get("currency")).first()
                    or Currency.objects.filter(code=str(raw.get("currency")).upper()).first()
                )
                if currency_obj is None:
                    errors.append(f"الصف {index}: العملة غير موجودة.")
                    continue
                try:
                    amount_fc = Decimal(str(raw.get("amount_fc")))
                    planned_rate = Decimal(str(raw.get("planned_rate")))
                except (TypeError, ValueError, InvalidOperation):
                    errors.append(f"الصف {index}: مبلغ العملة وسعرها المخطط مطلوبان.")
                    continue
                if currency_obj.pk == company.currency_id:
                    currency_obj = None
                    amount_fc = None
                    planned_rate = None
                elif not planned_rate.is_finite() or planned_rate <= 0:
                    errors.append(f"الصف {index}: سعر الصرف المخطط يجب أن يكون أكبر من صفر.")
                    continue
                elif amount is None:
                    amount = (amount_fc * planned_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if amount is None:
                errors.append(f"الصف {index}: الحساب والشهر والمبلغ مطلوبة.")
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
            if not amount.is_finite():
                errors.append(f"الصف {index}: المبلغ يجب أن يكون رقمًا صحيحًا.")
                continue
            # الحد الأقصى قبل quantize: مبلغ بأس كبير («1e50») يُخرج quantize
            # عن دقة سياق Decimal فيرمي InvalidOperation = خطأ 500، والمقارنة
            # بالحد الأقصى رقم عادي لا ترمي. فحص الخانتين العشرية بعد ذلك
            # يعمل على مبلغ داخل الحد فأمان.
            if abs(amount) > MAX_BUDGET_AMOUNT:
                errors.append(f"الصف {index}: المبلغ أكبر من المسموح.")
                continue
            if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
                errors.append(f"الصف {index}: المبلغ غير صحيح.")
                continue
            branch_ref = raw.get("branch")
            center_ref = raw.get("cost_center")
            branch_obj = None
            center_obj = None
            if branch_ref not in (None, ""):
                from core.models import Branch

                branch_obj = Branch.objects.filter(pk=branch_ref, company=company).first()
                if branch_obj is None:
                    errors.append(f"الصف {index}: الفرع غير موجود في هذه الشركة.")
                    continue
            if center_ref not in (None, ""):
                from cost_centers.models import CostCenter

                center_obj = CostCenter.objects.filter(pk=center_ref, company=company).first()
                if center_obj is None:
                    errors.append(f"الصف {index}: مركز التكلفة غير موجود في هذه الشركة.")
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
            # م-13: سالب للحساب العكسي فقط (خصم مخطط -20,000)، وغيره خطأ.
            if amount < 0 and not raw.get("allow_negative") and not is_contra_budget_account(account):
                errors.append(f"الصف {index}: المبلغ السالب لحساب عكسي فقط (خصومات/مخصصات/مجمعات).")
                continue
            key = (account.pk, month, getattr(branch_obj, "pk", None), getattr(center_obj, "pk", None))
            if key in seen:
                errors.append(f"الصف {index}: صف مكرر لنفس الحساب والشهر.")
                continue
            seen.add(key)
            reason = raw.get("reason")
            if reason is not None and not isinstance(reason, str):
                errors.append(f"الصف {index}: السبب يجب أن يكون نصًا.")
                continue
            allow_negative = bool(raw.get("allow_negative"))
            if amount < 0 and not negative_budget_allowed(account, allow_negative):
                errors.append(f"الصف {index}: موازنة سالبة لحساب عكسي فقط.")
                continue
            control_basis = raw.get("control_basis") or BudgetLine.ControlBasis.MONTHLY
            guard_mode = raw.get("guard_mode") or BudgetLine.GuardMode.AUTO
            if control_basis not in BudgetLine.ControlBasis.values:
                errors.append(f"الصف {index}: أساس الرقابة غير صحيح.")
                continue
            if guard_mode not in BudgetLine.GuardMode.values:
                errors.append(f"الصف {index}: وضع الحارس غير صحيح.")
                continue
            # ما لم يُرسل لا يُمسّ: حفظ الشبكة القديم (مبلغ فقط) لا يمحو
            # أساس رقابة أو عملة ضُبطا من مسار آخر.
            defaults = {}
            if "control_basis" in raw:
                defaults["control_basis"] = control_basis
            if "guard_mode" in raw:
                defaults["guard_mode"] = guard_mode
            if "allow_negative" in raw:
                defaults["allow_negative"] = allow_negative
            if "currency" in raw:
                defaults["currency"] = currency_obj
                defaults["amount_fc"] = amount_fc
                defaults["planned_rate"] = planned_rate
            parsed.append((account, month, amount, (reason or "").strip(), branch_obj, center_obj, defaults))
        if errors:
            return Response(
                {"detail": "لم يُحفظ أي صف: " + " ".join(errors), "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        saved = 0
        deleted = 0
        frozen = 0
        # ترتيب الكتابة ثابت (حساب ثم شهر) لا ترتيب الطلب: حفظان متزامنان
        # لنفس السنة بترتيبين مختلفين كانا يقفلان صفوفًا في اتجاهين متعاكسين
        # فيقتل PostgreSQL أحدهما بجمود (deadlock = خطأ 500).
        parsed.sort(key=lambda row: (row[0].pk, row[1], getattr(row[4], "pk", 0) or 0, getattr(row[5], "pk", 0) or 0))
        with transaction.atomic():
            # قفل صف السنة المالية قبل أي كتابة: كل كتابة موازنة لهذه السنة
            # تمر من هنا، فيتسلسل الحفظان المتزامنان بدل أن يتصادما على
            # unique_together (company, fiscal_year, account, month).
            # والفحص بعد القفل يغلق نافذة إقفال السنة بين التحقق أعلاه
            # والكتابة: سنة أُقفلت في هذه اللحظة تُرفض هنا لا تُكتب.
            fiscal_year = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk)
            if fiscal_year.is_closed:
                return Response({"detail": CLOSED_YEAR_DETAIL}, status=status.HTTP_400_BAD_REQUEST)
            # اعتماد متزامن أثناء التحقق: القفل يُفحص ثانية بعد قفل السنة.
            try:
                assert_budget_editable(company, fiscal_year)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            for account, month, amount, reason, branch_obj, center_obj, defaults in parsed:
                label = f"{fiscal_year.name} — {account.code} — شهر {month}"
                if branch_obj is not None:
                    label += f" — {branch_obj.name}"
                if center_obj is not None:
                    label += f" — {center_obj.name}"
                # المبلغ صفر **سطر حقيقي** يقفل الصرف على الحساب في الشهر
                # (قرار ٢٠ ديسمبر ٢٠٢٦): «ممنوع الصرف» لا يُعبَّر عنه بحذف
                # السطر — الحذف يعني «لا سقف». مسح سطر الموازنة يبقى بزر
                # الحذف على شاشة السطر (DELETE)، لا بإدخال صفر في الشبكة.
                line = (
                    BudgetLine.objects.select_for_update()
                    .filter(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        branch=branch_obj,
                        cost_center=center_obj,
                    )
                    .first()
                )
                old_amount = None if line is None else line.amount
                if budget_revision_reason_required(
                    company, fiscal_year, month, account, old_amount, branch=branch_obj, cost_center=center_obj
                ):
                    if not reason:
                        return Response(
                            {
                                "detail": (
                                    f"الصف ({account.code} — شهر {month}): الشهر عليه تجاوز قائم، "
                                    "فتعديل موازنته يحتاج سببًا مكتوبًا."
                                )
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                if line is None:
                    line = BudgetLine.objects.create(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        amount=amount,
                        branch=branch_obj,
                        cost_center=center_obj,
                        **defaults,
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
                    record_budget_revision(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        old_amount=None,
                        new_amount=amount,
                        reason=reason,
                        user=getattr(request, "user", None),
                        source="grid",
                        branch=branch_obj,
                        cost_center=center_obj,
                    )
                elif line.amount != amount or any(getattr(line, key) != value for key, value in defaults.items()):
                    before = str(_audit_amount(line.amount))
                    line.amount = amount
                    for key, value in defaults.items():
                        setattr(line, key, value)
                    line.save(update_fields=["amount", *defaults.keys()])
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
                    record_budget_revision(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        old_amount=old_amount,
                        new_amount=amount,
                        reason=reason,
                        user=getattr(request, "user", None),
                        source="grid",
                        branch=branch_obj,
                        cost_center=center_obj,
                    )
                if amount == 0:
                    frozen += 1
                saved += 1
        # `deleted` يبقى في الرد بصفر: الشبكة لا تحذف سطرًا بإدخال صفر
        # (صفر = تجميد). حذف السطر من شاشة السطر (DELETE) وحدها تحذفه.
        return Response({"saved": saved, "deleted": deleted, "frozen": frozen})

    @action(detail=False, methods=["post"], url_path="copy-year")
    def copy_year(self, request):
        """نسخ موازنة سنة إلى سنة بنسبة نمو (م-10):
        {source_fiscal_year, target_fiscal_year, growth_pct, overwrite}."""
        self.assert_company_wide_write("تعديل الموازنات")
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            source_year = FiscalYear.objects.get(
                pk=request.data.get("source_fiscal_year") or request.data.get("from_fiscal_year"), company=company
            )
            target_year = FiscalYear.objects.get(
                pk=request.data.get("target_fiscal_year") or request.data.get("to_fiscal_year"), company=company
            )
            growth_pct = Decimal(str(request.data.get("growth_pct") or "0"))
        except (FiscalYear.DoesNotExist, TypeError, ValueError, InvalidOperation):
            return Response({"detail": "السنة المالية أو نسبة النمو غير صحيحة."}, status=status.HTTP_400_BAD_REQUEST)
        if not growth_pct.is_finite() or growth_pct > Decimal("1000"):
            return Response({"detail": "نسبة النمو يجب أن تكون حتى 1000."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = copy_budget_year(
                company,
                source_year,
                target_year,
                growth_pct=growth_pct,
                overwrite=bool(request.data.get("overwrite")),
                user=getattr(request, "user", None),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_action(
            user=getattr(request, "user", None),
            company=company,
            action="update",
            resource_type="budget_line",
            object_id=target_year.pk,
            label=f"نسخ موازنة {source_year.name} إلى {target_year.name}",
            details=result,
        )
        return Response(result)

    @action(detail=False, methods=["post"], url_path="distribute-annual")
    def distribute_annual(self, request):
        """توزيع مبلغ سنوي على 12 شهرًا (م-10):
        {fiscal_year, account, annual_amount, branch, cost_center,
         control_basis, guard_mode, allow_negative, currency, planned_rate}."""
        self.assert_company_wide_write("تعديل الموازنات")
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.models import ChartOfAccount

        try:
            fiscal_year = FiscalYear.objects.get(pk=request.data.get("fiscal_year"), company=company)
            account_ref = request.data.get("account")
            if isinstance(account_ref, str):
                account = get_account(company, account_ref)
            else:
                account = ChartOfAccount.objects.get(pk=account_ref, company=company)
            annual_amount = Decimal(str(request.data.get("annual_amount")))
        except (FiscalYear.DoesNotExist, ChartOfAccount.DoesNotExist, TypeError, ValueError, InvalidOperation):
            return Response(
                {"detail": "السنة المالية أو الحساب أو المبلغ غير صحيح."}, status=status.HTTP_400_BAD_REQUEST
            )
        if not annual_amount.is_finite() or abs(annual_amount) > MAX_BUDGET_AMOUNT:
            return Response({"detail": "المبلغ السنوي أكبر من المسموح."}, status=status.HTTP_400_BAD_REQUEST)
        if annual_amount != annual_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
            return Response({"detail": "المبلغ السنوي بخانتين عشريتين على الأكثر."}, status=status.HTTP_400_BAD_REQUEST)
        branch_obj = None
        center_obj = None
        currency_obj = None
        if request.data.get("branch") not in (None, ""):
            from core.models import Branch

            branch_obj = Branch.objects.filter(pk=request.data.get("branch"), company=company).first()
            if branch_obj is None:
                return Response({"detail": "الفرع غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        if request.data.get("cost_center") not in (None, ""):
            from cost_centers.models import CostCenter

            center_obj = CostCenter.objects.filter(pk=request.data.get("cost_center"), company=company).first()
            if center_obj is None:
                return Response({"detail": "مركز التكلفة غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        if request.data.get("currency") not in (None, ""):
            from core.models import Currency

            currency_obj = (
                Currency.objects.filter(pk=request.data.get("currency")).first()
                or Currency.objects.filter(code=str(request.data.get("currency")).upper()).first()
            )
            if currency_obj is None:
                return Response({"detail": "العملة غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        control_basis = request.data.get("control_basis") or BudgetLine.ControlBasis.MONTHLY
        guard_mode = request.data.get("guard_mode") or BudgetLine.GuardMode.AUTO
        if control_basis not in BudgetLine.ControlBasis.values or guard_mode not in BudgetLine.GuardMode.values:
            return Response({"detail": "أساس الرقابة أو وضع الحارس غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = distribute_annual_budget(
                company,
                fiscal_year,
                account,
                annual_amount,
                branch=branch_obj,
                cost_center=center_obj,
                control_basis=control_basis,
                guard_mode=guard_mode,
                allow_negative=bool(request.data.get("allow_negative")),
                currency=currency_obj,
                planned_rate=request.data.get("planned_rate"),
                user=getattr(request, "user", None),
            )
        except (ValueError, InvalidOperation) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_action(
            user=getattr(request, "user", None),
            company=company,
            action="update",
            resource_type="budget_line",
            object_id=fiscal_year.pk,
            label=f"توزيع سنوي {account.code} — {fiscal_year.name}",
            details=result,
        )
        return Response(result)


class BudgetReportView(APIView):
    """تقرير موازنة مقابل فعلي.

    GET ?company=&fiscal_year= ثم الفترة بإحدى ثلاث طرق (بند ١٧٢):
    - `?month=3` التراكمي من أول السنة حتى الشهر ٣ (السلوك القديم).
    - `?quarter=2` الربع الثاني وحده.
    - `?month_from=4&month_to=6` أي مدى، ومنه الشهر الواحد (`4` و`4`).
    وللمقارنة بين فترتين: `?compare_quarter=1` أو
    `?compare_from_month=1&compare_to_month=3`.
    """

    required_permission = READ

    def _int_param(self, request, name, low, high):
        """قيمة عددية اختيارية داخل مدى — None إن لم تُطلب."""
        raw = request.query_params.get(name)
        if raw in (None, ""):
            return None
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValidationError({"detail": f"{name} يجب أن يكون رقمًا صحيحًا."})
        if value < low or value > high:
            raise ValidationError({"detail": f"{name} يجب أن يكون من {low} إلى {high}."})
        return value

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        fy_id = request.query_params.get("fiscal_year")
        try:
            fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
        except (FiscalYear.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "السنة المالية غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        up_to_month = self._int_param(request, "month", 1, 12)
        quarter = self._int_param(request, "quarter", 1, 4)
        month_from = self._int_param(request, "month_from", 1, 12)
        month_to = self._int_param(request, "month_to", 1, 12)
        compare_quarter = self._int_param(request, "compare_quarter", 1, 4)
        compare_fiscal_year = None
        if request.query_params.get("compare_fiscal_year"):
            try:
                compare_fiscal_year = FiscalYear.objects.get(
                    pk=request.query_params.get("compare_fiscal_year"), company=company
                )
            except (FiscalYear.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "سنة المقارنة غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        compare_from = self._int_param(request, "compare_from_month", 1, 12)
        compare_to = self._int_param(request, "compare_to_month", 1, 12)
        if quarter is not None and (month_from is not None or month_to is not None or up_to_month is not None):
            return Response(
                {"detail": "اختَر فترة واحدة: quarter أو month_from/month_to أو month."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if month_from is not None and month_to is not None and month_from > month_to:
            return Response({"detail": "فترة معكوسة: شهر البداية بعد شهر النهاية."}, status=status.HTTP_400_BAD_REQUEST)
        compare = None
        if compare_quarter is not None:
            compare = {"quarter": compare_quarter}
        elif compare_from is not None or compare_to is not None:
            compare = {"month_from": compare_from, "month_to": compare_to}
        branch = report_branch_from_request(request)
        try:
            payload = budget_vs_actual(
                company,
                fiscal_year,
                up_to_month,
                branch=branch,
                month_from=month_from,
                month_to=month_to,
                quarter=quarter,
                compare=compare,
                compare_fiscal_year=compare_fiscal_year,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # التصدير من نفس النتيجة المعروضة (نفس السنة والفترة والفرع).
        exported = export_response(request, payload, "budget-report", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


def _plan_fiscal_year(request):
    """(شركة، سنة مالية) لطلبات خطة الموازنة — أو (None, رد خطأ)."""
    company = company_from_request(request)
    if company is None:
        return None, Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
    fy_id = request.query_params.get("fiscal_year") or (
        request.data.get("fiscal_year") if hasattr(request, "data") else None
    )
    try:
        fiscal_year = FiscalYear.objects.get(pk=fy_id, company=company)
    except (FiscalYear.DoesNotExist, TypeError, ValueError):
        return None, Response({"detail": "السنة المالية غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
    return (company, fiscal_year), None


class BudgetPlanView(APIView):
    """حالة اعتماد موازنة سنة: مسودة/معتمدة مقفلة/مراجعة مفتوحة (م-1)."""

    required_permission = READ

    def get(self, request):
        found, error = _plan_fiscal_year(request)
        if error is not None:
            return error
        company, fiscal_year = found
        return Response({"fiscal_year": fiscal_year.pk, **budget_plan_payload(company, fiscal_year)})


class BudgetApproveView(APIView):
    """اعتماد الموازنة وقفلها نسخةً مرقمة (م-1) — صلاحية اعتماد مستقلة."""

    required_permission = APPROVE

    def post(self, request):
        found, error = _plan_fiscal_year(request)
        if error is not None:
            return error
        company, fiscal_year = found
        assert_company_wide_admin(request.user, company, action="اعتماد الموازنة")
        try:
            approve_budget(company, fiscal_year, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"fiscal_year": fiscal_year.pk, **budget_plan_payload(company, fiscal_year)})


class BudgetReviseView(APIView):
    """فتح مراجعة على موازنة معتمدة بسبب مكتوب (م-1).

    التعديل بعدها على المسودة، والنسخة المعتمدة تبقى حاكمة للحارس
    والتقرير حتى اعتماد المراجعة نسخةً جديدة.
    """

    required_permission = APPROVE

    def post(self, request):
        found, error = _plan_fiscal_year(request)
        if error is not None:
            return error
        company, fiscal_year = found
        assert_company_wide_admin(request.user, company, action="فتح مراجعة موازنة")
        reason = request.data.get("reason", "") if hasattr(request, "data") else ""
        if not isinstance(reason, str):
            return Response({"detail": "سبب المراجعة يجب أن يكون نصًا."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start_budget_revision(company, fiscal_year, user=request.user, reason=reason)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"fiscal_year": fiscal_year.pk, **budget_plan_payload(company, fiscal_year)})
