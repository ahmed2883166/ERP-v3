"""واجهات الموارد البشرية — كل ViewSet مقيد بشركة المستخدم وصلاحيات HR."""

import functools
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import BranchScopedMixin, CompanyScopedMixin, company_from_request
from permissions.permissions import ModulePermission

from .models import (
    AttendanceRecord,
    Department,
    Employee,
    EmployeeBonus,
    EmployeeComponent,
    EmployeeContract,
    EmployeeDisciplinary,
    EmployeeLoan,
    EmployeeSalaryHistory,
    JobGrade,
    JobPosition,
    LeaveRequest,
    PayrollComponent,
    PayrollCycle,
    PayrollLiabilitySettlement,
    PayrollRuleSet,
    TaxTable,
    TaxTableVersion,
)
from .serializers import (
    AttendanceSerializer,
    DepartmentSerializer,
    EmployeeBonusSerializer,
    EmployeeComponentSerializer,
    EmployeeContractSerializer,
    EmployeeDisciplinarySerializer,
    EmployeeLoanSerializer,
    EmployeeSalaryHistorySerializer,
    EmployeeSerializer,
    JobGradeSerializer,
    JobPositionSerializer,
    LeavePolicySerializer,
    LeaveRequestSerializer,
    PayrollComponentSerializer,
    PayrollCycleSerializer,
    PayrollLiabilitySettlementSerializer,
    PayrollRuleSetSerializer,
    TaxTableSerializer,
    TaxTableVersionSerializer,
)
from .services import (
    approve_cycle,
    assign_default_components,
    available_liability_balance,
    calculate_payroll_cycle,
    change_employee_salary,
    disburse_loan,
    end_of_service_amount,
    leave_balance,
    leave_policy_for,
    pay_payroll_cycle,
    post_payroll_cycle,
    reverse_liability_settlement,
    reverse_payroll_payment,
    reverse_payroll_posting,
    send_cycle_to_review,
    settle_payroll_liability,
)

HR_READ = ("hr", "view")


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else str(exc)) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


class DepartmentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }


class JobGradeViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = JobGrade.objects.all()
    serializer_class = JobGradeSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }


class JobPositionViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = JobPosition.objects.all()
    serializer_class = JobPositionSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }


class EmployeeViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Employee.objects.select_related("branch", "department", "position", "currency").all()
    serializer_class = EmployeeSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "change_salary": ("hr", "edit"),
        "leave_balance": HR_READ,
        "end_of_service": HR_READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search")
        if search:
            from django.db.models import Q

            qs = qs.filter(
                Q(code__icontains=search)
                | Q(full_name_ar__icontains=search)
                | Q(full_name_en__icontains=search)
                | Q(national_id__icontains=search)
                | Q(phone__icontains=search)
            )
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def perform_create(self, serializer):
        company = self.get_company()
        if company is not None and "company" in serializer.fields:
            employee = serializer.save(company=company)
        else:
            employee = serializer.save()
        # العناصر القانونية تُسند تلقائيًا للموظف الجديد.
        assign_default_components(employee)

    def perform_update(self, serializer):
        try:
            serializer.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else str(exc)) from exc

    @_service_error
    @action(detail=True, methods=["post"])
    def change_salary(self, request, pk=None):
        """تغيير الراتب الأساسي عبر سجل تاريخي موثّق."""
        employee = self.get_object()
        new_salary = request.data.get("new_salary")
        effective_date = request.data.get("effective_date")
        change_type = request.data.get("change_type") or "adjustment"
        reason = request.data.get("reason") or ""
        if new_salary is None or effective_date is None:
            raise DRFValidationError("new_salary و effective_date مطلوبان.")
        history = change_employee_salary(
            employee,
            Decimal(str(new_salary)),
            effective_date,
            change_type,
            reason,
            actor=request.user,
        )
        return Response(
            EmployeeSalaryHistorySerializer(history).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"])
    def leave_balance(self, request, pk=None):
        """رصيد إجازات الموظف في سنة (استحقاق − معتمد) لكل نوع."""
        employee = self.get_object()
        year = request.query_params.get("year")
        return Response(leave_balance(employee, year=int(year) if year else None))

    @_service_error
    @action(detail=True, methods=["get"])
    def end_of_service(self, request, pk=None):
        """مكافأة نهاية الخدمة التقديرية حتى تاريخ معيّن (?end_date=)."""
        employee = self.get_object()
        end_date = request.query_params.get("end_date")
        if end_date:
            try:
                end_date = date.fromisoformat(end_date)
            except ValueError:
                return Response(
                    {"detail": "صيغة تاريخ نهاية الخدمة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST
                )
        return Response(end_of_service_amount(employee, end_date=end_date))


class EmployeeContractViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = EmployeeContract.objects.select_related("employee").all()
    serializer_class = EmployeeContractSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs


class EmployeeSalaryHistoryViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = EmployeeSalaryHistory.objects.select_related("employee").all()
    serializer_class = EmployeeSalaryHistorySerializer
    company_field = "employee__company"
    permission_map = {"list": HR_READ, "retrieve": HR_READ}

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs


class PayrollComponentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PayrollComponent.objects.all()
    serializer_class = PayrollComponentSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }


class EmployeeComponentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = EmployeeComponent.objects.select_related("employee", "component").all()
    serializer_class = EmployeeComponentSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs


class AttendanceViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = AttendanceRecord.objects.select_related("employee").all()
    serializer_class = AttendanceSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        date_from = self.request.query_params.get("date_from")
        date_to = self.request.query_params.get("date_to")
        if date_from:
            qs = qs.filter(work_date__gte=date_from)
        if date_to:
            qs = qs.filter(work_date__lte=date_to)
        return qs

    def perform_create(self, serializer):
        try:
            serializer.save(entered_by=self.request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else str(exc)) from exc

    def perform_update(self, serializer):
        try:
            serializer.save()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else str(exc)) from exc

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "message_dict") else str(exc)) from exc


class LeaveRequestViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = LeaveRequest.objects.select_related("employee").all()
    serializer_class = LeaveRequestSerializer
    company_field = "employee__company"
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "approve": ("hr", "approve"),
        "reject": ("hr", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        leave = self.get_object()
        if leave.status != LeaveRequest.Status.PENDING:
            raise DRFValidationError("طلب الإجازة ليس قيد المراجعة.")
        leave.status = LeaveRequest.Status.APPROVED
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
        leave.save(update_fields=("status", "approved_by", "approved_at"))
        return Response(self.get_serializer(leave).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        leave = self.get_object()
        if leave.status != LeaveRequest.Status.PENDING:
            raise DRFValidationError("طلب الإجازة ليس قيد المراجعة.")
        leave.status = LeaveRequest.Status.REJECTED
        leave.approved_by = request.user
        leave.approved_at = timezone.now()
        leave.save(update_fields=("status", "approved_by", "approved_at"))
        return Response(self.get_serializer(leave).data)


class EmployeeLoanViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = EmployeeLoan.objects.select_related("employee").all()
    serializer_class = EmployeeLoanSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "disburse": ("hr", "post"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs

    @_service_error
    @action(detail=True, methods=["post"])
    def disburse(self, request, pk=None):
        """صرف السلفة من الخزينة + إنشاء أقساطها."""
        loan = self.get_object()
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("treasury_account مطلوب.")
        from treasury.models import TreasuryAccount

        try:
            treasury_account = TreasuryAccount.objects.get(pk=treasury_account_id)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("حساب الخزينة غير موجود.") from None
        txn, installments = disburse_loan(loan, treasury_account, actor=request.user)
        return Response(
            {
                "treasury_transaction_id": txn.pk,
                "installments_created": len(installments),
                "loan": self.get_serializer(loan).data,
            },
            status=status.HTTP_201_CREATED,
        )


class TaxTableViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TaxTable.objects.all()
    serializer_class = TaxTableSerializer
    permission_map = {"list": HR_READ, "retrieve": HR_READ}


class TaxTableVersionViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """إصدارات الجداول الضريبية — إضافة إصدار جديد فقط؛ لا حذف ولا تعديل
    جوهري على إصدار قائم."""

    queryset = TaxTableVersion.objects.select_related("tax_table").all()
    serializer_class = TaxTableVersionSerializer
    company_field = "tax_table__country"  # غير مستخدم للتصفية؛ كل الجداول عامة.
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        # جداول الضرائب بيانات قانونية عامة — لا تُقيد بشركة.
        return TaxTableVersion.objects.select_related("tax_table").all()

    def get_company(self):
        return None


class PayrollRuleSetViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PayrollRuleSet.objects.all()
    serializer_class = PayrollRuleSetSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        country = self.request.query_params.get("country")
        if country:
            qs = qs.filter(country=country)
        return qs


class PayrollCycleViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = PayrollCycle.objects.select_related("rule_set").all()
    serializer_class = PayrollCycleSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "calculate": ("hr", "post"),
        "send_to_review": ("hr", "post"),
        "approve": ("hr", "approve"),
        "post": ("hr", "post"),
        "pay": ("hr", "post"),
        "reverse_payment": ("hr", "reverse"),
        "reverse_posting": ("hr", "reverse"),
    }

    def get_queryset(self):
        # الدورة نفسها بلا فرع — تُرحَّل لكل فرع على حدة (PayrollPosting).
        # مع فرع نشط: تُرى الدورات غير المرحّلة بعد (بلا ترحيلات) +
        # المرحّلة إلى هذا الفرع؛ وتُخفى المرحّلة إلى فروع أخرى فقط.
        qs = super().get_queryset()
        branch = self.get_active_branch()
        if branch is None:
            return qs
        return qs.filter(Q(postings__isnull=True) | Q(postings__branch=branch)).distinct()

    @_service_error
    @action(detail=True, methods=["post"])
    def calculate(self, request, pk=None):
        cycle = self.get_object()
        result = calculate_payroll_cycle(cycle.pk, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def send_to_review(self, request, pk=None):
        cycle = send_cycle_to_review(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        cycle = approve_cycle(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(cycle).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        cycle = self.get_object()
        result = post_payroll_cycle(cycle.pk, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        cycle = self.get_object()
        treasury_account_id = request.data.get("treasury_account")
        if not treasury_account_id:
            raise DRFValidationError("treasury_account مطلوب.")
        result = pay_payroll_cycle(cycle.pk, treasury_account_id, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_payment(self, request, pk=None):
        cycle = self.get_object()
        result = reverse_payroll_payment(cycle.pk, actor=request.user)
        return Response(result)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_posting(self, request, pk=None):
        cycle = self.get_object()
        result = reverse_payroll_posting(cycle.pk, actor=request.user)
        return Response(result)


class PayrollLiabilitySettlementViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PayrollLiabilitySettlement.objects.select_related("treasury_account").all()
    serializer_class = PayrollLiabilitySettlementSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "post"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
        "available_balance": HR_READ,
        "reverse": ("hr", "reverse"),
    }

    @action(detail=False, methods=["get"], url_path="available-balance")
    def available_balance(self, request):
        company = self.get_company()
        if company is None:
            return Response({"available_balance": "0.00"})
        return Response(
            {
                "available_balance": str(available_liability_balance(company)),
            }
        )

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            raise DRFValidationError("لا توجد شركة نشطة لهذا المستخدم.")
        treasury_account_id = request.data.get("treasury_account")
        amount = request.data.get("amount")
        settlement_date = request.data.get("settlement_date")
        cycle_id = request.data.get("cycle")
        if not treasury_account_id or amount is None or not settlement_date:
            raise DRFValidationError("treasury_account و amount و settlement_date مطلوبة.")
        from treasury.models import TreasuryAccount

        try:
            treasury_account = TreasuryAccount.objects.get(pk=treasury_account_id)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError("حساب الخزينة غير موجود.") from None
        cycle = None
        if cycle_id:
            try:
                cycle = PayrollCycle.objects.get(pk=cycle_id, company=company)
            except PayrollCycle.DoesNotExist:
                raise DRFValidationError("الدورة غير موجودة.") from None
        settlement = settle_payroll_liability(
            company=company,
            treasury_account=treasury_account,
            amount=Decimal(str(amount)),
            settlement_date=settlement_date,
            cycle=cycle,
            description=request.data.get("description") or "",
            created_by=request.user,
        )
        return Response(
            self.get_serializer(settlement).data,
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        settlement = reverse_liability_settlement(self.get_object().pk, actor=request.user)
        return Response(self.get_serializer(settlement).data)


class LeavePolicyView(APIView):
    """سياسة الإجازات للشركة — قراءة/تعديل (مفردة لكل شركة)."""

    permission_classes = [ModulePermission]
    permission_map = {
        "view": ("hr", "view"),
        "edit": ("hr", "edit"),
    }

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(LeavePolicySerializer(leave_policy_for(company)).data)

    def put(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        policy = leave_policy_for(company)
        serializer = LeavePolicySerializer(policy, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class EmployeeBonusViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """مكافآت الموظفين — سجلات فقط، لا ترحّل قيودًا ولا تصرف تلقائيًا."""

    queryset = EmployeeBonus.objects.select_related("employee").all()
    serializer_class = EmployeeBonusSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        # الشركة عبر الموظف — لا حقل company في النموذج.
        serializer.save(created_by=self.request.user)

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs


class EmployeeDisciplinaryViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """سجل الجزاءات والمخالفات — سجلات فقط، لا خصم تلقائي من المرتب."""

    queryset = EmployeeDisciplinary.objects.select_related("employee").all()
    serializer_class = EmployeeDisciplinarySerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "create": ("hr", "create"),
        "update": ("hr", "edit"),
        "partial_update": ("hr", "edit"),
        "destroy": ("hr", "delete"),
    }

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["company"] = self.get_company()
        return context

    def perform_create(self, serializer):
        # الشركة عبر الموظف — لا حقل company في النموذج.
        serializer.save(created_by=self.request.user)

    def get_queryset(self):
        qs = super().get_queryset()
        employee = self.request.query_params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)
        return qs
