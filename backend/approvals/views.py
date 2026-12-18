"""واجهات الاعتمادات المالية: سياسة الخصم + طلبات الاعتماد العامة."""

from decimal import Decimal, InvalidOperation

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import CompanyScopedMixin, branch_from_request

from .models import DiscountApprovalPolicy, FinancialApprovalRequest
from .serializers import (
    DiscountApprovalPolicySerializer,
    FinancialApprovalRequestSerializer,
)
from .services import (
    DISCOUNT_POLICY_AUDIT_FIELDS,
    approval_branch_q,
    cancel_approval_request,
    approval_request_snapshot,
    approve_approval_request,
    create_approval_request,
    delete_approval_request_draft,
    discount_policy_snapshot,
    log_approval_request_update,
    log_discount_policy_change,
    reject_approval_request,
    submit_approval_request,
)

VIEW = ("approvals", "view")
CREATE = ("approvals", "create")
EDIT = ("approvals", "edit")
DELETE = ("approvals", "delete")
APPROVE = ("approvals", "approve")


# أنواع المستندات بلا حقل خصم في النظام — حدودها متجاهَلة (16 ديسمبر 2026).
DISCOUNT_POLICY_IGNORED_FIELDS = (
    "purchase_max_discount_pct",
    "purchase_max_discount_amount",
    "order_max_discount_pct",
    "order_max_discount_amount",
    "payment_max_discount_pct",
    "payment_max_discount_amount",
)


def _as_decimal(value):
    """قيمة حد الخصم Decimal أو None (بلا حد)."""
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _raised_limits(policy, validated) -> dict:
    """الحدود التي يرتفع بها الطلب عن السياسة الحالية.

    الرفع = رقم أكبر، أو إزالة حد (None = بلا حد). الخفض والمساواة
    والإبقاء على None ليس رفعًا.
    """
    raised = {}
    for field in DISCOUNT_POLICY_AUDIT_FIELDS:
        if field not in validated:
            continue
        new_value = validated[field]
        old_value = getattr(policy, field)
        if field == "is_active":
            # تفعيل السياسة بعد تعطيلها يفعّل حدودًا كانت معطّلة، وهو
            # تضييق لا رفع — ولا يحتاج اعتمادًا.
            continue
        new_dec = _as_decimal(new_value)
        old_dec = _as_decimal(old_value)
        if new_dec is None and old_dec is not None:
            raised[field] = None
        elif new_dec is not None and (old_dec is None or new_dec > old_dec):
            raised[field] = new_dec
    return raised


