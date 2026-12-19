"""واجهات الاعتمادات المالية: سياسة الخصم + طلبات الاعتماد العامة."""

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
    approval_branch_q,
    approval_request_snapshot,
    approve_approval_request,
    cancel_approval_request,
    create_approval_request,
    delete_approval_request_draft,
    discount_policy_snapshot,
    document_branch,
    log_approval_request_update,
    log_discount_policy_change,
    parse_requested_amount,
    reject_approval_request,
    resolve_document,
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
        "cancel": CREATE,
        "approve": APPROVE,
        "reject": APPROVE,
    }

    def get_queryset(self):
        from core.list_filters import filter_by_status

        qs = super().get_queryset()
        # نطاق الفرع: مستخدم محدود بفرع لا يرى ولا يعتمد طلبًا على مستند
        # فرع آخر (وإلا صارت بوابة الاعتماد نفسها منفذًا بين الفروع).
        branch = branch_from_request(self.request)
        if branch is not None:
            # منشئ الطلب يرى طلبه دائمًا: نطاق الفرع يقيّد ما يراه الآخرون،
            # لا أن يصير منشئ المستند أعمى عن طلبه (ورفض إلغائه بـ403).
            from django.db.models import Q

            qs = qs.filter(Q(approval_branch_q(branch)) | Q(requested_by=self.request.user))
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

    def _is_own_draft(self, request, instance) -> bool:
        """المسودة ملك منشئها: تعديلها أو إرسالها ليس لأي حامل صلاحية.

        بلا هذا الحارس كان أي حامل approvals:edit يعدّل مسودة غيره (المبلغ
        والسبب) ثم يرسلها، وكان المعتمِد يعدّل مسودة منشئ آخر ثم يعتمدها
        فيمرّ منع الاعتماد الذاتي بالاسم فقط — الحارس يقارن منشئ الطلب
        بالمعتمِد، لا من كتب في المسودة. المسودة ليست مستندًا محاسبيًا بعد،
        فحصرها على منشئها لا يمنع أحدًا من إنجاز عمل: ينشئ طلبه بنفسه.
        """
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            return False
        if getattr(user, "is_superuser", False):
            return True
        return instance.requested_by_id is not None and instance.requested_by_id == user.pk

    def update(self, request, *args, **kwargs):
        """تعديل المسودة فقط: السبب والمبلغ المطلوب — ومنشئها وحده."""
        # القفل قبل فحص الحالة: التعديل كان يفحص «مسودة» على نسخة غير
        # مقفولة ثم يحفظ، فطلب أُرسل للاعتماد بين الفحص والحفظ يُعدَّل وهو
        # PENDING (سباق submit/edit).
        from django.db import transaction

        from .models import FinancialApprovalRequest

        with transaction.atomic():
            instance = FinancialApprovalRequest.objects.select_for_update().get(pk=self.get_object().pk)
            if instance.status != FinancialApprovalRequest.Status.DRAFT:
                return Response({"detail": "لا يمكن تعديل طلب ليس في حالة مسودة."}, status=status.HTTP_400_BAD_REQUEST)
            if not self._is_own_draft(request, instance):
                return Response(
                    {"detail": "طلب الاعتماد ملك منشئه — لا يعدّل مسودة غيره إلا منشئها."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            response = self._apply_update(request, instance)
        return response

    def _apply_update(self, request, instance):
        allowed = {"reason", "requested_amount"}
        data = {k: v for k, v in request.data.items() if k in allowed}
        if "requested_amount" in data:
            # نفس تحليل مبلغ الإنشاء بالضبط: Decimal("NaN") يمرّ من التحويل
            # ثم تنفجر مقارنته بـtotal بـ500، و"1e999999" منتهٍ لكن حفظه
            # في decimal(15,2) يفشل بـ500. الدالة ترد 400 برسالة مفهومة.
            try:
                _, _, total, _, _ = resolve_document(instance.company, instance.doc_type, instance.document_id)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            try:
                parse_requested_amount(data["requested_amount"], total=total)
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

    def _assert_branch_scope_for_decision(self, request, req):
        """مستند بلا فرع لا يعتمده معتمِد مقيّد بفرع.

        مستند بلا فرع (قديم أو قيد شركة) يظهر في كل الفروع، فكان معتمِد
        فرع واحد يعتمد مبلغًا على مستوى الشركة كلها من داخل فرعه. صاحب
        صلاحية «كل الفروع» وحده يقرر في مستند بلا فرع.
        """
        from rest_framework.exceptions import PermissionDenied

        from core.permissions import can_view_all_branches

        branch = branch_from_request(request)
        if branch is None:
            return
        try:
            doc, _snapshot, _total, _pct, _amount = resolve_document(req.company, req.doc_type, req.document_id)
        except ValueError:
            return
        if document_branch(doc, req.doc_type) is not None:
            return
        if can_view_all_branches(request.user, req.company):
            return
        raise PermissionDenied(
            "المستند بلا فرع (على مستوى الشركة) — اعتماده يحتاج صلاحية «كل الفروع»؛ اطلب من مدير الشركة قراره."
        )

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        req = self.get_object()
        if not self._is_own_draft(request, req):
            return Response(
                {"detail": "إرسال طلب الاعتماد للاعتماد من عمل منشئه وحده."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            submit_approval_request(req, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء طلب مسودة/معلَّق — منشئه أو حامل صلاحية الاعتماد، بسبب مكتوب."""
        req = self.get_object()
        try:
            cancel_approval_request(
                req,
                user=request.user,
                reason=request.data.get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        req = self.get_object()
        self._assert_branch_scope_for_decision(request, req)
        try:
            approve_approval_request(req, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        req = self.get_object()
        self._assert_branch_scope_for_decision(request, req)
        try:
            reject_approval_request(
                req,
                user=request.user,
                reason=request.data.get("reason", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(req).data)
