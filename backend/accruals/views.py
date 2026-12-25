"""واجهات المصروفات المستحقة والمقدمة — permission_map لموديول accruals."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_treasury_in_branch,
    branch_from_request,
    can_view_all_branches,
)
from permissions.permissions import ModulePermission

from .models import Accrual, AccrualPayment, Amortization, Prepayment
from .serializers import (
    AccrualCreateSerializer,
    AccrualInstallmentsSerializer,
    AccrualPaySerializer,
    AccrualPaymentSerializer,
    AccrualReverseSerializer,
    AccrualSerializer,
    AmortizationSerializer,
    AmortizeMonthSerializer,
    PrepaymentCreateSerializer,
    PrepaymentSerializer,
    PrepaymentTerminateSerializer,
)
from .services import (
    accrual_idempotency_payload_hash,
    accrual_installment_rows,
    accrual_payment_idempotency_payload_hash,
    prepayments_aging,
    prepayments_reconciliation,
    amortize_prepayment,
    pay_accrual,
    record_accrual,
    record_prepayment,
    reverse_accrual,
    reverse_accrual_payment,
    reverse_amortization,
    reverse_prepayment,
    run_amortization,
    set_accrual_installments,
    terminate_prepayment,
)

READ = ("accruals", "view")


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
        except TypeError as exc:
            raise DRFValidationError("بيانات الطلب غير صحيحة.") from exc

    return wrapper


def _require_branch(request):
    """فرع الحركة إلزامي: لا قيد مالي بلا فرع إلا قيد الشركة الواحد.

    مصدر الفرع هو المستخدم (الفرع النشط في الترويسة/الاستعلام أو فرعه)،
    ولا يُقبل None — وإلا خرج القيد بلا فرع فسقط من ميزان كل فرع ولم
    يظهر إلا في ميزان الشركة.
    """
    branch = branch_from_request(request)
    if branch is None:
        raise DRFValidationError({"branch": "اختر الفرع — كل حركة مالية تُسجَّل على فرع."})
    return branch


def _validated(serializer_class, request):
    """حمولة الطلب عبر مسلسل، بلا حاجة إلى سياق كائن.

    الإجراءات التي لا تحمل شركة (عكس، شهر استهلاك، جدول أقساط) تحتاج
    رفض الحقول المجهولة والأنواع الخاطئة بلا تمرير كائن؛ القيمة
    المرجعة validated_data."""
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class AccrualViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Accrual.objects.select_related("expense_account", "company").prefetch_related(
        "payments", "installments__payment_allocations__payment"
    )
    serializer_class = AccrualSerializer
    filter_backends = [SearchFilter]
    search_fields = ["description", "expense_account__name_ar", "expense_account__code"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("accruals", "create"),
        "pay": ("accruals", "post"),
        "reverse": ("accruals", "reverse"),
        "installments": READ,  # POST يُفحص داخل الإجراء (create)
    }

    def get_queryset(self):
        # عزل الفرع في القائمة والتفاصيل: استحقاق فرع آخر لا يظهر
        # لمستخدم محدود بفرع (ولا يُدفع/يُعكس بالمعرّف).
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "record_date")
        # ?ledger_account=: فلتر حساب الدليل من الشاشة (فارغ = كل الحسابات).
        account = self.request.query_params.get("ledger_account")
        if account:
            qs = qs.filter(ledger_account_id=account)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        """تسجيل مصروف مستحق (مدين المصروف / دائن 2120).

        بمفتاح ``idempotency_key`` يُعاد السجل القائم بدل تسجيل ثانٍ: ضغطتان
        على الزر أو إعادة إرسال بعد انقطاع كانتا تنشئان استحقاقين وقيدين —
        مصروفًا والتزامًا مضاعفين. نفس المفتاح ببيانات مختلفة طلب آخر لا
        إعادة إرسال، فيُرفض 409 (نمط CustomerReceipt).
        """
        company = self.get_company()
        # الحمولة تُفحص كمسلسل قبل الخدمة: مبلغ موجب، تاريخ استحقاق مطلوب،
        # وحساب المصروف من شركة الطلب (كان get بلا تضييق).
        serializer = AccrualCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        branch = _require_branch(request)
        key = (data.get("idempotency_key") or "").strip()

        def payload_hash(record_date):
            return accrual_idempotency_payload_hash(
                branch=branch,
                expense_account=data["expense_account"],
                ledger_account=data.get("ledger_account"),
                cost_center=data.get("cost_center"),
                amount=data["amount"],
                description=data.get("description") or "",
                due_date=data["due_date"],
                record_date=record_date,
            )

        def replay_response(existing):
            # تاريخ التسجيل الفارغ في إعادة الإرسال يعني «كما سُجّل»: الشاشة
            # ترسل "" للحقل غير المعبأ، ومقارنته بتاريخ السجل كانت ترفض
            # إعادة الإرسال كاذبًا بأن البيانات مختلفة.
            if existing.idempotency_payload_hash != payload_hash(data.get("record_date") or existing.record_date):
                return Response(
                    {
                        "detail": "مفتاح عدم التكرار مستخدم لاستحقاق آخر ببيانات مختلفة — "
                        "استخدم مفتاحًا جديدًا للتسجيل الجديد، أو أعد الإرسال بنفس البيانات."
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)

        if key:
            existing = Accrual.objects.filter(company=company, idempotency_key=key).first()
            if existing is not None:
                return replay_response(existing)
        try:
            # كتلة ذرية هنا لا في الخدمة: سباق المفتاح يظهر كـIntegrityError
            # عند الالتزام، فنلتقطه ونعيد السجل الذي نجح بدل 500.
            with transaction.atomic():
                accrual = record_accrual(
                    company=company,
                    expense_account=data["expense_account"],
                    amount=data["amount"],
                    description=data.get("description") or "",
                    due_date=data["due_date"],
                    record_date=data.get("record_date"),
                    created_by=request.user,
                    branch=branch,
                    ledger_account=data.get("ledger_account"),
                    cost_center=data.get("cost_center"),
                    idempotency_key=key,
                    idempotency_payload_hash=payload_hash(data.get("record_date")) if key else "",
                )
        except IntegrityError:
            existing = Accrual.objects.filter(company=company, idempotency_key=key).first() if key else None
            if existing is None:
                raise
            return replay_response(existing)
        return Response(self.get_serializer(accrual).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """دفع (جزئي أو كامل) من الاستحقاق — مدين 2120 / دائن الخزينة.

        بمفتاح ``idempotency_key`` يُعاد السجل القائم: ضغطتان على «دفع»
        كانتا تصرفان المبلغ مرتين من الخزينة.
        """
        accrual = self.get_object()
        serializer = AccrualPaySerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        treasury_account = data["treasury_account"]
        # نطاق الفرع: مستخدم محدود بفرع لا يدفع استحقاقًا من خزينة فرع
        # آخر ولو عرف رقم حسابها (نفس قاعدة الخزينة والعهد والنثريات).
        assert_treasury_in_branch(treasury_account, branch_from_request(request))
        key = (data.get("idempotency_key") or "").strip()

        def payload_hash(payment_date):
            return accrual_payment_idempotency_payload_hash(
                accrual=accrual.pk,
                treasury_account=treasury_account,
                amount=data["amount"],
                payment_date=payment_date,
            )

        def replay_response(existing):
            if existing.idempotency_payload_hash != payload_hash(data.get("payment_date") or existing.payment_date):
                return Response(
                    {
                        "detail": "مفتاح عدم التكرار مستخدم لدفعة أخرى ببيانات مختلفة — "
                        "استخدم مفتاحًا جديدًا، أو أعد الإرسال بنفس البيانات."
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(AccrualPaymentSerializer(existing).data, status=status.HTTP_200_OK)

        if key:
            existing = AccrualPayment.objects.filter(company=accrual.company, idempotency_key=key).first()
            if existing is not None:
                return replay_response(existing)
        try:
            with transaction.atomic():
                payment = pay_accrual(
                    accrual,
                    treasury_account=treasury_account,
                    amount=data["amount"],
                    payment_date=data.get("payment_date"),
                    created_by=request.user,
                    branch=branch_from_request(request),
                    idempotency_key=key,
                    idempotency_payload_hash=payload_hash(data.get("payment_date")) if key else "",
                )
        except IntegrityError:
            existing = (
                AccrualPayment.objects.filter(company=accrual.company, idempotency_key=key).first() if key else None
            )
            if existing is None:
                raise
            return replay_response(existing)
        return Response(AccrualPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسجيل استحقاق بلا دفعات (عكس قيد التسجيل)."""
        accrual = self.get_object()
        data = _validated(AccrualReverseSerializer, request)
        accrual = reverse_accrual(
            accrual.pk,
            actor=request.user,
            reversal_date=data.get("reversal_date") or data.get("entry_date") or None,
        )
        return Response(self.get_serializer(accrual).data)

    @_service_error
    @action(detail=True, methods=["get", "post"], url_path="installments")
    def installments(self, request, pk=None):
        """جدول الأقساط: GET عرض، POST ضبط/استبدال (مجموعه = الإجمالي)."""
        accrual = self.get_object()
        if request.method == "POST":
            from permissions.services import user_has_permission

            if not user_has_permission(request.user, accrual.company, "accruals", "create"):
                return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
            data = _validated(AccrualInstallmentsSerializer, request)
            set_accrual_installments(accrual, data["installments"], actor=request.user)
            accrual.refresh_from_db()
        return Response(
            {
                "accrual": accrual.pk,
                "amount": str(accrual.amount),
                "paid_amount": str(accrual.paid_amount),
                "remaining_balance": str(accrual.remaining_balance),
                "installments": accrual_installment_rows(accrual),
            },
            status=status.HTTP_201_CREATED if request.method == "POST" else status.HTTP_200_OK,
        )


class AccrualPaymentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AccrualPayment.objects.select_related("accrual", "treasury_account", "company")
    serializer_class = AccrualPaymentSerializer
    # الدفعة فرعُها فرعُ حساب الخزينة الذي صُرفت منه: قائمة وسجلًا
    # وعكسًا. بلا هذا النطاق كان محاسب فرع يقرأ دفعات فرع آخر
    # ويعكسها (وقد كانت الواجهة شركةً فقط).
    branch_field = "treasury_account__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("accruals", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس دفعة استحقاق (حركة خزينة مقابلة)."""
        payment = self.get_object()
        payment = reverse_accrual_payment(payment.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(payment).data)


IDEMPOTENT_PREPAYMENT_FIELDS = (
    ("total_amount", "المبلغ"),
    ("months", "عدد الشهور"),
    ("start_month", "شهر البداية"),
    ("record_date", "تاريخ الدفع"),
    ("expense_account", "حساب المصروف"),
    ("ledger_account", "حساب الدليل"),
    ("treasury_account", "حساب الخزينة"),
    ("supplier", "المورّد"),
    ("currency", "العملة"),
    ("cost_center", "مركز التكلفة"),
    ("tax_amount", "الضريبة"),
    ("tax_account", "حساب الضريبة"),
    ("proration_start_date", "بداية التناسب"),
    ("description", "البيان"),
)


