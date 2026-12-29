"""واجهات الخزينة: الحسابات والحركات (الحركة ترحّل قيدًا)."""

from decimal import Decimal

from core.document_guards import assert_not_treasury_linked
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.decorators import action
from rest_framework.response import Response

from accounting.models import ChartOfAccount
from audit.services import log_model_change
from core.list_filters import filter_by_date_range, filter_by_status
from django.db.models import Q

from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_treasury_in_branch,
    can_view_all_branches,
)

from core.confirmations import negative_treasury_confirmed

from .models import (
    TreasuryAccount,
    TreasuryDailyClosing,
    TreasuryFxTransaction,
    TreasuryTransaction,
    TreasuryTransfer,
)
from .serializers import (
    TreasuryAccountOpeningDateSerializer,
    TreasuryDailyClosingCreateSerializer,
    TreasuryDailyClosingSerializer,
    TreasuryAccountSerializer,
    TreasuryFxPreviewSerializer,
    UnrealizedAsOfSerializer,
    TreasuryFxTransactionSerializer,
    TreasuryTransactionSerializer,
    TreasuryTransferSerializer,
    TreasuryTransactionCreateSerializer,
    TreasuryTransferCreateSerializer,
    TreasuryFxCreateSerializer,
)
from .daily_closing import close_treasury_day, preview_treasury_day, reverse_treasury_daily_closing
from .services import (
    TreasuryLinkError,
    assert_manual_counterpart_allowed,
    _require_date,
    create_treasury_transfer_draft,
    post_existing_treasury_transfer,
    default_opening_entry_date,
    post_treasury_opening,
    post_treasury_fx,
    post_treasury_transaction,
    post_treasury_transfer,
    post_unrealized_fx,
    preview_treasury_fx,
    create_treasury_fx,
    reverse_treasury_fx,
    settle_closed_fx_position,
    unrealized_fx_summary,
    reverse_treasury_transfer,
    treasury_reconciliation,
    weekly_negative_treasury_report,
    validate_treasury_account_links,
    validate_treasury_account_relink,
)


class _NoBranch:
    """نطاق فارغ: مستخدم محدود بلا فرع لا يرى أي فرع."""

    pk = -1


