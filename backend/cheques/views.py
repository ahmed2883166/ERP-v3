"""واجهات الشيكات — التسجيل بلا قيد، والتحصيل/الارتداد/الإلغاء
إجراءات صريحة من المحاسب؛ المشاهد يعرض فقط."""

import datetime
import functools
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Sum
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.services import log_action
from core.confirmations import coerce_confirm_flag
from core.list_filters import filter_by_date_range, filter_by_status
from core.pagination import DefaultPagination
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_treasury_in_branch,
    branch_from_request,
)

from .models import Cheque
from .serializers import (
    ChequeActionSerializer,
    ChequeBounceFeeSerializer,
    ChequeClearSerializer,
    ChequeCreateSerializer,
    ChequeDepositSerializer,
    ChequeLiftStopSerializer,
    ChequeReplaceSerializer,
    ChequeStopPresentSerializer,
    ChequeStopSerializer,
    ChequeReverseClearanceSerializer,
    ChequeSerializer,
    ChequeUpdateSerializer,
)
from .services import (
    assert_amount_edit_allowed,
    assert_post_dated_terms_edit_allowed,
    bounce_cheque,
    cancel_cheque,
    charge_bounce_fee,
    cheque_aging,
    clear_cheque,
    create_cheque,
    delete_cheque,
    deposit_cheque,
    due_cheques,
    lift_cheque_stop,
    record_stop_presentment,
    reverse_bounce,
    reverse_cheque_clearance,
    revert_cheque_action,
    refresh_due_cheques,
    with_bounce_fees,
    replace_cheque,
    set_cheque_allocations,
    stop_cheque_payment,
)
from django.db import transaction
from core.clock import today as clock_today

READ = ("cheques", "view")


def _validated(serializer_class, request):
    """حمولة الطلب عبر مسلسل: تحقق نوعي ورسائل عربية."""
    serializer = serializer_class(data=request.data, context={"request": request})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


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


def _invoice_payment_statuses(company, kind, invoice_ids):
    """{معرّف الفاتورة: حالة السداد} لسطور توزيع شيك."""
    from core.settlement_status import invoice_payment_statuses

    return invoice_payment_statuses(company, "sales" if kind == Cheque.Kind.RECEIVED else "purchase", invoice_ids)


class ChequeViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Cheque.objects.select_related(
        "customer",
        "supplier",
        "treasury_account",
        "journal_entry",
        "reversal_entry",
        "company",
    ).prefetch_related("allocations")
    serializer_class = ChequeSerializer
    filter_backends = [SearchFilter]
    search_fields = [
        "cheque_number",
        "bank_name",
        "customer__name",
        "supplier__name",
        "related_invoice_number",
    ]
    # delete: حذف مسودة بلا أثر فقط (delete_cheque يرفض أي شيك استُخدم).
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "due": READ,
        "aging": READ,
        "create": ("cheques", "create"),
        "partial_update": ("cheques", "edit"),
        # حذف المسودة تعديل مستند لا يملك أثرًا محاسبيًا — لا كود صلاحية
        # جديد حتى لا تتغيّر أدوار الشغل القائمة.
        "destroy": ("cheques", "edit"),
        # الإيداع انتقال حالة يفتح قيد «شيكات برسم التحصيل» (1130) عند
        # تفعيل المحاسبة، فيحتاج صلاحية التعديل فقط بلا كود جديد.
        "deposit": ("cheques", "edit"),
        "clear": ("cheques", "post"),
        "bounce": ("cheques", "reverse"),
        # الاستبدال إنشاء شيك جديد — صلاحية الإنشاء تكفي.
        "replace": ("cheques", "create"),
        # الرسوم صرف من الخزينة — صلاحية الترحيل.
        "fee": ("cheques", "post"),
        "reverse_clearance": ("cheques", "reverse"),
        # عكس الارتداد يعيد الشيك محصَّلًا ودفعته: عكس أثر محاسبي — صلاحية العكس.
        "reverse_bounce": ("cheques", "reverse"),
        "revert_action": ("cheques", "reverse"),
        # CHQ-02: إلغاء الشيك يعكس أثره المحاسبي، فيحتاج صلاحية العكس لا التعديل.
        "cancel": ("cheques", "reverse"),
        # بند ٤٩: الإيقاف يعكس قيد الإصدار المؤجل ويوقف ورقة دفع —
        # صلاحية العكس. وإلغاء الإيقاف يُعيد الترحيل، فلها الصلاحية نفسها.
        "stop": ("cheques", "reverse"),
        "lift_stop": ("cheques", "reverse"),
        # تسجيل تقديم الشيك بعد الإيقاف واقعة مصرفية (وقد تُرحّل صرفًا
        # إن صُرف رغم الإيقاف) — صلاحية الترحيل.
        "stop_presented": ("cheques", "post"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        company = self.get_company()
        if company is not None:
            refresh_due_cheques(company)
        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "due_date")
        partner = self.request.query_params.get("partner")
        if partner:
            qs = qs.filter(customer__name__icontains=partner) | qs.filter(supplier__name__icontains=partner)
        due = self.request.query_params.get("due")
        # الحالات المفتوحة التى لم يُقفلها تحصيل ولا ارتداد ولا إلغاء.
        # «مودع للتحصيل» داخلها: الشيك خرج من الدرج ولم يدخل النقد، فهو
        # ما زال مستحقًا للمتابعة — وبطاقة لوحة التحكم تعدّه
        # (alerts/services.py)، فاستثناؤه هنا كان يفتح القائمة بعدد أقل من
        # البطاقة ويُخفى الشيك عن صاحبه بعد إيداعه.
        open_statuses = (
            Cheque.Status.PENDING,
            Cheque.Status.UNDER_COLLECTION,
            Cheque.Status.DUE,
            Cheque.Status.PARTIAL,
        )
        if due == "today":
            qs = qs.filter(due_date=clock_today(), status__in=open_statuses)
        elif due == "overdue":
            qs = qs.filter(due_date__lt=clock_today(), status__in=open_statuses)
        elif due == "soon":
            # «تستحق خلال ٧ أيام» — نفس نافذة تنبيه لوحة التحكم، فلا تفتح
            # البطاقة شاشة بعدد مختلف عن عددها.
            qs = qs.filter(
                due_date__gte=clock_today(),
                due_date__lte=clock_today() + datetime.timedelta(days=7),
                status__in=open_statuses,
            )
        # رسوم الارتداد لكل صف في استعلام واحد بدل استعلام لكل شيك.
        return with_bounce_fees(qs)

    def _with_invoice_status(self, data):
        """حالة سداد كل فاتورة في توزيع الشيك — نداء واحد للصفحة لا لكل شيك."""
        items = data.get("results") if isinstance(data, dict) and "results" in data else data
        if not isinstance(items, list):
            items = [data]
        by_kind = {}
        for item in items:
            for row in item.get("allocations") or []:
                by_kind.setdefault(item.get("kind"), set()).add(row.get("invoice_id"))
        if not by_kind:
            return data
        company = self.get_company()
        statuses = {}
        for kind, ids in by_kind.items():
            statuses.update(_invoice_payment_statuses(company, kind, ids))
        for item in items:
            for row in item.get("allocations") or []:
                row["invoice_payment_status"] = statuses.get(row.get("invoice_id"))
        return data

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        response.data = self._with_invoice_status(response.data)
        return response

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        response.data = self._with_invoice_status(response.data)
        return response

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        # الحمولة تُفحص كمسلسل قبل الخدمة: نوع الشيك من قائمة، والمبلغ موجب،
        # والطرفان وحساب البنك من شركة الطلب، والحقول المجهولة مرفوضة.
        serializer = ChequeCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data.get("treasury_account")
        if account is not None:
            assert_treasury_in_branch(account, branch_from_request(request))
        cheque = create_cheque(
            company=company,
            kind=data["kind"],
            cheque_number=data["cheque_number"],
            bank_name=data["bank_name"],
            amount=data["amount"],
            issue_date=data["issue_date"],
            due_date=data["due_date"],
            customer=data.get("customer"),
            supplier=data.get("supplier"),
            related_invoice_id=data.get("related_invoice_id") or None,
            related_invoice_number=data.get("related_invoice_number") or "",
            treasury_account=account,
            notes=data.get("notes") or "",
            branch=self.get_branch_for_create(),
            created_by=request.user,
            replaces=data.get("replaces"),
            allocations=data.get("allocations") or None,
            allocate_to_balance=bool(data.get("allocate_to_balance")),
            party_type=data.get("party_type"),
            medical_invoice_id=data.get("medical_invoice_id"),
            currency=data.get("currency"),
            exchange_rate=data.get("exchange_rate"),
            amount_fc=data.get("amount_fc"),
        )
        return Response(ChequeSerializer(cheque).data, status=status.HTTP_201_CREATED)

    @_service_error
    def partial_update(self, request, *args, **kwargs):
        """تعديل بيانات شيك قبل تحصيله — لا يمسّ الحالة ولا المبالغ
        بعد التحصيل."""
        # قفل الصف وإعادة قراءة الحالة تحته: تحصيل متزامن بين
        # التحميل والحفظ كان يُكتب فوقه status=PENDING من الكائن
        # القديم فيُحصَّل الشيك ثانيةً. الحفظ بـupdate_fields للحقول
        # المعدّلة فقط فلا تُمس الحالة ولا أي حقل آخر.
        with transaction.atomic():
            cheque = Cheque.objects.select_for_update().get(pk=self.get_object().pk)
            # شيكات 11: المودع للتحصيل لم يُحصَّل بعد فيُعدَّل كالمنتظر؛
            # المرتد/المصفّى/الملغى له قيود أو أثر فلا تعديل (يُستبدل/يُعكس).
            if cheque.status not in (
                Cheque.Status.PENDING,
                Cheque.Status.DUE,
                Cheque.Status.UNDER_COLLECTION,
                # بند ٤٩: الموقوف عن الصرف لم يُصرف — يُعدَّل كالمنتظر.
                Cheque.Status.STOPPED,
            ):
                return Response(
                    {"detail": "لا يمكن تعديل شيك بعد تحصيله أو ارتداده أو إلغائه — المرتد يُستبدل بشيك جديد."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # نفس تحقق الإنشاء على الحقول القابلة للتعديل، في مسلسل:
            # كان الفلتر يسقط أي حقل آخر بصمت، واسم بنك فارغ أو رقم فاتورة
            # أطول من الحقل (خطأ قاعدة بيانات 500) كان يمر.
            serializer = ChequeUpdateSerializer(data=request.data, partial=True, context=self.get_serializer_context())
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            changed = []
            if "bank_name" in data:
                cheque.bank_name = data["bank_name"].strip()
                changed.append("bank_name")
            if "cheque_number" in data and data["cheque_number"] != cheque.cheque_number:
                duplicate = (
                    Cheque.objects.filter(
                        company=cheque.company,
                        kind=cheque.kind,
                        bank_name=data.get("bank_name", cheque.bank_name).strip(),
                        cheque_number=data["cheque_number"],
                    )
                    .exclude(pk=cheque.pk)
                    .exclude(status=Cheque.Status.CANCELLED)
                    .exists()
                )
                if duplicate:
                    return Response(
                        {"detail": "رقم الشيك مستخدم لشيك آخر على البنك نفسه."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                cheque.cheque_number = data["cheque_number"]
                changed.append("cheque_number")
            if "related_invoice_number" in data:
                number = "" if data["related_invoice_number"] is None else str(data["related_invoice_number"])
                cheque.related_invoice_number = number.strip()
                changed.append("related_invoice_number")
            if "notes" in data:
                cheque.notes = "" if data["notes"] is None else str(data["notes"])
                changed.append("notes")
            if "treasury_account" in data and data["treasury_account"] != cheque.treasury_account:
                try:
                    assert_post_dated_terms_edit_allowed(cheque, field_label="حساب البنك")
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                account = data["treasury_account"]
                if account is not None:
                    assert_treasury_in_branch(account, branch_from_request(request))
                cheque.treasury_account = account
                changed.append("treasury_account")
            # TRE-11: المبلغ والاستحقاق والطرف — قبل التحصيل فقط (الحالة
            # أعلاه PENDING/DUE)، بفحص اتساق النوع والتوزيع، وتدقيق بالقديم
            # والجديد.
            audit_changes = {}
            if "amount" in data and data["amount"] != cheque.amount:
                new_amount = data["amount"]
                # بند 40: الشيك المؤجل رُحّل قيد إصداره بالمبلغ القديم —
                # تعديله الآن يترك فرقًا دائمًا في 2105 عند الصرف.
                try:
                    assert_amount_edit_allowed(cheque, new_amount)
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                allocated = cheque.allocations.aggregate(total=Sum("amount"))["total"] or Decimal("0")
                if allocated > new_amount:
                    return Response(
                        {
                            "detail": (
                                f"مجموع التوزيع على الفواتير ({allocated}) أكبر من المبلغ الجديد ({new_amount}) — "
                                "عدّل التوزيع أولًا."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                audit_changes["amount"] = {"old": str(cheque.amount), "new": str(new_amount)}
                cheque.amount = new_amount
                changed.append("amount")
            if "due_date" in data and data["due_date"] != cheque.due_date:
                try:
                    assert_post_dated_terms_edit_allowed(cheque, field_label="تاريخ الاستحقاق", plan_lock=True)
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                new_due = data["due_date"]
                if new_due < cheque.issue_date:
                    return Response(
                        {"detail": "تاريخ الاستحقاق لا يمكن أن يكون قبل تاريخ الإصدار."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                audit_changes["due_date"] = {"old": str(cheque.due_date), "new": str(new_due)}
                cheque.due_date = new_due
                changed.append("due_date")
            if "customer" in data or "supplier" in data:
                customer = data.get("customer", cheque.customer)
                supplier = data.get("supplier", cheque.supplier)
                if cheque.kind == Cheque.Kind.RECEIVED:
                    if customer is None or supplier is not None:
                        return Response(
                            {"detail": "الشيك الوارد يرتبط بعميل واحد بلا مورّد."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                else:
                    if supplier is None or customer is not None:
                        return Response(
                            {"detail": "الشيك الصادر يرتبط بمورّد واحد بلا عميل."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                if ("customer" in data and customer != cheque.customer) or (
                    "supplier" in data and supplier != cheque.supplier
                ):
                    try:
                        assert_post_dated_terms_edit_allowed(cheque, field_label="طرف الشيك", plan_lock=True)
                    except ValueError as exc:
                        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                if "customer" in data and customer != cheque.customer:
                    audit_changes["customer"] = {
                        "old": str(cheque.customer_id),
                        "new": str(getattr(customer, "pk", None)),
                    }
                    cheque.customer = customer
                    changed.append("customer")
                if "supplier" in data and supplier != cheque.supplier:
                    audit_changes["supplier"] = {
                        "old": str(cheque.supplier_id),
                        "new": str(getattr(supplier, "pk", None)),
                    }
                    cheque.supplier = supplier
                    changed.append("supplier")
            if changed:
                cheque.save(update_fields=changed)
            if audit_changes:
                log_action(
                    user=request.user,
                    company=cheque.company,
                    action="update",
                    resource_type="cheque",
                    object_id=cheque.pk,
                    label=f"شيك {cheque.cheque_number}",
                    details={"changes": audit_changes},
                )
            # خطة التوزيع تُستبدل كاملة عبر خدمتها (تحقق الفواتير والفرع)،
            # وبعدها يُعاد قراءة الشيك لأن الخطة تكتب الفاتورة الأساسية.
            if "allocations" in data:
                cheque = set_cheque_allocations(
                    cheque,
                    data.get("allocations") or [],
                    user=request.user,
                    active_branch=self.get_active_branch(),
                )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    def destroy(self, request, *args, **kwargs):
        """حذف شيك مسودة لم يترك أثرًا — يُسجَّل في سجل التدقيق."""
        cheque = self.get_object()
        delete_cheque(cheque, user=request.user, active_branch=self.get_active_branch())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @_service_error
    @action(detail=True, methods=["post"])
    def deposit(self, request, pk=None):
        """إيداع الشيك في البنك للتحصيل.

        مع تفعيل ترحيل الشيكات المؤجلة يفتح الإيداع قيد «شيكات برسم
        التحصيل» (1130) مقابل حساب النقدية/البنك؛ وبلا تفعيل يبقى انتقال
        حالة فقط.
        """
        cheque = self.get_object()
        serializer = ChequeDepositSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        cheque = deposit_cheque(
            cheque,
            user=request.user,
            deposit_date=serializer.validated_data.get("deposit_date") or None,
            active_branch=self.get_active_branch(),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def clear(self, request, pk=None):
        cheque = self.get_object()
        active_branch = self.get_active_branch()
        serializer = ChequeClearSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        account = data.get("treasury_account")
        if account is not None:
            assert_treasury_in_branch(account, active_branch)
        cheque = clear_cheque(
            cheque,
            user=request.user,
            treasury_account=account,
            clear_date=data.get("clear_date") or None,
            # «أُرسلت فارغة» ≠ «لم تُرسل»: الفارغة تعني بلا توزيع (الكل على
            # الحساب)، وغير المرسلة تعني استخدام خطة الشيك إن وُجدت.
            allocations=data.get("allocations") if "allocations" in request.data else None,
            # تأكيد الرصيد السالب يُقرأ من الطلب نفسه: بلا تمريره كانت
            # الخدمة تعتمد على سياق الطلب وحده، ومسار غير وسيط لا يراه.
            # False نصًا كانت تعني تأكيدًا سابقًا؛ الآن Boolean صريح.
            confirm_negative_treasury=coerce_confirm_flag(data.get("confirm_negative_treasury")),
            active_branch=active_branch,
            # الواجهة تمرّر دائمًا Boolean صريحًا: تحصيل وارد قبل الاستحقاق
            # بلا confirm_early_collection=true يرجع 409 بتحذير.
            confirm_early_collection=coerce_confirm_flag(data.get("confirm_early_collection")) is True,
            early_collection_reason=data.get("early_collection_reason") or "",
            clearance_rate=data.get("clearance_rate"),
            # بند ٤٩: الجزء المحصَّل الآن (فارغ = كل المتبقي).
            amount=data.get("amount"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def bounce(self, request, pk=None):
        """ارتداد شيك: سبب مكتوب وتاريخ إجراء (الافتراضي اليوم)."""
        cheque = self.get_object()
        data = _validated(ChequeActionSerializer, request)
        cheque = bounce_cheque(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            bounce_date=data.get("bounce_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_clearance(self, request, pk=None):
        """عكس تحصيل شيك محصَّل لتصحيح خطأ — بلا تسجيل ارتداد."""
        cheque = self.get_object()
        data = _validated(ChequeReverseClearanceSerializer, request)
        cheque = reverse_cheque_clearance(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            restore_status=data.get("restore_status") or None,
            action_date=data.get("action_date"),
            clearance=data.get("clearance"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse_bounce(self, request, pk=None):
        """عكس ارتداد شيك محصَّل — بسبب مكتوب: يعيد الشيك محصَّلًا ودفعته."""
        cheque = self.get_object()
        data = _validated(ChequeActionSerializer, request)
        cheque = reverse_bounce(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            action_date=data.get("bounce_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def revert_action(self, request, pk=None):
        """عكس إلغاء/إيداع/ارتداد قبل التحصيل — بسبب مكتوب."""
        cheque = self.get_object()
        data = _validated(ChequeActionSerializer, request)
        cheque = revert_cheque_action(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            action_date=data.get("cancel_date") or data.get("bounce_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء شيك: سبب مكتوب وتاريخ إجراء (الافتراضي اليوم)."""
        cheque = self.get_object()
        data = _validated(ChequeActionSerializer, request)
        cheque = cancel_cheque(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            cancel_date=data.get("cancel_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def stop(self, request, pk=None):
        """بند ٤٩: إيقاف صرف شيك صادر — تعليمة للمصرف بسبب مكتوب."""
        cheque = self.get_object()
        data = _validated(ChequeStopSerializer, request)
        cheque = stop_cheque_payment(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            stop_date=data.get("stop_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def lift_stop(self, request, pk=None):
        """بند ٤٩: إلغاء إيقاف الصرف وإعادة الشيك لما كان."""
        cheque = self.get_object()
        data = _validated(ChequeLiftStopSerializer, request)
        cheque = lift_cheque_stop(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            reason=data["reason"],
            action_date=data.get("action_date"),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def stop_presented(self, request, pk=None):
        """بند ٤٩: الشيك قُدِّم بعد الإيقاف — رُدّ، أو صُرف رغم الإيقاف."""
        cheque = self.get_object()
        data = _validated(ChequeStopPresentSerializer, request)
        account = data.get("treasury_account")
        active_branch = self.get_active_branch()
        if account is not None:
            assert_treasury_in_branch(account, active_branch)
        cheque = record_stop_presentment(
            cheque,
            user=request.user,
            active_branch=active_branch,
            presented_date=data.get("presented_date"),
            paid=bool(data.get("paid")),
            treasury_account=account,
            confirm_negative_treasury=coerce_confirm_flag(data.get("confirm_negative_treasury")),
            note=data.get("note") or "",
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=False, methods=["get"])
    def aging(self, request):
        """أعمار الشيكات المفتوحة بشرائح ومجاميع (وارد/صادر)."""
        kind = request.query_params.get("kind") or None
        if kind and kind not in (Cheque.Kind.RECEIVED, Cheque.Kind.ISSUED):
            return Response({"detail": "نوع الشيك غير معروف."}, status=status.HTTP_400_BAD_REQUEST)
        company = self.get_company()
        # نفس تصفية الفروع المستخدمة في الشيكات والمستحق: لا يرى مستخدم
        # فرع شيكات فرع آخر في التقرير.
        base = self.apply_branch_filter(Cheque.objects.filter(company=company)) if company else None
        report = cheque_aging(
            company,
            as_of_date=request.query_params.get("as_of") or None,
            kind=kind,
            base_queryset=base,
        )
        return Response(report)

    @_service_error
    @action(detail=True, methods=["post"])
    def fee(self, request, pk=None):
        """رسوم ارتداد يخصمها البنك: صرف من الخزينة على حساب مصروف."""
        cheque = self.get_object()
        data = _validated(ChequeBounceFeeSerializer, request)
        movement = charge_bounce_fee(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            **data,
        )
        return Response(
            {
                "transaction": movement.pk,
                "journal_entry": movement.journal_entry_id,
                "amount": str(movement.amount),
            },
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def replace(self, request, pk=None):
        """استبدال شيك مرتد بورقة جديدة مرتبطة به في الملاحظات."""
        cheque = self.get_object()
        data = _validated(ChequeReplaceSerializer, request)
        replacement = replace_cheque(
            cheque,
            user=request.user,
            active_branch=self.get_active_branch(),
            **data,
        )
        return Response(ChequeSerializer(replacement).data, status=status.HTTP_201_CREATED)

    def _due_page(self, request):
        """صفحة نتيجة «مستحق»: (page, page_size) من نفس حدود تصفح المشروع."""
        paginator = DefaultPagination()
        raw_size = request.query_params.get("page_size")
        try:
            page_size = int(raw_size) if raw_size not in (None, "") else paginator.page_size
            page = int(request.query_params.get("page") or 1)
        except (TypeError, ValueError):
            raise DRFValidationError({"page": "رقم الصفحة أو حجمها غير صالح."}) from None
        if page < 1 or page_size < 1:
            raise DRFValidationError({"page": "رقم الصفحة أو حجمها غير صالح."})
        return page, min(page_size, paginator.max_page_size)

    @action(detail=False, methods=["get"])
    def due(self, request):
        """المستحق اليوم/المتأخر/القريب — مقسّم على صفحات.

        القوائم الثلاث كانت تُعاد كاملة: فرع فيه مئات الشيكات المتأخرة
        يُرجع كل صفوفه في طلب واحد. الآن صفحة page_size (افتراضيًا 100)
        مع عدد كل مجموعة وhas_next؛ والشكل القديم (قوائم) محفوظ فما زال
        المستهلك القائم يقرأ due_today/overdue/due_soon كما هو.
        """
        groups_keys = ("due_today", "overdue", "due_soon", "under_collection")
        page, page_size = self._due_page(request)
        company = self.get_company()
        if company is None:
            return Response(
                {
                    **{key: [] for key in groups_keys},
                    "counts": {key: 0 for key in groups_keys},
                    "has_next": {key: False for key in groups_keys},
                    "page": page,
                    "page_size": page_size,
                }
            )
        groups = due_cheques(company)
        offset = (page - 1) * page_size
        payload = {}
        counts = {}
        has_next = {}
        for key, qs in groups.items():
            qs = self.apply_branch_filter(qs)
            counts[key] = qs.count()
            # التوسيم قبل التقطيع: annotate بعد slice على queryset مقطوع غير مضمون.
            page_qs = with_bounce_fees(qs)[offset : offset + page_size]
            payload[key] = ChequeSerializer(page_qs, many=True).data
            has_next[key] = offset + page_size < counts[key]
        payload["counts"] = counts
        payload["has_next"] = has_next
        payload["page"] = page
        payload["page_size"] = page_size
        return Response(payload)
