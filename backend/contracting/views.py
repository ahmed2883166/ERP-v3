"""واجهات المقاولات — التدفقات الكاملة (المرحلة 4).

كل مستند مرحّل لا يُحذف — العكس فقط. أخطاء الخدمات تتحول إلى 400.
"""

import datetime
import functools
from decimal import Decimal

from core.document_guards import assert_not_treasury_linked
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Sum
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from audit.history import DocumentHistoryMixin
from audit.mixins import AuditLogMixin
from audit.services import audit_values
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    can_view_all_branches,
    fill_branch,
    write_branch_from_request,
)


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
    ContractAdvance,
    ContractAdvanceRefund,
    ContractPenaltySettlement,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
    DirectExpense,
    MaterialIssue,
    MaterialIssueReturn,
    MaterialLoss,
    ProjectResourceCost,
    ProgressBilling,
    Project,
    RetentionRelease,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
    SubcontractorContractLine,
    SubcontractorPayment,
    SubcontractorRetentionRelease,
)
from .serializers import (
    BillingCollectionSerializer,
    BillingLineSerializer,
    BOQItemSerializer,
    ContractAdvanceSerializer,
    ContractAdvanceRefundSerializer,
    ContractPenaltySettlementSerializer,
    ContractSerializer,
    ContractingInvoiceAdjustmentItemSerializer,
    ContractingInvoiceAdjustmentSerializer,
    DirectExpenseSerializer,
    MaterialIssueReturnCreateSerializer,
    MaterialIssueReturnSerializer,
    MaterialIssueSerializer,
    MaterialLossSerializer,
    ProjectResourceCostSerializer,
    ProgressBillingSerializer,
    ProjectSerializer,
    RetentionReleaseSerializer,
    SubcontractorCertificateSerializer,
    SubcontractorContractLineSerializer,
    SubcontractorContractSerializer,
    SubcontractorPaymentSerializer,
    SubcontractorRetentionReleaseSerializer,
    SubcontractorSerializer,
)
from .services import (
    MATERIAL_ISSUE_RETURN_AUDIT_FIELDS,
    approve_billing,
    create_contract_advance,
    refund_contract_advance,
    reverse_contract_advance,
    reverse_contract_advance_refund,
    reverse_late_penalty_settlement,
    settle_late_penalty,
    create_material_issue_return,
    post_material_issue_return,
    reverse_material_issue_return,
    approve_subcontractor_certificate,
    reverse_subcontractor_certificate,
    collect_billing,
    create_direct_expense,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    post_material_issue,
    post_material_loss,
    post_project_resource_cost,
    project_cost_report,
    release_retention,
    release_subcontractor_retention,
    reverse_billing,
    reverse_collection,
    reverse_direct_expense,
    reverse_material_issue,
    reverse_material_loss,
    reverse_project_resource_cost,
    reverse_retention_release,
    reverse_subcontractor_payment,
    submit_billing,
    cancel_billing,
)
from core.clock import today as clock_today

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
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


def assert_branch_in_scope(viewset, branch, field, label):
    """فرع الكائن المرتبط (مشروع/مستخلص) خارج نطاق المستخدم — يُرفض 400.

    ترويسة الفرع تُضيّق ما يُرى لا ما يُملك: صاحب «كل الفروع»
    (branch:all) يمر دائمًا. والكائن بلا فرع (مشروع قديم على مستوى
    الشركة) يمر كما يظهر في كل الفروع.
    """
    if branch is None:
        return
    if can_view_all_branches(getattr(viewset.request, "user", None), viewset.get_company()):
        return
    active = viewset.get_active_branch()
    if active is None:
        return
    if branch.pk != active.pk:
        raise DRFValidationError({field: f"{label} تابع لفرع آخر خارج نطاقك."})


def filter_by_project(request, queryset):
    """`?project=` يُرشّح القائمة فعليًا.

    الواجهة بترسل `?project=` من ثماني شاشات في الموديول، والخادم كان
    بيتجاهله — فالمستخدم يختار مشروعًا ويظن القائمة مفلترة وهي كاملة.
    المعرّف غير الرقمي يُرفض بخطأ واضح بدل أن يُتجاهل بصمت.
    """
    raw = request.query_params.get("project")
    if raw in (None, ""):
        return queryset
    try:
        project_id = int(raw)
    except (TypeError, ValueError):
        raise DRFValidationError({"project": "معرّف المشروع غير صالح."})
    return queryset.filter(project_id=project_id)


