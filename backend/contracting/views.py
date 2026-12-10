"""واجهات المقاولات — التدفقات الكاملة (المرحلة 4).

كل مستند مرحّل لا يُحذف — العكس فقط. أخطاء الخدمات تتحول إلى 400.
"""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from audit.mixins import AuditLogMixin
from audit.services import audit_values
from core.permissions import BranchScopedMixin, CompanyScopedMixin

from .audit_trail import (
    ADJUSTMENT_AUDIT_FIELDS,
    ADJUSTMENT_ITEM_AUDIT_FIELDS,
    BILLING_AUDIT_FIELDS,
    BILLING_LINE_AUDIT_FIELDS,
    BOQ_ITEM_AUDIT_FIELDS,
    CONTRACT_AUDIT_FIELDS,
    MATERIAL_ISSUE_AUDIT_FIELDS,
    PROJECT_AUDIT_FIELDS,
    SUBCONTRACTOR_AUDIT_FIELDS,
    SUBCONTRACTOR_CONTRACT_AUDIT_FIELDS,
    SUBCONTRACTOR_CONTRACT_LINE_AUDIT_FIELDS,
)
from .models import (
    BillingCollection,
    BillingLine,
    BOQItem,
    Contract,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
    DirectExpense,
    MaterialIssue,
    ProgressBilling,
    Project,
    RetentionRelease,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
    SubcontractorContractLine,
    SubcontractorPayment,
)
from .serializers import (
    BillingCollectionSerializer,
    BillingLineSerializer,
    BOQItemSerializer,
    ContractSerializer,
    ContractingInvoiceAdjustmentItemSerializer,
    ContractingInvoiceAdjustmentSerializer,
    DirectExpenseSerializer,
    MaterialIssueSerializer,
    ProgressBillingSerializer,
    ProjectSerializer,
    RetentionReleaseSerializer,
    SubcontractorCertificateSerializer,
    SubcontractorContractLineSerializer,
    SubcontractorContractSerializer,
    SubcontractorPaymentSerializer,
    SubcontractorSerializer,
)
from .services import (
    _next_number,
    approve_billing,
    approve_subcontractor_certificate,
    collect_billing,
    create_direct_expense,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    post_material_issue,
    project_cost_report,
    release_retention,
    reverse_billing,
    reverse_collection,
    reverse_direct_expense,
    reverse_material_issue,
    reverse_retention_release,
    reverse_subcontractor_payment,
    submit_billing,
)

C_READ = ("contracting", "view")
C_EDIT = {
    "list": C_READ,
    "retrieve": C_READ,
    "create": ("contracting", "create"),
    "update": ("contracting", "edit"),
    "partial_update": ("contracting", "edit"),
    "destroy": ("contracting", "delete"),
}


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