class DiscountPolicyView(APIView):
    """سياسة الخصم للشركة (سجل واحد): GET للعرض، PUT للإنشاء/التعديل."""

    required_permission = VIEW

    def get(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        policy = DiscountApprovalPolicy.objects.filter(company=company).first()
        if policy is None:
            return Response(None, status=status.HTTP_200_OK)
        return Response(DiscountApprovalPolicySerializer(policy).data)

    def put(self, request):
        from core.permissions import company_from_request
        from permissions.services import permission_is_company_wide

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        # سياسة الخصم حدودٌ على الشركة كلها (كل الفروع) — دور فرعي لا يعدّلها
        # ولو حمل approvals:edit داخل فرعه.
        if not permission_is_company_wide(request.user, company, "approvals", "edit"):
            return Response(
                {"detail": "سياسة الخصم على مستوى الشركة كلها — تعديلها يحتاج صلاحية approvals:edit من دور عام."},
                status=status.HTTP_403_FORBIDDEN,
            )
        policy = DiscountApprovalPolicy.objects.filter(company=company).first()
        # حدود الخصم تحدد متى يلزم اعتماد — تعديلها يُسجل قبل الحفظ وبعده.
        before = discount_policy_snapshot(policy) if policy is not None else None
        # 16 ديسمبر 2026: فاتورة الشراء وأمر الشراء ودفعة المورد **بلا حقل
        # خصم في النظام**، فحدود الخصم الخاصة بها مخفية في الشاشة ومتجاهَلة
        # هنا حتى لو أُرسلت في الـAPI — إعداد يبدو حاميًا وهو لا يحظر شيئًا
        # أسوأ من غيابه. الأعمدة تبقى في القاعدة بلا حذف ولا فقد بيانات،
        # وتعود فعّالة يوم يصبح لهذه المستندات خصم فعلي.
        payload = {key: value for key, value in request.data.items() if key not in DISCOUNT_POLICY_IGNORED_FIELDS}
        serializer = DiscountApprovalPolicySerializer(policy, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        # رفع حد الخصم يفتح صلاحية على الشركة كلها: يمر على بوابة فصل
        # المهام (اعتماد مستخدم آخر) بدل أن يرفعه المستخدم وينتفع به ثم
        # يعيده. خفض الحد أو إنشاء أول سياسة (تضييق) لا يحتاج اعتمادًا.
        raised = _raised_limits(policy, serializer.validated_data) if policy is not None else {}
        if raised:
            from .services import request_discount_policy_change

            try:
                approval = request_discount_policy_change(
                    company, raised, user=request.user, reason=request.data.get("reason") or ""
                )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            return Response(
                {
                    "detail": "رفع حد الخصم يحتاج اعتماد مستخدم آخر — أُنشئ طلب اعتماد على السياسة.",
                    "approval_request": FinancialApprovalRequestSerializer(approval).data,
                    "proposed": raised,
                },
                status=status.HTTP_202_ACCEPTED,
            )
        serializer.save(company=company, updated_by=request.user)
        log_discount_policy_change(serializer.instance, user=request.user, before=before)
        return Response(serializer.data)


class FinancialApprovalRequestViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = FinancialApprovalRequest.objects.select_related("requested_by", "approved_by").all()
    serializer_class = FinancialApprovalRequestSerializer
    permission_map = {
        "list": VIEW,
        "retrieve": VIEW,
        "create": CREATE,
        "update": EDIT,
        "partial_update": EDIT,
        "destroy": DELETE,
        "submit": CREATE,
        "approve": APPROVE,
        "reject": APPROVE,
        # الإلغاء متاح للمنشئ أيضًا: صلاحية العرض تكفي، والحارس في الخدمة
        # (منشئ الطلب أو معتمِد يملك approvals:approve).
        "cancel": VIEW,
    }

    def get_queryset(self):
        from core.list_filters import filter_by_status

        qs = super().get_queryset()
        # نطاق الفرع: مستخدم محدود بفرع لا يرى ولا يعتمد طلبًا على مستند
        # فرع آخر (وإلا صارت بوابة الاعتماد نفسها منفذًا بين الفروع).
        branch = branch_from_request(self.request)
        if branch is not None:
            qs = qs.filter(approval_branch_q(branch))
        qs = filter_by_status(qs, self.request)
        doc_type = self.request.query_params.get("doc_type")
        if doc_type:
            qs = qs.filter(doc_type=doc_type)
        number = self.request.query_params.get("number")
        if number:
            qs = qs.filter(document_number__icontains=number)
        return qs

    def create(self, request, *args, **kwargs):
        """إنشاء طلب اعتماد مسودة على مستند: {doc_type, document_id,
        reason, requested_amount?} — اللقطة والخصم من المستند نفسه."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            document_id = int(request.data.get("document_id", ""))
        except (TypeError, ValueError):
            return Response({"detail": "معرّف المستند غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        doc_type = request.data.get("doc_type", "")
        if doc_type not in FinancialApprovalRequest.DocType.values:
            return Response({"detail": "نوع المستند غير معروف."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            req = create_approval_request(
                company,
                doc_type=doc_type,
                document_id=document_id,
                user=request.user,
                reason=request.data.get("reason", ""),
                requested_amount=request.data.get("requested_amount"),
                branch=branch_from_request(request),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """تعديل المسودة فقط: السبب والمبلغ المطلوب."""
        # القفل قبل فحص الحالة: التعديل كان يفحص «مسودة» على نسخة غير
        # مقفولة ثم يحفظ، فطلب أُرسل للاعتماد بين الفحص والحفظ يُعدَّل وهو
        # PENDING (سباق submit/edit).
        from django.db import transaction

        from .models import FinancialApprovalRequest

        with transaction.atomic():
            instance = FinancialApprovalRequest.objects.select_for_update().get(pk=self.get_object().pk)
            if instance.status != FinancialApprovalRequest.Status.DRAFT:
                return Response({"detail": "لا يمكن تعديل طلب ليس في حالة مسودة."}, status=status.HTTP_400_BAD_REQUEST)
            # المسودة ملك منشئها: معتمِد يعدّل مسودة غيره ثم يعتمدها يمرّر
            # منع الاعتماد الذاتي بالاسم — القيم من يده والاسم اسم غيره.
            if instance.requested_by_id not in (None, request.user.pk):
                return Response(
                    {"detail": "مسودة طلب الاعتماد ملك منشئها — لا يعدّلها غيره."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            response = self._apply_update(request, instance)
        return response

    def _apply_update(self, request, instance):
        allowed = {"reason", "requested_amount"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        if "requested_amount" in data:
            from .services import parse_requested_amount, resolve_document

            # نفس تحقق الإنشاء (parse_requested_amount): NaN و«1e999999»
            # والمبلغ السالب كانت ترفع 500 في تعديل المسودة، والمبلغ
            # الصفري/الميت كان يمرّ. القاعدة واحدة في المكانين.
            try:
                _, _, total, _, _ = resolve_document(instance.company, instance.doc_type, instance.document_id)
                data["requested_amount"] = parse_requested_amount(data["requested_amount"], total=total)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(instance, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        # أثر التعديل: القيم القديمة والجديدة من الطلب نفسه، قبل الحفظ
        # وبعده — داخل معاملة الطلب نفسها (ATOMIC_REQUESTS).
        before = approval_request_snapshot(instance)
        serializer.save()
        log_approval_request_update(instance, user=request.user, before=before)
        return Response(self.get_serializer(instance).data)

    def destroy(self, request, *args, **kwargs):
        """حذف المسودة فقط — بحدث تدقيق يحفظ من حذف وبيانات الطلب."""
        instance = self.get_object()
        try:
            delete_approval_request_draft(instance, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        req = self.get_object()
        try:
            submit_approval_request(req, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        req = self.get_object()
        try:
            approve_approval_request(req, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء طلب معلّق — منشئه أو معتمِد، بسبب مسجّل في التدقيق."""
        req = self.get_object()
        try:
            cancel_approval_request(req, user=request.user, reason=request.data.get("reason", ""))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        req = self.get_object()
        try:
            reject_approval_request(
                req,
                user=request.user,
                reason=request.data.get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)