class _ProjectDocumentBranchMixin(BranchScopedMixin):
    """مستند مقاولات تابع لمشروع: فرعه فرع مشروعه.

    العقد والمقايسة والمستخلص وشهادة مقاول الباطن والمحجوز والإضافات
    بلا حقل فرع خاص بها، وقيودها تُرحَّل على فرع مشروعها
    (post_journal(branch=...)). كانت قوائمها وكتابتها بنطاق الشركة
    وحدها، فمستخدم محدود بفرع يقرأ مستندات كل الفروع ويكتب عليها
    بمعرفة رقمها.

    branch_field هو المسار الكامل إلى الفرع ("project__branch" أو
    "billing__project__branch")، فيُصفّى به القائمة، ويُفحص به الطلب
    قبل الحفظ. المستند الذي مشروعه بلا فرع (قديم، على مستوى الشركة)
    يبقى ظاهرًا في كل الفروع كما في بقية الشاشات، ولا يُمنع من الكتابة.
    """

    # اسم الحقل في رسالة الرفض: أول جزء من المسار.
    scope_field = "project"
    scope_label = "المشروع"

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def scope_branch(self, source):
        """فرع المستند من الطلب (dict) أو من المستند القائم — أو None."""
        value = source
        for part in self.branch_field.split("__")[:-1]:
            value = value.get(part) if isinstance(value, dict) else getattr(value, part, None)
            if value is None:
                return None
        return getattr(value, "branch", None)

    def assert_scope_branch(self, source):
        """كتابة مستند على فرع آخر مرفوضة لمستخدم محدود بفرع.

        ترويسة الفرع تُضيّق ما يُرى لا ما يُملك: صاحب branch:all يمر
        دائمًا كما في fill_branch. والمستند بلا فرع (مشروع قديم على
        مستوى الشركة) يمر كما يظهر في كل الفروع.
        """
        assert_branch_in_scope(self, self.scope_branch(source), self.scope_field, self.scope_label)

    def perform_create(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        super().perform_update(serializer)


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

    def perform_destroy(self, instance):
        # حذف مشروع يمسح بقاعدة CASCADE عقوده ومستخلصاته وشهادات مقاولي
        # الباطن ومصروفاته المباشرة — وقيود هذه المستندات تبقى في الدفتر
        # يتيمة بلا مستند مصدر. الحذف لمشروع لم يبدأ فيه عمل؛ مشروع بدأ
        # يُغلق أو يُلغى حتى لا يختلط حذف المسودة بحذف تاريخ محاسبي.
        blockers = [
            ("عقود", Contract.objects.filter(project=instance).count()),
            ("بنود مقايسة", BOQItem.objects.filter(project=instance).count()),
            ("مستخلصات", ProgressBilling.objects.filter(project=instance).count()),
            ("عقود مقاولي باطن", SubcontractorContract.objects.filter(project=instance).count()),
            ("صرف مواد", MaterialIssue.objects.filter(project=instance).count()),
            ("مصروفات مباشرة", DirectExpense.objects.filter(project=instance).count()),
        ]
        found = [f"{label} ({count})" for label, count in blockers if count]
        if found:
            raise DRFValidationError(
                "لا يمكن حذف مشروع عليه مستندات: "
                + "، ".join(found)
                + " — حذفها يمحو المستندات ويترك قيودها في الدفتر بلا مصدر. أغلق المشروع أو ألغِه بدلًا من حذفه."
            )
        self.log_audit("delete", instance)
        instance.delete()

    @action(detail=True, methods=["get"])
    def cost_report(self, request, pk=None):
        """تقرير تكلفة المشروع — `?date_to=YYYY-MM-DD` يقرأ التقرير بتاريخ قطع (بند ٧٩)."""
        project = self.get_object()
        raw = (request.query_params.get("date_to") or "").strip()
        if not raw:
            return Response(project_cost_report(project))
        try:
            date_to = datetime.date.fromisoformat(raw)
        except ValueError as exc:
            raise DRFValidationError({"date_to": "تاريخ القطع غير صحيح — استخدم YYYY-MM-DD."}) from exc
        return Response(project_cost_report(project, date_to=date_to))


class ContractViewSet(AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    audit_resource_type = "contract"
    audit_fields = CONTRACT_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = Contract.objects.select_related("project", "company")
    serializer_class = ContractSerializer
    permission_map = C_EDIT
    branch_field = "project__branch"
    scope_field = "project"
    scope_label = "المشروع"

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        # بعد خروج العقد من المسودة (ساري/منتهي) لا حذف: العقد أساس
        # المستخلصات وشهادات مقاولي الباطن، والحذف يقطع تاريخها.
        if instance.status != Contract.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف عقد غير مسودة — ألغِه أو أنهه بدلًا من حذفه.")
        # مسودة لها مستخلصات: حذفها يفكّ ربط المستخلصات بالعقد
        # (contract = SET_NULL) فتتجاوز سقف العقد ولا يبقى ما يقارن به.
        billings = ProgressBilling.objects.filter(contract=instance).count()
        if billings:
            raise DRFValidationError(
                f"لا يمكن حذف عقد عليه مستخلصات ({billings}) — حذفه يفكّ ربطها به ويتجاوز سقف العقد. ألغِ العقد بدلًا من حذفه."
            )
        self.log_audit("delete", instance)
        instance.delete()


class BOQItemViewSet(AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    audit_resource_type = "boq_item"
    audit_fields = BOQ_ITEM_AUDIT_FIELDS
    audit_label_field = "code"
    queryset = BOQItem.objects.select_related("project", "company")
    serializer_class = BOQItemSerializer
    permission_map = C_EDIT
    branch_field = "project__branch"
    scope_field = "project"
    scope_label = "المشروع"

    @staticmethod
    def _executed(instance):
        """الكمية المنفَّذة في المستخلصات المقدَّمة/المعتمدة/المدفوعة."""
        return BillingLine.objects.filter(
            boq_item=instance,
            billing__status__in=(
                ProgressBilling.Status.SUBMITTED,
                ProgressBilling.Status.APPROVED,
                ProgressBilling.Status.PAID,
            ),
        ).aggregate(total=Sum("executed_quantity"))["total"] or Decimal("0")

    def perform_update(self, serializer):
        # كمية البند أساس المستخلصات: تخفيضها تحت المنفَّذ يجعل المستخلصات
        # المعتمدة تشير إلى كمية أكبر من كمية المقايسة نفسها.
        new_quantity = serializer.validated_data.get("quantity")
        if new_quantity is not None:
            executed = self._executed(serializer.instance)
            if Decimal(new_quantity) < Decimal(executed):
                raise DRFValidationError(
                    f"لا يمكن تخفيض كمية البند إلى {new_quantity} — المنفَّذ في المستخلصات "
                    f"{executed}. عدّل بالمستخلص بدل المقايسة."
                )
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        executed = self._executed(instance)
        if executed > 0:
            raise DRFValidationError(f"لا يمكن حذف بند مقايسة منفَّذ ({executed}) — له مستخلصات معتمدة.")
        super().perform_destroy(instance)


class SubcontractorViewSet(AuditLogMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "subcontractor"
    audit_fields = SUBCONTRACTOR_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = Subcontractor.objects.select_related("company", "supplier")
    serializer_class = SubcontractorSerializer
    permission_map = C_EDIT

    def perform_destroy(self, instance):
        # مقاول الباطن مرتبط بعقوده بقاعدة CASCADE، وعقوده مرتبطة
        # بشهاداتها ودفعاتها ومحجوزها — فحذفه كان يمحو المستندات كلها
        # ويترك قيودها في الدفتر يتيمة بلا مصدر. الحذف لمقاول لم يُتعاقد
        # معه بعد؛ من له عقود يُوقف (is_active=False) بدل حذفه.
        contracts = SubcontractorContract.objects.filter(subcontractor=instance).count()
        certificates = SubcontractorCertificate.objects.filter(contract__subcontractor=instance).count()
        payments = SubcontractorPayment.objects.filter(contract__subcontractor=instance).count()
        releases = SubcontractorRetentionRelease.objects.filter(contract__subcontractor=instance).count()
        blockers = [
            ("عقود", contracts),
            ("شهادات أعمال", certificates),
            ("دفعات", payments),
            ("صرف محجوز", releases),
        ]
        found = [f"{label} ({count})" for label, count in blockers if count]
        if found:
            raise DRFValidationError(
                "لا يمكن حذف مقاول باطن عليه مستندات: "
                + "، ".join(found)
                + " — حذفه يمحوها ويترك قيودها في الدفتر بلا مصدر. أوقفه (غير نشط) بدل حذفه."
            )
        self.log_audit("delete", instance)
        instance.delete()


class SubcontractorContractViewSet(
    AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    audit_resource_type = "subcontractor_contract"
    audit_fields = SUBCONTRACTOR_CONTRACT_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = SubcontractorContract.objects.select_related("subcontractor", "project", "company").prefetch_related(
        "lines"
    )
    serializer_class = SubcontractorContractSerializer
    permission_map = C_EDIT
    branch_field = "project__branch"
    scope_field = "project"
    scope_label = "المشروع"

    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    def perform_create(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        serializer.save(company=self.get_company(), created_by=self.request.user)
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.status != SubcontractorContract.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف عقد مقاول باطن غير مسودة.")
        self.log_audit("delete", instance)
        instance.delete()


class SubcontractorContractLineViewSet(
    AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    audit_resource_type = "subcontractor_contract_line"
    audit_fields = SUBCONTRACTOR_CONTRACT_LINE_AUDIT_FIELDS
    audit_label_field = "description"
    queryset = SubcontractorContractLine.objects.select_related("contract", "boq_item")
    serializer_class = SubcontractorContractLineSerializer
    permission_map = C_EDIT
    company_field = "contract__company"
    branch_field = "contract__project__branch"
    scope_field = "contract"
    scope_label = "عقد مقاول الباطن"

    def _check_draft(self, contract):
        if contract.status != SubcontractorContract.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل بنود عقد غير مسودة.")

    def perform_create(self, serializer):
        # نطاق الفرع أولًا: عقد فرع آخر يُرفض بنطاقه لا بحالة مسودته.
        self.assert_scope_branch(serializer.validated_data)
        self._check_draft(serializer.validated_data["contract"])
        serializer.save()
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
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


class SubcontractorRetentionReleaseViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """صرف محجوز ضمان مقاول الباطن: الشاشة/الـAPI كانت غائبة فبقي المحجوز
    عالقًا في 2300 بعد انتهاء فترة الضمان. قراءة وإنشاء فقط — الصرف يُرحَّل
    مرة واحدة ولا يُعدَّل ولا يُحذف."""

    queryset = SubcontractorRetentionRelease.objects.select_related(
        "contract", "contract__subcontractor", "branch", "treasury_account"
    ).all()
    serializer_class = SubcontractorRetentionReleaseSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
    }
    http_method_names = ["get", "post", "head", "options"]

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
        contract = serializer.validated_data["contract"]
        assert_branch_in_scope(self, contract.project.branch, "contract", "مشروع العقد")
        release = release_subcontractor_retention(
            company=self.get_company(),
            contract=contract,
            treasury_account=serializer.validated_data["treasury_account"],
            release_date=serializer.validated_data["release_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = release


class SubcontractorPaymentViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SubcontractorPayment.objects.select_related(
        # قيد الدفعة هو قيد حركة الخزينة (post_treasury_transaction)،
        # فيُقرأ من الحركة لا من مصدر مستقل — select_related حتى لا
        # يستعلم الصف عن قيده.
        "contract__subcontractor",
        "branch",
        "treasury_account",
        "treasury_transaction__journal_entry",
    ).all()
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
        # عقد مشروع فرع آخر لا يُدفع عليه بفرع المستخدم: يُرفض قبل الخدمة.
        assert_branch_in_scope(
            self,
            serializer.validated_data["contract"].project.branch,
            "contract",
            "مشروع العقد",
        )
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
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = payment

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف دفعة مقاول باطن مسجلة — اعكسها بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        payment = reverse_subcontractor_payment(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(payment).data)


class SubcontractorCertificateViewSet(_ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SubcontractorCertificate.objects.select_related("contract").all()
    serializer_class = SubcontractorCertificateSerializer
    branch_field = "contract__project__branch"
    scope_field = "contract"
    scope_label = "عقد الشهادة"
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "create": ("contracting", "post"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "approve": ("contracting", "post"),
        "reverse": ("contracting", "reverse"),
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
        self.assert_scope_branch(serializer.validated_data)
        certificate = create_subcontractor_certificate(
            company=self.get_company(),
            contract=serializer.validated_data["contract"],
            certificate_date=serializer.validated_data["certificate_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            # بنود الشهادة تُمرَّر للخدمة: عقد مقاول الباطن ببنود لا تُعتمد
            # شهادته بلا بنود، وكان لا يوجد أي مسار لإدخالها من الشاشة/API.
            lines=serializer.validated_data.get("lines"),
            user=self.request.user,
            branch_scope=write_branch_from_request(self.request),
            tax_rate=serializer.validated_data.get("tax_rate", 0),
            withholding_rate=serializer.validated_data.get("withholding_rate", 0),
        )
        serializer.instance = certificate

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        # المسودة بلا قيد استحقاق: حذفها هو المسار الوحيد لإخراجها من مانع
        # الإقفال (المعتمَدة لها قيد استحقاق ولا تُحذف). كان الحذف مرفوضًا
        # للمسودة أيضًا، فمسودة بتاريخ فترة مقفلة تحبس الإقفال بلا مخرج:
        # لا تُحذف، ولا تُعتمد لأن الاعتماد يرحّل في فترة مقفلة.
        if instance.status != SubcontractorCertificate.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف شهادة معتمَدة — لها قيد استحقاق مرحّل.")
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        certificate = approve_subcontractor_certificate(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(certificate).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        certificate = reverse_subcontractor_certificate(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(certificate).data)


class ProgressBillingViewSet(
    DocumentHistoryMixin, AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "progress_billing"
    audit_resource_type = "progress_billing"
    audit_fields = BILLING_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = ProgressBilling.objects.select_related(
        "project", "contract", "company", "journal_entry"
    ).prefetch_related("lines")
    serializer_class = ProgressBillingSerializer
    branch_field = "project__branch"
    scope_field = "project"
    scope_label = "المشروع"
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "history": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "submit": ("contracting", "post"),
        "approve": ("contracting", "approve"),
        "cancel": ("contracting", "edit"),
        "reverse": ("contracting", "reverse"),
        "collect": ("contracting", "post"),
        "release": ("contracting", "post"),
    }

    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    def perform_create(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        contract = serializer.validated_data.get("contract")
        # مستخلص على عقد بلا نسبة محجوز مرسلة يرث نسبة العقد: الافتراضي ٥٪
        # العام كان يترك محجوزًا أقل من شرط العقد بصمت. الاعتماد يبقى
        # الحارس (يرفض نسبة أقل من نسبة العقد).
        if contract is not None and "retention_rate" not in serializer.validated_data:
            serializer.save(company=self.get_company(), retention_rate=contract.retention_rate)
        else:
            serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف مستخلص غير مسودة — اعكسه بقيد عكسي.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        billing = submit_billing(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        billing = approve_billing(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء مستخلص مسودة/مقدَّم بلا قيد — يخرج من موانع إقفال السنة."""
        billing = cancel_billing(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(billing).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        billing = reverse_billing(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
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
            branch_scope=write_branch_from_request(request),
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
            branch_scope=write_branch_from_request(request),
        )
        return Response(
            RetentionReleaseSerializer(release).data,
            status=status.HTTP_201_CREATED,
        )


class BillingLineViewSet(AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "billing_line"
    audit_fields = BILLING_LINE_AUDIT_FIELDS
    audit_label_field = "description"
    queryset = BillingLine.objects.select_related("billing", "boq_item")
    serializer_class = BillingLineSerializer
    permission_map = C_EDIT
    company_field = "billing__company"
    branch_field = "billing__project__branch"
    scope_field = "billing"
    scope_label = "المستخلص"

    def _check_draft(self, billing):
        if billing.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل سطور مستخلص غير مسودة.")

    def perform_create(self, serializer):
        # نطاق الفرع أولًا: مستخلص فرع آخر يُرفض بنطاقه لا بحالة مسودته.
        self.assert_scope_branch(serializer.validated_data)
        self._check_draft(serializer.validated_data["billing"])
        serializer.save()
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        self._check_draft(serializer.instance.billing)
        # فحص المستخلص الهدف أيضًا: نقل سطر لمستخلص معتمَد كان
        # يغيّر إجماليه (50,000 ← 51,000) من غير قيد.
        self._check_draft(serializer.validated_data.get("billing", serializer.instance.billing))
        before = audit_values(serializer.instance, self.audit_fields)
        serializer.save()
        self.log_audit("update", serializer.instance, before=before)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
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
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = collection

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف تحصيل مسجل — اعكسه بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        collection = reverse_collection(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(collection).data)


class RetentionReleaseViewSet(_ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = RetentionRelease.objects.select_related("billing", "company", "journal_entry").all()
    serializer_class = RetentionReleaseSerializer
    branch_field = "billing__project__branch"
    scope_field = "billing"
    scope_label = "المستخلص"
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
        release = reverse_retention_release(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(release).data)


class MaterialIssueViewSet(
    DocumentHistoryMixin, AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    audit_resource_type = "material_issue"
    history_resource_type = "material_issue"
    audit_fields = MATERIAL_ISSUE_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = MaterialIssue.objects.select_related("project", "branch", "product", "company", "journal_entry").all()
    serializer_class = MaterialIssueSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "history": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "post": ("contracting", "post"),
        "reverse": ("contracting", "reverse"),
        "partial_return": ("contracting", "reverse"),
    }

    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    def perform_create(self, serializer):
        # صرفية المواد كانت تُقبل بفرع أي فرع يرسله المستخدم ولو كان
        # فرعًا آخر أو غير فرع المشروع. الآن: الفرع فرع مشروعها إن لم
        # يُرسل، وإلا فيُملأ من فرع المستخدم ويُرفض فرع آخر (fill_branch)،
        # ويجب أن يطابق فرع المشروع لأن الترحيل يستهلك مخزون الفرع
        # ويكتب التكلفة على المشروع.
        project = serializer.validated_data["project"]
        if "branch" not in serializer.validated_data and project.branch_id is not None:
            serializer.validated_data["branch"] = project.branch
        fill_branch(serializer, self)
        branch = serializer.validated_data["branch"]
        if project.branch_id is not None and project.branch_id != branch.pk:
            raise DRFValidationError({"project": "المشروع تابع لفرع آخر غير فرع الصرفية."})
        serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        # مسودة يمكن تعديل فرعها أو مشروعها: نفس ضوابط الإنشاء، وإلا
        # صار تعديل الصرفية ناقلًا بين الفروع.
        if "branch" in serializer.validated_data:
            fill_branch(serializer, self)
        project = serializer.validated_data.get("project", serializer.instance.project)
        branch = serializer.validated_data.get("branch", serializer.instance.branch)
        if project.branch_id is not None and project.branch_id != branch.pk:
            raise DRFValidationError({"project": "المشروع تابع لفرع آخر غير فرع الصرفية."})
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != MaterialIssue.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف صرفية غير مسودة — اعكسها بقيد عكسي.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        issue = post_material_issue(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(issue).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        issue = reverse_material_issue(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(issue).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="partial-return")
    def partial_return(self, request, pk=None):
        """مرتجع جزئي من صرفية مرحّلة: يُنشأ ويُرحَّل في خطوة واحدة."""
        issue = self.get_object()
        payload = MaterialIssueReturnCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        # الإنشاء والترحيل معاملة واحدة: فشل الترحيل (فترة مقفلة، مخزون،
        # قيد) لا يترك مسودة مرتجع معلّقة لا تُحذف من الواجهة ولا تخفض
        # المتبقي — مستند يبدو كمرتجع ولا يُحتسب.
        with transaction.atomic():
            document = create_material_issue_return(
                company=self.get_company(),
                material_issue=issue,
                quantity=data["quantity"],
                warehouse=data["warehouse"],
                return_date=data.get("return_date") or clock_today(),
                notes=data.get("notes", ""),
                user=request.user,
                branch_scope=write_branch_from_request(request),
            )
            document = post_material_issue_return(
                document.pk,
                company=self.get_company(),
                actor=request.user,
                branch_scope=write_branch_from_request(request),
            )
        issue.refresh_from_db()
        body = MaterialIssueReturnSerializer(document).data
        body["remaining_quantity"] = str(issue.remaining_quantity)
        body["returned_quantity"] = str(issue.returned_quantity)
        return Response(body, status=status.HTTP_201_CREATED)


class ProjectResourceCostViewSet(
    DocumentHistoryMixin, AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """تكاليف العمالة والمعدات على المشاريع (M-024/ب)."""

    audit_resource_type = "project_resource_cost"
    history_resource_type = "project_resource_cost"
    queryset = ProjectResourceCost.objects.select_related(
        "project", "branch", "treasury_account", "cost_center", "company"
    ).all()
    serializer_class = ProjectResourceCostSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "history": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "post": ("contracting", "post"),
        "reverse": ("contracting", "reverse"),
    }

    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    def perform_create(self, serializer):
        project = serializer.validated_data["project"]
        if "branch" not in serializer.validated_data and project.branch_id is not None:
            serializer.validated_data["branch"] = project.branch
        fill_branch(serializer, self)
        branch = serializer.validated_data["branch"]
        if project.branch_id is not None and project.branch_id != branch.pk:
            raise DRFValidationError({"project": "المشروع تابع لفرع آخر غير فرع التكلفة."})
        serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != ProjectResourceCost.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف تكلفة مرحّلة — اعكسها بحركة عكسية.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        cost = post_project_resource_cost(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(cost).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        cost = reverse_project_resource_cost(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(cost).data)


class MaterialLossViewSet(
    DocumentHistoryMixin, AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """إتلاف/فاقد مواد (M-024): إنشاء مسودة ثم ترحيل/عكس عبر الخدمة."""

    audit_resource_type = "material_loss"
    history_resource_type = "material_loss"
    queryset = MaterialLoss.objects.select_related("project", "branch", "product", "company", "journal_entry").all()
    serializer_class = MaterialLossSerializer
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "history": C_READ,
        "create": ("contracting", "create"),
        "update": ("contracting", "edit"),
        "partial_update": ("contracting", "edit"),
        "destroy": ("contracting", "delete"),
        "post": ("contracting", "post"),
        "reverse": ("contracting", "reverse"),
    }

    def get_queryset(self):
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != MaterialLoss.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف مستند مرحّل — اعكسه بقيد عكسي.")
        self.log_audit("delete", instance)
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        loss = post_material_loss(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(loss).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        loss = reverse_material_loss(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(loss).data)


class MaterialIssueReturnViewSet(
    DocumentHistoryMixin, AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """قائمة مرتجعات صرفيات المواد — للقراءة، مع عكس المستند."""

    audit_resource_type = "material_issue_return"
    history_resource_type = "material_issue_return"
    audit_fields = MATERIAL_ISSUE_RETURN_AUDIT_FIELDS
    audit_label_field = "number"
    queryset = MaterialIssueReturn.objects.select_related(
        "company",
        "branch",
        "material_issue",
        "material_issue__project",
        "product",
        "warehouse",
        "journal_entry",
    ).all()
    serializer_class = MaterialIssueReturnSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": C_READ,
        "retrieve": C_READ,
        "history": C_READ,
        # create ممنوع دلاليًا (انظر create أدناه): صلاحية القراءة تكفي
        # للوصول لرد 405 المفهوم بدل 403 غامض — الإجراء لا يُنشئ شيئًا.
        "create": C_READ,
        "reverse": ("contracting", "reverse"),
    }

    def get_queryset(self):
        queryset = self.apply_branch_filter(super().get_queryset())
        issue_id = self.request.query_params.get("material_issue")
        if issue_id:
            queryset = queryset.filter(material_issue_id=issue_id)
        return queryset

    def create(self, request, *args, **kwargs):
        """لا إنشاء مستقل لمرتجع صرفية المواد — يُنشأ من الصرفية نفسها.

        المستند مشتق من الصرفية: فرعه ومخزنه وتفصيل طبقاته كلها من
        حركة الصرف، فطلب إنشاء حر يفتح باب مستند بلا صرفية (نفس عيب
        #136) وكان بيرمي 500 لأن الفرع يُملأ من الصرفية لا من الطلب.
        """
        return Response(
            {
                "detail": (
                    "مرتجع صرفية المواد لا يُنشأ كطلب مستقل — أنشئه من الصرفية نفسها عبر "
                    "/api/contracting/material-issues/{id}/partial-return/."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        document = reverse_material_issue_return(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(document).data)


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
        return filter_by_project(self.request, self.apply_branch_filter(super().get_queryset()))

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
        # مشروع فرع آخر لا يُصرف عليه بفرع المستخدم: يُرفض قبل الخدمة.
        assert_branch_in_scope(
            self,
            serializer.validated_data["project"].branch,
            "project",
            "المشروع",
        )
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
            branch_scope=write_branch_from_request(self.request),
            cost_center=serializer.validated_data.get("cost_center"),
        )
        serializer.instance = expense

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف مصروف مسجل — اعكسه بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        expense = reverse_direct_expense(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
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
        assert_not_treasury_linked(instance)
        if instance.applied_adjustments.exists():
            raise DRFValidationError("البند مستخدم على مستخلصات — لا يُحذف، أوقفه بدلًا من حذفه.")
        self.log_audit("delete", instance)
        instance.delete()


class ContractingInvoiceAdjustmentViewSet(
    AuditLogMixin, _ProjectDocumentBranchMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    audit_resource_type = "contracting_adjustment"
    audit_fields = ADJUSTMENT_AUDIT_FIELDS
    audit_label_field = "name"
    queryset = ContractingInvoiceAdjustment.objects.select_related("billing", "item", "account").all()
    serializer_class = ContractingInvoiceAdjustmentSerializer
    permission_map = C_EDIT
    company_field = "billing__company"
    branch_field = "billing__project__branch"
    scope_field = "billing"
    scope_label = "المستخلص"

    def get_queryset(self):
        qs = super().get_queryset()
        billing = self.request.query_params.get("billing")
        return qs.filter(billing_id=billing) if billing else qs

    def perform_create(self, serializer):
        self.assert_scope_branch(serializer.validated_data)
        # فحص «مسودة» كان على التعديل والحذف فقط: إضافة بند على مستخلص
        # معتمد/مرحّل كانت تغيّر صافيه ومستحقه للتحصيل بلا أي قيد.
        billing = serializer.validated_data.get("billing")
        if billing is None:
            billing_id = self.request.data.get("billing") if hasattr(self.request.data, "get") else None
            if billing_id:
                billing = ProgressBilling.objects.filter(pk=billing_id, company=self.get_company()).first()
        if billing is not None and billing.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن إضافة بند على مستخلص غير مسودة — صافي المستخلص المعتمد لا يتغيّر.")
        serializer.save(company=self.get_company())
        self.log_audit("create", serializer.instance)

    def perform_destroy(self, instance):
        if instance.billing.status != ProgressBilling.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف بند مستخلص غير مسودة.")
        self.log_audit("delete", instance)
        instance.delete()


class ContractAdvanceViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """الدفعات المقدمة على عقود المقاولات — تُقبض على 2140 وتُسترد من المستخلصات."""

    queryset = (
        ContractAdvance.objects.select_related("contract", "contract__project", "treasury_account", "company")
        .prefetch_related("recoveries")
        .all()
    )
    serializer_class = ContractAdvanceSerializer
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
        advance = create_contract_advance(
            company=self.get_company(),
            contract=serializer.validated_data["contract"],
            treasury_account=serializer.validated_data["treasury_account"],
            advance_date=serializer.validated_data["advance_date"],
            amount=serializer.validated_data["amount"],
            recovery_rate=serializer.validated_data.get("recovery_rate"),
            branch=serializer.validated_data.get("branch"),
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = advance

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف دفعة مقدمة مرحّلة — اعكسها بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        advance = reverse_contract_advance(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(advance).data)


class ContractAdvanceRefundViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """رد/تسوية المتبقي من دفعة مقدمة — تصفية 2140 عند إغلاق عقد بمنفَّذ أقل من قيمته."""

    queryset = ContractAdvanceRefund.objects.select_related(
        "advance", "advance__contract", "advance__contract__project", "treasury_account", "treasury_transaction"
    ).all()
    serializer_class = ContractAdvanceRefundSerializer
    # الرد بلا شركة ولا فرع مباشر: الشركة والفرع على الدفعة المقدمة.
    # `CompanyScopedMixin` يفلتر بـ`company` افتراضيًا، والنموذج لا يحمله،
    # فكانت القائمة تقع FieldError/500 قبل أي تصفية فرع.
    company_field = "advance__company"
    branch_field = "advance__branch"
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
        refund = refund_contract_advance(
            serializer.validated_data["advance"].pk,
            company=self.get_company(),
            amount=serializer.validated_data.get("amount"),
            refund_date=serializer.validated_data.get("refund_date"),
            treasury_account=serializer.validated_data.get("treasury_account"),
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = refund

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف مستند رد مسجّل — اعكسه بحركة خزينة عكسية.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        refund = reverse_contract_advance_refund(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(refund).data)


class ContractPenaltySettlementViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """تسويات غرامة التأخير التي تجاوزت قيمة المستخلصات."""

    queryset = ContractPenaltySettlement.objects.select_related(
        "contract", "contract__project", "company", "journal_entry"
    ).all()
    serializer_class = ContractPenaltySettlementSerializer
    # التسوية بلا فرع مباشر: فرعها فرع مشروع عقدها — مستخدم محدود بفرع
    # لا يقرأ تسويات فرع آخر.
    branch_field = "contract__project__branch"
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
        settlement = settle_late_penalty(
            company=self.get_company(),
            contract=serializer.validated_data["contract"],
            settlement_date=serializer.validated_data["settlement_date"],
            amount=serializer.validated_data.get("amount"),
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
            branch_scope=write_branch_from_request(self.request),
        )
        serializer.instance = settlement

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف تسوية مسجلة — اعكسها بقيد عكسي.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        settlement = reverse_late_penalty_settlement(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            branch_scope=write_branch_from_request(request),
        )
        return Response(self.get_serializer(settlement).data)