def _validated(serializer_class, request, context=None):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورفض الحقول المجهولة."""
    serializer = serializer_class(data=request.data, context=context or {})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


_CONFIRM_VALUES = {
    "1": True,
    "true": True,
    "yes": True,
    "on": True,
    "0": False,
    "false": False,
    "no": False,
}


def _confirmation_flag(request, key="confirm_negative_treasury"):
    """علم تأكيد من الطلب: True/False/None، وأي قيمة غريبة تُرفض 400.

    مسلسل Boolean في DRF يُسقط بعض القيم الغريبة إلى None بدل رفضها،
    فقيمة مثل "ربما" كانت تمرّ كأنها «لا تأكيد». هنا التحقق صريح.
    """
    from rest_framework.exceptions import ValidationError as DRFValidationError

    if key not in request.data:
        return None
    value = request.data.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _CONFIRM_VALUES:
        return _CONFIRM_VALUES[text]
    raise DRFValidationError({key: "قيمة التأكيد يجب أن تكون صحيحًا أو خطأ."})


def _confirmed(value):
    """تأكيد صريح: True أو None — النص "false" ليس تأكيدًا."""
    return True if value else None


class TreasuryAccountViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = TreasuryAccount.objects.select_related("account", "company")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        company = self.get_company() if hasattr(self, "get_company") else None
        if company is not None and self.action == "list":
            from treasury.services import _treasury_balance_prefetch

            # أرصدة كل الخزائن مرة واحدة بدل ~٦ استعلامات لكل صف.
            context["_treasury_balance_prefetch"] = _treasury_balance_prefetch(company)
        return context

    serializer_class = TreasuryAccountSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "create"),
        "update": ("treasury", "edit"),
        "partial_update": ("treasury", "edit"),
        "destroy": ("treasury", "delete"),
        "reconciliation": ("treasury", "view"),
        "unlinked": ("treasury", "view"),
        "adopt": ("treasury", "create"),
        "transfer_destinations": ("treasury", "post"),
        "settle_closed_fx": ("treasury", "post"),
    }

    @action(detail=True, methods=["post"], url_path="settle-closed-fx")
    def settle_closed_fx(self, request, pk=None):
        """TRE-2 (٢): تسوية بقية مركز أجنبي أُغلق — بسبب مكتوب، وبمعاينة اختيارية."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        account = self.get_object()
        reason = request.data.get("reason") or ""
        as_of = request.data.get("as_of") or request.data.get("date")
        preview = str(request.data.get("preview", "")).lower() in ("1", "true", "yes")
        try:
            result = settle_closed_fx_position(
                company,
                account,
                reason=reason,
                as_of=as_of,
                user=request.user,
                dry_run=preview,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK if preview else status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="transfer-destinations")
    def transfer_destinations(self, request):
        """كل حسابات الشركة كوجهة تحويل — بلا فلترة فرع (M-108).

        قائمة الخزائن مفلترة بفرع المستخدم، فمستخدم فرع لم يكن يقدر يختار
        وجهة في فرع آخر من الشاشة رغم أن الخدمة تسمح بالتحويل بين الفروع
        (المصدر وحده مقيّد بفرعه). هذه القائمة ترجع الاسم والفرع فقط — بلا
        أرصدة — لمن يملك صلاحية الترحيل، وهي كل ما تحتاجه الشاشة للاختيار.
        """
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        accounts = (
            TreasuryAccount.objects.filter(company=company, is_active=True)
            .select_related("branch", "currency")
            .order_by("branch__name", "name")
        )
        return Response(
            [
                {
                    "id": account.pk,
                    "name": account.name,
                    "kind": account.kind,
                    "branch": account.branch_id,
                    "branch_name": account.branch.name if account.branch else "",
                    "currency": account.currency.code if account.currency else None,
                }
                for account in accounts
            ]
        )

    @action(detail=False, methods=["get"])
    def unlinked(self, request):
        """حسابات النقدية/البنك في الدليل بلا سجل خزينة — تُربط بزر.

        الحساب القديم الذي أُنشئ في دليل الحسابات قبل هذا الربط يبقى
        بلا بنك؛ الشاشة تعرضه هنا فلا يحتاج المستخدم لإعادة إدخاله.
        """
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.services import ledger_treasury_root

        from .services import unlinked_ledger_accounts

        rows = []
        for account in unlinked_ledger_accounts(company):
            rows.append(
                {
                    "id": account.pk,
                    "code": account.code,
                    "name_ar": account.name_ar,
                    "kind": "BANK" if ledger_treasury_root(account) == "1010" else "CASH",
                }
            )
        return Response(rows)

    @action(detail=False, methods=["post"])
    def adopt(self, request):
        """إنشاء سجل بنك/خزينة من حساب دليل قائم — ربط واحد لواحد.

        payload: {"account": id} لحساب واحد، أو {"all": true} لكل
        الحسابات غير المربوطة. النوع والفرع يُشتقان من الحساب والشجرة.
        """
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        from .services import ensure_ledger_treasury_account, unlinked_ledger_accounts

        branch = self.get_active_branch() or getattr(request.user, "branch", None)
        branch = branch or company.branches.filter(is_main=True).first()
        if request.data.get("all"):
            accounts = list(unlinked_ledger_accounts(company))
        else:
            account_id = request.data.get("account")
            account = ChartOfAccount.objects.filter(pk=account_id, company=company).first() if account_id else None
            if account is None:
                return Response({"detail": "حساب الدليل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            accounts = [account]
        created = []
        for account in accounts:
            treasury = ensure_ledger_treasury_account(account, branch=branch, user=request.user)
            if treasury is None:
                return Response(
                    {"detail": f"الحساب {account.code} ليس ضمن شجرة النقدية أو البنك."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            created.append(TreasuryAccountSerializer(treasury).data)
        if not created:
            return Response({"detail": "لا توجد حسابات نقدية أو بنكية غير مربوطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(created, status=status.HTTP_201_CREATED)

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def _report_branch(self, company):
        """نطاق فرع تقرير: اختيار صريح يحكم، وبلا اختيار مدير/branch:all
        يرى الشركة كلها ومستخدم الفرع يرى فرعه وحده. مستخدم محدود
        بلا فرع: False = لا نطاق (تقرير فارغ لا كل الفروع)."""
        raw = self.request.headers.get("X-Branch") or self.request.query_params.get("branch")
        if raw is not None:
            return self.get_active_branch()
        if can_view_all_branches(self.request.user, company):
            return None
        return getattr(self.request.user, "branch", None) or False

    @action(detail=False, methods=["get"])
    def reconciliation(self, request):
        """مطابقة أرصدة الخزينة مع الدليل — الفرق يُبلَّغ ولا يُخفى.
        مستخدم فرع يرى خزائن فرعه وحده."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = self._report_branch(company)
        if branch is False:
            return Response([])
        return Response(treasury_reconciliation(company, branch=branch))

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        # حذف حساب له قيد افتتاحي/حركات يترك القيد يتيمًا يشير
        # لحساب محذوف — يُرفض 400 ويُوجَّه للتعطيل بدل الحذف.
        from django.db.models import ProtectedError

        if instance.has_account_movements():
            raise ValidationError({"detail": "لا يُحذف حساب خزينة عليه حركات أو رصيد افتتاحي مرحّل؛ عطّله بدل الحذف."})
        # اللقطة قبل الحذف: حذف حساب خزينة يغيّر أين يُصرف النقد، فلا
        # يمر بلا حدث في سجل التدقيق (كان يمر).
        log_model_change(
            instance=instance,
            fields=("name", "kind", "account", "branch", "current_balance", "is_active"),
            action="delete",
            resource_type="treasury_account",
            user=self.request.user,
            label=str(instance),
        )
        try:
            instance.delete()
        except ProtectedError as exc:
            raise ValidationError({"detail": "لا يمكن حذف حساب خزينة مرتبط بسجلات قائمة؛ عطّله بدل الحذف."}) from exc

    def perform_update(self, serializer):
        # إعادة فحص الربط تحت قفل صف الخزينة: حركة متزامنة قد تبدأ
        # الاستخدام بين تحقق المسلسل والحفظ، فلا يمر تغيير الربط
        # فوق حركات وُلدت للتو على الحساب القديم. والفرع يُفحص هنا
        # تحت القفل نفسه: نقله بعد الحركات يترك القيود القديمة على
        # فرعها وينقل الرصيد التشغيلي للفرع الجديد.
        from django.db import transaction

        with transaction.atomic():
            locked = TreasuryAccount.objects.select_for_update().get(pk=serializer.instance.pk)
            account = serializer.validated_data.get("account", locked.account)
            try:
                validate_treasury_account_relink(instance=locked, account=account)
            except TreasuryLinkError as exc:
                raise ValidationError({exc.field: str(exc)}) from exc
            self._assert_branch_change_allowed(locked, serializer)
            # الحفظ من الصف المقفل وبالحقول المعدّلة وحدها: الكائن
            # الذي قرأه المسلسل أقدم من القفل، وupdate في ModelSerializer
            # بينادي instance.save() بلا update_fields فيكتب
            # current_balance وis_active من تلك النسخة ويمسح رصيدًا
            # عدّلته حركة متزامنة (lost update) ولو كان التعديل على
            # الاسم فقط. الصف مقفل هنا، فالكتابة آمنة.
            serializer.instance = locked
            if serializer.validated_data:
                for name, value in serializer.validated_data.items():
                    setattr(locked, name, value)
                locked.save(update_fields=list(serializer.validated_data))

    def _assert_branch_change_allowed(self, locked, serializer):
        """فرع حساب الخزينة: لا يُنقل حساب عليه حركات ولا يُفرَّغ منها،
        ومستخدم محدود بفرع لا ينقل حسابًا إلى فرع آخر.

        القيود القديمة تبقى على الفرع القديم بينما ينتقل الرصيد التشغيلي
        إلى الجديد، فتخرج مطابقة الفرعين بفرق وهمي. البديل: حساب خزينة
        في الفرع الآخر وتحويل الرصيد إليه بقيد.
        """
        if "branch" not in serializer.validated_data:
            return
        branch = serializer.validated_data.get("branch")
        new_branch_id = branch.pk if branch is not None else None
        if new_branch_id == locked.branch_id:
            return
        if locked.has_account_movements():
            raise ValidationError(
                {
                    "branch": "لا يُنقل حساب خزينة عليه حركات أو رصيد افتتاحي إلى فرع آخر ولا يُفرَّغ من فرعه — "
                    "القيود المسجلة تبقى على فرعها فيظهر فرق وهمي بين الفرعين؛ "
                    "أنشئ حسابًا في الفرع الآخر وحوّل الرصيد إليه."
                }
            )
        self._assert_branch_in_scope(branch, "نقل")

    def _assert_branch_in_scope(self, branch, action):
        """مستخدم محدود بفرع: لا إنشاء ولا نقل إلا في فرعه النشط.

        ترويسة الفرع تُضيّق الرؤية لا السلطة؛ صاحب «كل الفروع»
        (branch:all) يمر دائمًا، وغيره لا يخرج عن فرعه ولا يُنشئ حسابًا
        بلا فرع (الحساب بلا فرع يظهر في كل الفروع).
        """
        if can_view_all_branches(getattr(self.request, "user", None), self.get_company()):
            return
        own = self.get_active_branch()
        if own is None or branch is None or branch.pk != own.pk:
            raise ValidationError({"branch": f"لا يمكن {action} حساب خزينة في فرع آخر خارج نطاقك."})

    def perform_create(self, serializer):
        # الرصيد الحالي يبدأ من الافتتاحي؛ والفرع من النشط (أو فرع
        # المستخدم) — حساب بلا فرع مرفوض برسالة واضحة.
        opening = serializer.validated_data.get("opening_balance") or Decimal("0")
        company = self.get_company()
        branch = serializer.validated_data.get("branch") or self.get_branch_for_create()
        if branch is None:
            raise ValidationError({"branch": "اختر الفرع لحساب الخزينة."})
        # الإنشاء في فرع آخر لمستخدم محدود بفرع مرفوض مثل النقل تمامًا:
        # الفرع يُقرأ من الطلب، وBranchScopedMixin.fill_branch لا يمر هنا
        # لأن perform_create مُستبدل.
        self._assert_branch_in_scope(branch, "إنشاء")
        if company is not None:
            try:
                validate_treasury_account_links(
                    company=company,
                    kind=serializer.validated_data.get("kind", TreasuryAccount.Kind.CASH),
                    account=serializer.validated_data.get("account"),
                    branch=branch,
                )
                # التعديل: استثنِ الخزينة نفسها من فحص تكرار الحساب.
                if serializer.instance is not None:
                    validate_treasury_account_links(
                        company=company,
                        kind=serializer.validated_data.get("kind", serializer.instance.kind),
                        account=serializer.validated_data.get("account", serializer.instance.account),
                        branch=branch,
                        instance=serializer.instance,
                    )
            except TreasuryLinkError as exc:
                raise ValidationError({exc.field: str(exc)}) from exc
        from django.db import transaction

        with transaction.atomic():
            if company is not None and "company" in serializer.fields:
                account = serializer.save(company=company, current_balance=opening, branch=branch)
            else:
                account = serializer.save(current_balance=opening, branch=branch)
            try:
                # التاريخ يُحوَّل هنا قبل الخدمة: فحص فترة الإقرار المقدَّم
                # (assert_period_not_filed) يسبق تحويل التاريخ داخل
                # post_journal، فتاريخ غير صالح كان يرمي ValidationError
                # من استعلام ORM لا تُلتقط كـValueError فتخرج 500 لا 400.
                raw_opening_date = _validated(TreasuryAccountOpeningDateSerializer, self.request).get("opening_date")
                opening_date = (
                    _require_date(raw_opening_date, "تاريخ الرصيد الافتتاحي") if raw_opening_date is not None else None
                )
                if opening_date is None:
                    # بلا تاريخ صريح: الرصيد الافتتاحي يُقيَّد على بداية أقدم
                    # سنة مالية للشركة لا على تاريخ التشغيل — شركة تبدأ ٢٠٢٥
                    # وتفتح خزينتها اليوم كانت تسجّل رصيدها بتاريخ اليوم فتختل
                    # مطابقة أول المدة للسنة القديمة.
                    opening_date = default_opening_entry_date(account.company)
                post_treasury_opening(
                    account,
                    user=self.request.user,
                    entry_date=opening_date,
                )
            except ValueError as exc:
                raise ValidationError({"opening_balance": str(exc)}) from exc


class TreasuryTransactionViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = TreasuryTransaction.objects.select_related("treasury_account", "counterpart_account", "journal_entry")
    serializer_class = TreasuryTransactionSerializer
    branch_field = "treasury_account__branch"
    filter_backends = [SearchFilter]
    search_fields = [
        "description",
        "treasury_account__name",
        "counterpart_account__name_ar",
    ]

    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
        "reverse": ("treasury", "reverse"),
        "negative_weekly": ("treasury", "view"),
    }

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس حركة خزينة مرحّلة — قيد عكسي يعيد الرصيد كما كان."""
        txn = self.get_object()
        from treasury.services import reverse_treasury_transaction

        try:
            reverse_treasury_transaction(
                txn,
                created_by=request.user,
                confirm_negative_treasury=negative_treasury_confirmed(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        txn.refresh_from_db()
        return Response(self.get_serializer(txn).data)

    @action(detail=False, methods=["get"], url_path="negative-weekly")
    def negative_weekly(self, request):
        """تقرير أسبوعي بالحركات السالبة المؤكدة ومن أكّدها."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        raw = request.headers.get("X-Branch") or request.query_params.get("branch")
        if raw is not None:
            branch = self.get_active_branch()
        elif can_view_all_branches(request.user, company):
            branch = None
        else:
            branch = getattr(request.user, "branch", None) or False
        if branch is False:
            return Response(weekly_negative_treasury_report(company, branch=_NoBranch()))
        return Response(weekly_negative_treasury_report(company, branch=branch))

    def get_queryset(self):
        """حركات الخزينة مع رقم قيد العكس — subquery واحد للصفحة كلها.

        الحركة اليدوية المرحّلة كانت بلا أي طريق لعكسها من الشاشة، والشاشة
        تحتاج حالتها في القائمة (معكوسة؟ قابلة للعكس؟) بلا استعلام لكل صف.
        قيد العكس موسوم بمصدره: source_type="treasury_reversal" و
        source_id = رقم الحركة (reverse_treasury_transaction).
        """
        from django.db.models import CharField, OuterRef, Subquery
        from django.db.models.functions import Cast

        from accounting.models import JournalEntry

        reversal = JournalEntry.objects.filter(
            source_type="treasury_reversal",
            source_id=Cast(OuterRef("pk"), output_field=CharField()),
        ).order_by("-id")
        qs = self.apply_branch_filter(super().get_queryset()).annotate(
            reversal_journal_number=Subquery(reversal.values("number")[:1]),
        )
        # المعاملات ليس لها حقل status — النوع kind (قبض/صرف) يُفلتر عبر ?status=.
        qs = filter_by_status(qs, self.request, "kind")
        qs = filter_by_date_range(qs, self.request, "transaction_date")
        return qs

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = TreasuryTransactionCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data["treasury_account"]
        # نطاق الفرع: مستخدم محدود بفرع (نشط/افتراضي) لا يرحّل قبضًا
        # أو صرفًا على حساب فرع آخر ولو عرف رقمه. الحساب بلا فرع
        # (قديم) يبقى متاحًا كظهوره في قوائم كل الفروع.
        active_branch = self.get_active_branch()
        if active_branch is not None and account.branch_id is not None and account.branch_id != active_branch.pk:
            return Response(
                {"detail": "حساب الخزينة تابع لفرع آخر خارج نطاقك."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        counterpart = data.get("counterpart_account")
        # خ-١١: مقابل رقابي في حركة يدوية يفصل دفترًا فرعيًا بلا مستند.
        try:
            assert_manual_counterpart_allowed(counterpart)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # قبض على حساب إيراد: قرار صريح لا افتراضي. الافتراضي صار الحساب
        # الوسيط 1990، فمن يختار إيرادًا بعينه يقصد اعتبار القبض إيرادًا —
        # ويُطلب تأكيد صريح في الطلب كي لا يمرّ الإيراد الوهمي بصمت.
        if (
            counterpart is not None
            and data["kind"] == TreasuryTransaction.Kind.RECEIPT
            and counterpart.kind == ChartOfAccount.Kind.REVENUE
            and not data.get("confirm_revenue_counterpart")
        ):
            return Response(
                {
                    "detail": (
                        "الحساب المقابل المختار حساب إيراد: القبض سيُسجَّل إيرادًا ويزيد الربح. "
                        "لو الإيراد مقصود أعد الإرسال مع confirm_revenue_counterpart=true، "
                        "وإلا اختر الحساب الوسيط أو حساب الخزينة المحوَّل منه."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            txn = post_treasury_transaction(
                company=company,
                treasury_account=account,
                kind=data["kind"],
                amount=data["amount"],
                transaction_date=data.get("transaction_date"),
                description=data.get("description") or "",
                counterpart_account=counterpart,
                created_by=request.user,
                # خ-11: مقابل اختاره المستخدم يدويًا — لا حساب رقابي.
                # بلا مقابل يبقى الافتراضي النظامي (2190/6000) كما هو.
                manual_counterpart=counterpart is not None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # الحدث يسجّله post_treasury_transaction نفسه — لا تكرار من الواجهة.
        return Response(TreasuryTransactionSerializer(txn).data, status=status.HTTP_201_CREATED)


class TreasuryTransferViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """تحويلات بين حسابات الخزينة: إنشاء يرحّل قيدًا، وعكس صريح."""

    queryset = TreasuryTransfer.objects.select_related("from_account", "to_account", "journal_entry")
    serializer_class = TreasuryTransferSerializer
    branch_field = "from_account__branch"
    filter_backends = [SearchFilter]
    search_fields = ["description", "from_account__name", "to_account__name"]
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
        "reverse": ("treasury", "reverse"),
        "post": ("treasury", "post"),
        "destroy": ("treasury", "delete"),
    }

    def get_queryset(self):
        # التحويل بين فرعين يراه الطرفان: المرسِل والمستقبِل.
        # تصفية from_account وحده كانت تخفي الوارد عن فرع الاستقبال.
        qs = CompanyScopedMixin.get_queryset(self)
        branch = self.get_active_branch()
        if branch is not None:
            qs = qs.filter(Q(from_account__branch=branch) | Q(to_account__branch=branch))
        qs = filter_by_status(qs, self.request, "status")
        qs = filter_by_date_range(qs, self.request, "transfer_date")
        return qs

    def perform_destroy(self, instance):
        """حذف مسودة تحويل — مخرج المسودة المعلّقة.

        المسودة بلا قيد ولا حركة خزينة، فحذفها لا يمسّ الدفاتر. بلا هذا
        المخرج كانت مسودة مؤرخة في سنة تُقفل بعدها تُحبس للأبد: ترحيلها
        يرفضه حارس الفترة المقفلة، وحذفها غير متاح (405)، ولا مسار ثالث.
        """
        assert_not_treasury_linked(instance)
        if instance.status != TreasuryTransfer.Status.DRAFT:
            raise ValidationError({"detail": "لا يُحذف تحويل مرحّل أو معكوس — اعكسه من مساره."})
        log_model_change(
            instance=instance,
            fields=("from_account", "to_account", "amount", "transfer_date", "status"),
            action="delete",
            resource_type="treasury_transfer",
            user=self.request.user,
            label=str(instance),
        )
        instance.delete()

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = TreasuryTransferCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        accounts = {"from_account": data["from_account"], "to_account": data["to_account"]}
        active_branch = self.get_active_branch()
        # التحويل بين الفروع مدعوم في الخدمة (كل سطر على فرع حسابه)،
        # فالقيد على **المصدر** وحده: مستخدم فرع لا يُخرج مالًا من خزينة
        # فرع لا يديره، بينما الوجهة قد تكون فرعًا آخر (تحويل إلى المركز
        # أو فرع شقيق). من يرى كل الفروع لا يُقيَّد.
        source = accounts["from_account"]
        if (
            active_branch is not None
            and source.branch_id is not None
            and source.branch_id != active_branch.pk
            and not can_view_all_branches(request.user, company)
        ):
            return Response(
                {"detail": "حساب الخزينة المصدر تابع لفرع آخر خارج نطاقك."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            if data.get("draft"):
                transfer = create_treasury_transfer_draft(
                    company=company,
                    from_account=accounts["from_account"],
                    to_account=accounts["to_account"],
                    amount=data.get("amount"),
                    amount_fc=data.get("amount_fc"),
                    exchange_rate=data.get("exchange_rate"),
                    from_amount=data.get("from_amount"),
                    to_amount=data.get("to_amount"),
                    transfer_date=data["transfer_date"],
                    description=data.get("description") or "",
                    created_by=request.user,
                )
                # إنشاء المسودة يسجّله create_treasury_transfer_draft نفسه.
                return Response(TreasuryTransferSerializer(transfer).data, status=status.HTTP_201_CREATED)
            transfer = post_treasury_transfer(
                company=company,
                from_account=accounts["from_account"],
                to_account=accounts["to_account"],
                amount=data.get("amount"),
                amount_fc=data.get("amount_fc"),
                exchange_rate=data.get("exchange_rate"),
                from_amount=data.get("from_amount"),
                to_amount=data.get("to_amount"),
                transfer_date=data["transfer_date"],
                description=data.get("description") or "",
                created_by=request.user,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryTransferSerializer(transfer).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        transfer = self.get_object()
        active_branch = self.get_active_branch()
        if (
            active_branch is not None
            and transfer.from_account.branch_id != active_branch.pk
            and not can_view_all_branches(request.user, transfer.company)
        ):
            return Response(
                {"detail": "ترحيل التحويل لفرع الإرسال أو إدارة كل الفروع."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            transfer = post_existing_treasury_transfer(transfer, created_by=request.user)
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryTransferSerializer(transfer).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        transfer = self.get_object()
        # الرؤية للطرفين، لكن العكس لفرع المرسِل (أو كل الفروع):
        # فرع الاستقبال لا يسحب تحويلًا واردًا من تلقاء نفسه.
        active_branch = self.get_active_branch()
        if (
            active_branch is not None
            and transfer.from_account.branch_id != active_branch.pk
            and not can_view_all_branches(request.user, transfer.company)
        ):
            return Response(
                {"detail": "عكس التحويل لفرع الإرسال أو إدارة كل الفروع."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            transfer = reverse_treasury_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryTransferSerializer(transfer).data)


class TreasuryFxTransactionViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """حركات الخزينة بالعملات الأجنبية: مسودة ← معاينة ← ترحيل صريح ← عكس."""

    queryset = TreasuryFxTransaction.objects.select_related("treasury_account", "currency", "counterpart_account")
    serializer_class = TreasuryFxTransactionSerializer
    branch_field = "treasury_account__branch"
    filter_backends = [SearchFilter]
    search_fields = ["description", "treasury_account__name", "currency__code"]
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "create": ("treasury", "post"),
        "preview": ("treasury", "view"),
        "post": ("treasury", "post"),
        "reverse": ("treasury", "reverse"),
        "unrealized": ("treasury", "view"),
        "post_unrealized": ("treasury", "post"),
        "destroy": ("treasury", "delete"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(CompanyScopedMixin.get_queryset(self))
        qs = filter_by_status(qs, self.request, "status")
        qs = filter_by_date_range(qs, self.request, "transaction_date")
        return qs

    def perform_destroy(self, instance):
        """حذف مسودة حركة عملة — مخرج المسودة المعلّقة.

        المسودة بلا قيد ولا حركة خزينة، فحذفها لا يمسّ الدفاتر. بلا هذا
        المخرج كانت مسودة مؤرخة في سنة تُقفل بعدها تُحبس للأبد: ترحيلها
        يرفضه حارس الفترة المقفلة، وحذفها غير متاح (405)، ولا مسار ثالث.
        المرحّلة والمعكوسة لها مسار العكس فلا تُحذف.
        """
        assert_not_treasury_linked(instance)
        if instance.status != TreasuryFxTransaction.Status.DRAFT:
            raise ValidationError({"detail": "لا تُحذف حركة مرحّلة أو معكوسة — اعكسها من مسارها."})
        log_model_change(
            instance=instance,
            fields=("kind", "amount_fc", "exchange_rate", "transaction_date", "treasury_account", "status"),
            action="delete",
            resource_type="treasury_fx_transaction",
            user=self.request.user,
            label=str(instance),
        )
        instance.delete()

    def _account(self, company, raw):
        if raw in (None, ""):
            return None
        try:
            return TreasuryAccount.objects.get(pk=raw, company=company)
        except (TreasuryAccount.DoesNotExist, ValueError, TypeError):
            raise ValueError("حساب الخزينة غير موجود.")

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = TreasuryFxCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            doc = create_treasury_fx(
                company=company,
                treasury_account=data["treasury_account"],
                kind=data["kind"],
                currency=data["currency"],
                amount_fc=data["amount_fc"],
                exchange_rate=data["exchange_rate"],
                transaction_date=data.get("transaction_date"),
                description=data.get("description") or "",
                counterpart_account=data["counterpart_account"],
                counterpart_book_amount=data.get("counterpart_book_amount"),
                created_by=request.user,
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryFxTransactionSerializer(doc).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """معاينة بلا كتابة: المبلغ الأساسي وأثر الرصيد."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        data = _validated(TreasuryFxPreviewSerializer, request, context={"request": request})
        try:
            result = preview_treasury_fx(
                company=company,
                treasury_account=data["treasury_account"],
                kind=data.get("kind") or TreasuryTransaction.Kind.RECEIPT,
                currency=data["currency"],
                amount_fc=data["amount_fc"],
                exchange_rate=data["exchange_rate"],
                transaction_date=data.get("transaction_date"),
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        doc = self.get_object()
        try:
            doc = post_treasury_fx(
                doc,
                created_by=request.user,
                confirm_negative_treasury=_confirmation_flag(request),
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryFxTransactionSerializer(doc).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        doc = self.get_object()
        try:
            doc = reverse_treasury_fx(
                doc,
                created_by=request.user,
                confirm_negative_treasury=_confirmation_flag(request),
            )
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryFxTransactionSerializer(doc).data)

    @action(detail=False, methods=["get"])
    def unrealized(self, request):
        """فروق العملة غير المحققة على أرصدة الخزينة حتى تاريخ — بلا ترحيل."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        as_of = request.query_params.get("as_of") or request.query_params.get("date")
        try:
            # نفس نطاق الترحيل: المعاينة كانت على الشركة كلها وقيد الترحيل
            # بفرع المستخدم، فتظهر أرقام لا يطابقها القيد.
            return Response(unrealized_fx_summary(company, as_of, branch=self.get_active_branch()))
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=["post"], url_path="post-unrealized")
    def post_unrealized(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        payload = _validated(UnrealizedAsOfSerializer, request)
        as_of = payload.get("as_of") or payload.get("date")
        try:
            result = post_unrealized_fx(company, as_of, user=request.user, branch=self.get_active_branch())
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)


class TreasuryDailyClosingViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """الإقفال اليومي للخزينة: معاينة اليوم، إقفال، وعكس الإقفال.

    الإقفال فعل واحد (POST) لا نموذج يُحرَّر: بعد الإقفال لا تعديل إلا
    بعكس الإقفال نفسه — وهذا ما يفرضه حارس اليوم في services.
    """

    queryset = TreasuryDailyClosing.objects.select_related(
        "treasury_account", "treasury_account__account", "branch", "journal_entry", "reversal_entry", "created_by"
    )
    serializer_class = TreasuryDailyClosingSerializer
    branch_field = "treasury_account__branch"
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("treasury", "view"),
        "retrieve": ("treasury", "view"),
        "preview": ("treasury", "view"),
        "create": ("treasury", "post"),
        "reverse": ("treasury", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request, "status")
        qs = filter_by_date_range(qs, self.request, "closing_date")
        account = self.request.query_params.get("treasury_account")
        if account:
            qs = qs.filter(treasury_account_id=account)
        return qs

    def _scoped_account(self, request):
        """حساب الخزينة من الطلب داخل شركة المستخدم وفرعه."""
        company = self.get_company()
        if company is None:
            return None, None, Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        raw = request.query_params.get("treasury_account") or request.data.get("treasury_account")
        if not raw:
            return company, None, Response({"detail": "حساب الخزينة مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
        account = TreasuryAccount.objects.filter(company=company, pk=raw).first()
        if account is None:
            return (
                company,
                None,
                Response({"detail": "حساب الخزينة غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST),
            )
        try:
            assert_treasury_in_branch(account, self.get_active_branch())
        except ValidationError as exc:
            return company, None, Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        return company, account, None

    @action(detail=False, methods=["get"])
    def preview(self, request):
        """معاينة اليوم قبل الإقفال: الافتتاحي، الحركات، المتوقع، والمقفول؟"""
        company, account, error = self._scoped_account(request)
        if error is not None:
            return error
        day = request.query_params.get("date") or request.query_params.get("closing_date")
        try:
            return Response(preview_treasury_day(company, account, day))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = TreasuryDailyClosingCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data["treasury_account"]
        if account.company_id != company.pk:
            return Response({"detail": "حساب الخزينة غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            assert_treasury_in_branch(account, self.get_active_branch())
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        try:
            closing = close_treasury_day(
                company=company,
                treasury_account=account,
                closing_date=data["closing_date"],
                counted_balance=data["counted_balance"],
                difference_reason=data.get("difference_reason") or "",
                notes=data.get("notes") or "",
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TreasuryDailyClosingSerializer(closing).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس إقفال: يلغي قيد الفرق ويفتح اليوم من جديد."""
        closing = self.get_object()
        try:
            reverse_treasury_daily_closing(
                closing,
                reason=request.data.get("reason") or "",
                created_by=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        closing.refresh_from_db()
        return Response(self.get_serializer(closing).data)