def _assert_same_idempotent_payload(existing, data):
    """نفس مفتاح عدم التكرار لا يُقبل إلا بنفس البيانات.

    إعادة الإرسال الحقيقية (ضغطتان، إعادة محاولة بعد انقطاع) تحمل نفس
    الحقول فتُعيد السجل القائم كما هو. اختلاف أي حقل مالي أو مرجعي يعني
    طلبًا آخر بالمفتاح نفسه، وإعادة السجل القديم كانت تُسقط الطلب الجديد
    بصمت. الرسالة تسمّي الحقول المختلفة فيصحّح المستخدم المفتاح.
    """
    changed = []
    foreign_keys = {
        "expense_account",
        "ledger_account",
        "treasury_account",
        "supplier",
        "currency",
        "cost_center",
        "tax_account",
    }
    for field, label in IDEMPOTENT_PREPAYMENT_FIELDS:
        # الحقل غير المرسل يعني «الافتراضي» (حساب دليل مشتق، عملة الشركة…)
        # فلا يُقارن بقيمة محسوبة في السجل القائم.
        if field not in data:
            continue
        sent = data.get(field)
        if field in foreign_keys:
            sent = getattr(sent, "pk", None)
            current = getattr(existing, f"{field}_id", None)
        else:
            current = getattr(existing, field, None)
        # التاريخ غير المرسل يعني «اليوم» (الخدمة تشتقه)، فلا يُقارن بتاريخ
        # محسوب في السجل القائم: إعادة الإرسال بشاشة لا ترسل record_date
        # كانت تُرفض كاذبًا بأن البيانات مختلفة.
        if sent is None and field in {"record_date", "proration_start_date"}:
            continue
        if field == "tax_amount" and sent is None:
            sent = 0
        if field == "description":
            sent = (sent or "").strip()
            current = (current or "").strip()
        if sent is None and current is None:
            continue
        if sent != current:
            changed.append(label)
    if changed:
        raise DRFValidationError(
            "مفتاح عدم التكرار مستخدم لمصروف مقدم آخر ببيانات مختلفة ("
            + "، ".join(changed)
            + "). استخدم مفتاحًا جديدًا للتسجيل الجديد، أو أعد الإرسال بنفس البيانات."
        )


class PrepaymentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Prepayment.objects.select_related("expense_account", "treasury_account", "company").prefetch_related(
        "amortizations"
    )
    serializer_class = PrepaymentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["description", "expense_account__name_ar", "expense_account__code"]
    http_method_names = ["get", "post", "head", "options"]
    # المقدم فرعُه فرعُ الخزينة التي صُرف منها: قراءةً وعكسًا واستهلاكًا.
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("accruals", "create"),
        "amortize": ("accruals", "post"),
        "schedule": READ,
        "reconciliation": READ,
        "aging": READ,
        "reverse": ("accruals", "reverse"),
        "terminate": ("accruals", "post"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "record_date")
        # ?ledger_account=: فلتر حساب الدليل من الشاشة (فارغ = كل الحسابات).
        account = self.request.query_params.get("ledger_account")
        if account:
            qs = qs.filter(ledger_account_id=account)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        """تسجيل مصروف مقدم (مدين 1300 / دائن الخزينة).

        بمفتاح ``idempotency_key`` يُعاد السجل القائم بدل تسجيل ثانٍ: ضغطتان
        على الزر كانتا تنشئان مصروفين مقدمين وحركتي خزينة، ويصعب تمييز
        الصف الصحيح بعدها.
        """
        company = self.get_company()
        serializer = PrepaymentCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        key = (data.get("idempotency_key") or "").strip()
        if key:
            existing = Prepayment.objects.filter(company=company, idempotency_key=key).first()
            if existing is not None:
                # نفس المفتاح ببيانات مختلفة = طلب آخر أُرسل بالخطأ بنفس
                # المفتاح، لا إعادة إرسال: إعادة السجل القديم كانت تُخفي
                # المقدم الجديد بصمت (L: مفتاح عدم التكرار يتجاهل اختلاف
                # البيانات). نرفض ونسمّي الحقول المختلفة.
                _assert_same_idempotent_payload(existing, data)
                return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
        treasury_account = data["treasury_account"]
        # نطاق الفرع: صرف المصروف المقدم من خزينة فرع آخر مرفوض لمستخدم
        # محدود بفرع.
        branch = _require_branch(request)
        assert_treasury_in_branch(treasury_account, branch)
        try:
            prep = self._record(company, data, treasury_account, branch, request, key)
        except IntegrityError:
            # سباق: طلبان بنفس المفتاح في اللحظة نفسها — القيد الفريد يمنع
            # الثاني، فنعيد السجل الذي نجح بدل 500. البيانات سليمة أصلاً
            # (المعاملة تراجعت)، لكن المستخدم يجب أن يرى نجاحًا لا خطأ.
            existing = Prepayment.objects.filter(company=company, idempotency_key=key).first()
            if existing is None:
                raise
            # نفس فحص المسار العادي: طلب بنفس المفتاح وبيانات مختلفة ليس
            # إعادة إرسال، وإعادة السجل القائم هنا كانت تُسقط الطلب الجديد
            # بصمت (سباق: كلٌّ مرّ من الفحص الأول قبل أن يلتزم الآخر).
            _assert_same_idempotent_payload(existing, data)
            return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
        return Response(self.get_serializer(prep).data, status=status.HTTP_201_CREATED)

    def _record(self, company, data, treasury_account, branch, request, key):
        return record_prepayment(
            company=company,
            expense_account=data["expense_account"],
            total_amount=data["total_amount"],
            months=data["months"],
            start_month=data["start_month"],
            description=data.get("description") or "",
            treasury_account=treasury_account,
            record_date=data.get("record_date"),
            created_by=request.user,
            branch=branch,
            ledger_account=data.get("ledger_account"),
            supplier=data.get("supplier"),
            currency=data.get("currency"),
            proration_start_date=data.get("proration_start_date"),
            idempotency_key=key,
            cost_center=data.get("cost_center"),
            tax_amount=data.get("tax_amount") or 0,
            tax_account=data.get("tax_account"),
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def amortize(self, request, pk=None):
        """استهلاك شهر واحد من المصروف المقدم."""
        prep = self.get_object()
        data = _validated(AmortizeMonthSerializer, request)
        row = amortize_prepayment(
            prep,
            data["year"],
            data["month"],
            created_by=request.user,
            branch=branch_from_request(request),
        )
        return Response(AmortizationSerializer(row).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def schedule(self, request, pk=None):
        """جدول الاستهلاك شهرًا بشهر (المبلغ + هل استُهلك)."""
        prep = self.get_object()
        return Response(
            {
                "prepayment": prep.id,
                "total_amount": str(prep.total_amount),
                "months": prep.months,
                "months_amortized": prep.months_amortized,
                "remaining_balance": str(prep.remaining_balance),
                "schedule": prep.schedule(),
            }
        )

    @_service_error
    @action(detail=False, methods=["get"], url_path="reconciliation")
    def reconciliation(self, request):
        """مطابقة المقدمات: المدفوع/المستهلك/المتبقي مقابل دفتر الأصل (1300).

        تقرير شركة لا تقرير فرع: بلا تصفية صفوف حتى تساوي الإجماليات، ومتاح
        لمن يرى كل الفروع فقط (محاسب/مالك) — مستخدم فرع لا يرى مطابقة شركة.
        """
        company = self.get_company()
        if not can_view_all_branches(request.user, company):
            return Response(
                {"detail": "تقرير مطابقة المقدمات متاح لمن يرى كل الفروع — راجع مدير النظام."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(prepayments_reconciliation(company))

    @action(detail=False, methods=["get"], url_path="aging")
    def aging(self, request):
        """أعمار المقدمات وفصل المتداول/غير المتداول — تقرير شركة."""
        company = self.get_company()
        if not can_view_all_branches(request.user, company):
            return Response(
                {"detail": "تقرير أعمار المقدمات متاح لمن يرى كل الفروع — راجع مدير النظام."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(prepayments_aging(company))

    @_service_error
    @action(detail=True, methods=["post"])
    def terminate(self, request, pk=None):
        """إنهاء مبكر: رد ما ردّه المورّد + شطب المتبقي على حساب المصروف.

        الجسم: {"termination_date": "2026-12-20", "refund_amount": 4000,
        "treasury_account": 3, "write_off": true, "reason": "..."}.
        """
        prep = self.get_object()
        data = _validated(PrepaymentTerminateSerializer, request)
        prep = terminate_prepayment(
            prep.pk,
            termination_date=data["termination_date"],
            refund_amount=data.get("refund_amount") or 0,
            treasury_account=data.get("treasury_account"),
            write_off=data.get("write_off", True),
            reason=data.get("reason") or "",
            actor=request.user,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(prep).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس تسجيل مصروف مقدم بلا أقساط (حركة خزينة مقابلة)."""
        prep = self.get_object()
        prep = reverse_prepayment(prep.pk, actor=request.user, branch=branch_from_request(request))
        return Response(self.get_serializer(prep).data)


class AmortizationViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Amortization.objects.select_related("prepayment", "company", "journal_entry")
    serializer_class = AmortizationSerializer
    # القسط فرعُه فرعُ خزينة مقدمه (عبر المصروف المقدم).
    branch_field = "prepayment__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": ("accruals", "reverse"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس قسط استهلاك (عكس قيد القسط)."""
        row = self.get_object()
        data = _validated(AccrualReverseSerializer, request)
        row = reverse_amortization(
            row.pk,
            actor=request.user,
            reversal_date=data.get("reversal_date") or data.get("entry_date") or None,
            branch=branch_from_request(request),
        )
        return Response(self.get_serializer(row).data)


class AmortizationRunView(APIView):
    """تشغيل استهلاك شهر لكل المصروفات المقدمة النشطة."""

    permission_classes = [ModulePermission]
    required_permission = ("accruals", "post")

    @_service_error
    def post(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "حدد الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        data = _validated(AmortizeMonthSerializer, request)
        result = run_amortization(
            company,
            data["year"],
            data["month"],
            user=request.user,
            branch=branch_from_request(request),
        )
        return Response(result)