class ProjectViewSet(AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "project"
    audit_fields = PROJECT_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = Project.objects.select_related("client", "company")
    serializer_class = ProjectSerializer
    permission_map = {
        **C_EDIT,
        "cost_report": C_READ,
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_update(self, serializer):
        old_client_id = serializer.instance.client_id
        before = audit_values(serializer.instance, self.audit_fields)
        project = serializer.save()
        if project.client_id != old_client_id:
            # بنود المسودات تخص العميل السابق — تُحذف لقطاتها حتى لا
            # تُرحَّل على العميل الجديد، وتُعاد إضافة بنوده عند الحاجة.
            ContractingInvoiceAdjustment.objects.filter(
                billing__project=project,
                billing__status=ProgressBilling.Status.DRAFT,
            ).delete()
        self.log_audit("update", project, before=before)

    @action(detail=True, methods=["get"])
    def cost_report(self, request, pk=None):
        project = self.get_object()
        return Response(project_cost_report(project))


class ContractViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "contract"
    audit_fields = CONTRACT_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = Contract.objects.select_related("project", "company")
    serializer_class = ContractSerializer
    permission_map = C_EDIT


class BOQItemViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "boq_item"
    audit_fields = BOQ_ITEM_AUDIT_FIELDS
    audit_label_field = "code"
    queryset = BOQItem.objects.select_related("project", "company")
    serializer_class = BOQItemSerializer
    permission_map = C_EDIT


class SubcontractorViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "subcontractor"
    audit_fields = SUBCONTRACTOR_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = Subcontractor.objects.select_related("company", "supplier")
    serializer_class = SubcontractorSerializer
    permission_map = C_EDIT


class SubcontractorContractViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "subcontractor_contract"
    audit_fields = SUBCONTRACTOR_CONTRACT_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = SubcontractorContract.objects.select_related("subcontractor", "project", "company").prefetch_related(
        "lines"
    )
    serializer_class = SubcontractorContractSerializer
    permission_map = C_EDIT

    def perform_create(self, serializer):
        number = serializer.validated_data.get("number") or _next_number(
            self.get_company(), "subcontractor_contract_counter", "SC"
        )
        serializer.save(company=self.get_company(), number=number, created_by=self.request.user)
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.status != SubcontractorContract.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف عقد مقاول باطن غير مسودة.")
        self.log_audit("delete", instance)
        instance.delete()


class SubcontractorContractLineViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "subcontractor_contract_line"
    audit_fields = SUBCONTRACTOR_CONTRACT_LINE_AUDIT_FIELDS
    audit_label_field = "description"
    queryset = SubcontractorContractLine.objects.select_related("contract", "boq_item")
    serializer_class = SubcontractorContractLineSerializer
    permission_map = C_EDIT
    company_field = "contract__company"

    def _check_draft(self, contract):
        if contract.status != SubcontractorContract.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل بنود عقد غير مسودة.")

    def perform_create(self, serializer):
        self._check_draft(serializer.validated_data["contract"])
        serializer.save()
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        self._check_draft(serializer.instance.contract)
        # فحص العقد الهدف أيضًا: نقل البند لعقد غير مسودة يغيّر
        # مجموع بنوده بلا قيد/اعتماد.
        self._check_draft(serializer.validated_data.get("contract", serializer.instance.contract))
        before = audit_values(serializer.instance, self.audit_fields)
        serializer.save()
        self.log_audit("update", serializer.instance, before=before)

    def perform_destroy(self, instance):
        self._check_draft(instance.contract)
        self.log_audit("delete", instance)
        instance.delete()


class SubcontractorPaymentViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SubcontractorPayment.objects.select_related("contract", "branch", "treasury_account").all()
    serializer_class = SubcontractorPaymentSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "reverse": ("contracting", "reverse"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        payment = create_subcontractor_payment(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            contract=serializer.validated_data["contract"],
            treasury_account=serializer.validated_data["treasury_account"],
            payment_date=serializer.validated_data["payment_date"],
            amount=serializer.validated_data["amount"],
            retention_held=serializer.validated_data.get("retention_held", 0),
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            certificate=serializer.validated_data.get("certificate"),
        )
        serializer.instance = payment

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف دفعة مقاول باطن مسجلة — اعكسها بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        payment = reverse_subcontractor_payment(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(payment).data)


class SubcontractorCertificateViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SubcontractorCertificate.objects.select_related("contract").all()
    serializer_class = SubcontractorCertificateSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "approve": ("contracting", "post"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        certificate = create_subcontractor_certificate(
            company=self.get_company(),
            contract=serializer.validated_data["contract"],
            certificate_date=serializer.validated_data["certificate_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
        )
        serializer.instance = certificate

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف شهادة أعمال مسجلة — الشهادة المعتمَدة لها قيد استحقاق.")

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        certificate = approve_subcontractor_certificate(
            self.get_object().pk, company=self.get_company(), actor=request.user
        )
        return Response(self.get_serializer(certificate).data)


class ProgressBillingViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "progress_billing"
    audit_fields = BILLING_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = ProgressBilling.objects.select_related(
        "project", "contract", "company", "journal_entry"
    ).prefetch_related("lines")
    serializer_class = ProgressBillingSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "submit": ("contracting", "post"),
        "approve": ("contracting", "approve"),
        "reverse": ("contracting", "reverse"),
        "collect": ("contracting", "post"),
        "release": ("contracting", "post"),
    }

    def perform_create(self, serializer):
        number = serializer.validated_data.get("number") or _next_number(self.get_company(), "billing_counter", "BILL")
        serializer.save(company=self.get_company(), number=number)
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف مستخلص غير مسودة — اعكسه بقيد عكسي.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        billing = submit_billing(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        billing = approve_billing(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        billing = reverse_billing(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        billing = self.get_object()
        serializer = BillingCollectionSerializer(data={**request.data, "billing": billing.pk})
        serializer.is_valid(raise_exception=True)
        collection = collect_billing(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            billing=billing,
            treasury_account=serializer.validated_data["treasury_account"],
            collection_date=serializer.validated_data["collection_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=request.user,
        )
        return Response(
            BillingCollectionSerializer(collection).data,
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        billing = self.get_object()
        serializer = RetentionReleaseSerializer(data={**request.data, "billing": billing.pk})
        serializer.is_valid(raise_exception=True)
        release = release_retention(
            billing.pk,
            serializer.validated_data["amount"],
            company=self.get_company(),
            release_date=serializer.validated_data["release_date"],
            actor=request.user,
        )
        return Response(
            RetentionReleaseSerializer(release).data,
            status=status.HTTP_201_CREATED,
        )


class BillingLineViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "billing_line"
    audit_fields = BILLING_LINE_AUDIT_FIELDS
    audit_label_field = "description"
    queryset = BillingLine.objects.select_related("billing", "boq_item")
    serializer_class = BillingLineSerializer
    permission_map = C_EDIT
    company_field = "billing__company"

    def _check_draft(self, billing):
        if billing.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل سطور مستخلص غير مسودة.")

    def perform_create(self, serializer):
        self._check_draft(serializer.validated_data["billing"])
        serializer.save()
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        self._check_draft(serializer.instance.billing)
        # فحص المستخلص الهدف أيضًا: نقل سطر لمستخلص معتمَد كان
        # يغيّر إجماليه (50,000 ← 51,000) من غير قيد.
        self._check_draft(serializer.validated_data.get("billing", serializer.instance.billing))
        before = audit_values(serializer.instance, self.audit_fields)
        serializer.save()
        self.log_audit("update", serializer.instance, before=before)

    def perform_destroy(self, instance):
        self._check_draft(instance.billing)
        self.log_audit("delete", instance)
        instance.delete()


class BillingCollectionViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = BillingCollection.objects.select_related("billing", "branch", "treasury_account").all()
    serializer_class = BillingCollectionSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "reverse": ("contracting", "reverse"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        collection = collect_billing(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            billing=serializer.validated_data["billing"],
            treasury_account=serializer.validated_data["treasury_account"],
            collection_date=serializer.validated_data["collection_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
        )
        serializer.instance = collection

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف تحصيل مسجل — اعكسه بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        collection = reverse_collection(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(collection).data)


class RetentionReleaseViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = RetentionRelease.objects.select_related("billing", "company", "journal_entry").all()
    serializer_class = RetentionReleaseSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "reverse": ("contracting", "reverse"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def create(self, request, *args, **kwargs):
        return Response(
            {"detail": "الإفراج عن المحجوز يتم من المستخلص نفسه."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف إفراج محجوز مسجل — اعكسه بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        release = reverse_retention_release(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(release).data)


class MaterialIssueViewSet(AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "material_issue"
    audit_fields = MATERIAL_ISSUE_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = MaterialIssue.objects.select_related("project", "branch", "product", "company", "journal_entry").all()
    serializer_class = MaterialIssueSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "post": ("contracting", "post"),
        "reverse": ("contracting", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        number = serializer.validated_data.get("number") or _next_number(
            self.get_company(), "material_issue_counter", "MI"
        )
        serializer.save(company=self.get_company(), number=number)
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.status != MaterialIssue.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف صرفية غير مسودة — اعكسها بقيد عكسي.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        issue = post_material_issue(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(issue).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        issue = reverse_material_issue(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(issue).data)


class DirectExpenseViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = DirectExpense.objects.select_related("project", "branch", "treasury_account").all()
    serializer_class = DirectExpenseSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "reverse": ("contracting", "reverse"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        expense = create_direct_expense(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            project=serializer.validated_data["project"],
            treasury_account=serializer.validated_data["treasury_account"],
            description=serializer.validated_data["description"],
            amount=serializer.validated_data["amount"],
            expense_date=serializer.validated_data["expense_date"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
        )
        serializer.instance = expense

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف مصروف مسجل — اعكسه بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        expense = reverse_direct_expense(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(expense).data)


class ContractingInvoiceAdjustmentItemViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "contracting_adjustment_item"
    audit_fields = ADJUSTMENT_ITEM_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = ContractingInvoiceAdjustmentItem.objects.select_related("customer", "account").all()
    serializer_class = ContractingInvoiceAdjustmentItemSerializer
    permission_map = C_EDIT

    def get_queryset(self):
        qs = super().get_queryset()
        customer = self.request.query_params.get("customer")
        return qs.filter(customer_id=customer) if customer else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.applied_adjustments.exists():
            raise DRFValidationError("البند مستخدم على مستخلصات — لا يُحذف، أوقفه بدلًا من حذفه.")
        self.log_audit("delete", instance)
        instance.delete()


class ContractingInvoiceAdjustmentViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "contracting_adjustment"
    audit_fields = ADJUSTMENT_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = ContractingInvoiceAdjustment.objects.select_related("billing", "item", "account").all()
    serializer_class = ContractingInvoiceAdjustmentSerializer
    permission_map = C_EDIT
    company_field = "billing__company"

    def get_queryset(self):
        qs = super().get_queryset()
        billing = self.request.query_params.get("billing")
        return qs.filter(billing_id=billing) if billing else qs

    def perform_destroy(self, instance):
        if instance.billing.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف بند مستخلص غير مسودة.")
        self.log_audit("delete", instance)
        instance.delete()
