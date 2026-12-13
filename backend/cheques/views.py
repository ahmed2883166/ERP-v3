"""واجهات الشيكات — التسجيل بلا قيد، والتحصيل/الارتداد/الإلغاء
إجراءات صريحة من المحاسب؛ المشاهد يعرض فقط."""

import functools

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.list_filters import filter_by_date_range, filter_by_status
from core.pagination import DefaultPagination
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_treasury_in_branch,
    branch_from_request,
)
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .serializers import ChequeSerializer
from .services import (
    BANK_NAME_MAX,
    INVOICE_NUMBER_MAX,
    bounce_cheque,
    cancel_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
    due_cheques,
    refresh_due_cheques,
)
from django.db import transaction
from django.utils import timezone

READ = ("cheques", "view")

# قيم التأكيد الصريح كما في core.confirmations — "false" نصًا ليست تأكيدًا.
_TRUE_VALUES = {"1", "true", "yes", "on"}


def _confirmed(value):
    """علم تأكيد من الطلب: True أو None (لا تأكيد) فقط.

    تمرير القيمة كما وصلت إلى الخدمة كان يجعل "false" نصًا تعني تأكيدًا
    (bool("false") == True). None يترك القرار لوسيط الطلب الذي يقرأ
    الترويسة/الحمولة بنفسه.
    """
    if value is None or value is False:
        return None
    if value is True:
        return True
    return True if str(value).strip().lower() in _TRUE_VALUES else None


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


class ChequeViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Cheque.objects.select_related(
        "customer",
        "supplier",
        "treasury_account",
        "journal_entry",
        "reversal_entry",
        "company",
    )
    serializer_class = ChequeSerializer
    filter_backends = [SearchFilter]
    search_fields = [
        "cheque_number",
        "bank_name",
        "customer__name",
        "supplier__name",
        "related_invoice_number",
    ]
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "due": READ,
        "create": ("cheques", "create"),
        "partial_update": ("cheques", "edit"),
        # الإيداع انتقال حالة بلا قيد محاسبي، فيحتاج صلاحية التعديل فقط.
        "deposit": ("cheques", "edit"),
        "clear": ("cheques", "post"),
        "bounce": ("cheques", "reverse"),
        # CHQ-02: إلغاء الشيك يعكس أثره المحاسبي، فيحتاج صلاحية العكس لا التعديل.
        "cancel": ("cheques", "reverse"),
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
        if due == "today":
            qs = qs.filter(due_date=timezone.localdate(), status__in=(Cheque.Status.PENDING, Cheque.Status.DUE))
        elif due == "overdue":
            qs = qs.filter(due_date__lt=timezone.localdate(), status__in=(Cheque.Status.PENDING, Cheque.Status.DUE))
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة غير موجودة."}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data
        customer = supplier = account = None
        if data.get("customer"):
            try:
                customer = Customer.objects.get(pk=data["customer"], company=company)
            except (Customer.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "العميل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        if data.get("supplier"):
            try:
                supplier = Supplier.objects.get(pk=data["supplier"], company=company)
            except (Supplier.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "المورّد غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        if data.get("treasury_account"):
            try:
                account = TreasuryAccount.objects.get(pk=data["treasury_account"], company=company)
            except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب البنك غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            assert_treasury_in_branch(account, branch_from_request(request))
        try:
            cheque = create_cheque(
                company=company,
                kind=data.get("kind"),
                cheque_number=data.get("cheque_number"),
                bank_name=data.get("bank_name"),
                amount=data.get("amount"),
                issue_date=data.get("issue_date"),
                due_date=data.get("due_date"),
                customer=customer,
                supplier=supplier,
                related_invoice_id=data.get("related_invoice_id") or None,
                related_invoice_number=data.get("related_invoice_number") or "",
                treasury_account=account,
                notes=data.get("notes") or "",
                branch=self.get_branch_for_create(),
                created_by=request.user,
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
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
            if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE):
                return Response(
                    {"detail": "لا يمكن تعديل شيك بعد تحصيله أو ارتداده أو إلغائه."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            allowed = {"bank_name", "notes", "related_invoice_number", "treasury_account"}
            data = {k: v for k, v in request.data.items() if k in allowed}
            changed = []
            # نفس تحقق الإنشاء على الحقول القابلة للتعديل: بلا هذا كان
            # تعديل جزئي يقبل اسم بنك فارغًا أو رقم فاتورة أطول من الحقل
            # (خطأ قاعدة بيانات 500) بعد أن رفضه مسار الإنشاء.
            if "bank_name" in data:
                bank_name = str(data["bank_name"] or "").strip()
                if not bank_name:
                    return Response({"detail": "اسم البنك مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
                if len(bank_name) > BANK_NAME_MAX:
                    return Response(
                        {"detail": f"اسم البنك أطول من {BANK_NAME_MAX} حرفًا."}, status=status.HTTP_400_BAD_REQUEST
                    )
                cheque.bank_name = bank_name
                changed.append("bank_name")
            if "related_invoice_number" in data:
                number = "" if data["related_invoice_number"] is None else str(data["related_invoice_number"])
                number = number.strip()
                if len(number) > INVOICE_NUMBER_MAX:
                    return Response(
                        {"detail": f"رقم الفاتورة المرتبطة أطول من {INVOICE_NUMBER_MAX} حرفًا."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                cheque.related_invoice_number = number
                changed.append("related_invoice_number")
            if "notes" in data:
                cheque.notes = "" if data["notes"] is None else str(data["notes"])
                changed.append("notes")
            if "treasury_account" in data:
                if data["treasury_account"]:
                    try:
                        account = TreasuryAccount.objects.get(pk=data["treasury_account"], company=self.get_company())
                    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                        return Response({"detail": "حساب البنك غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
                    if account.kind != TreasuryAccount.Kind.BANK:
                        return Response(
                            {"detail": "حساب البنك يجب أن يكون من نوع بنك."}, status=status.HTTP_400_BAD_REQUEST
                        )
                    assert_treasury_in_branch(account, branch_from_request(request))
                    cheque.treasury_account = account
                else:
                    cheque.treasury_account = None
                changed.append("treasury_account")
            if changed:
                cheque.save(update_fields=changed)
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def deposit(self, request, pk=None):
        """إيداع الشيك في البنك للتحصيل — بلا أي قيد محاسبي."""
        cheque = self.get_object()
        cheque = deposit_cheque(
            cheque,
            user=request.user,
            deposit_date=request.data.get("deposit_date") or None,
            active_branch=self.get_active_branch(),
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def clear(self, request, pk=None):
        cheque = self.get_object()
        active_branch = self.get_active_branch()
        account = None
        if request.data.get("treasury_account"):
            try:
                account = TreasuryAccount.objects.get(pk=request.data["treasury_account"], company=self.get_company())
            except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
                return Response({"detail": "حساب البنك غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            assert_treasury_in_branch(account, active_branch)
        cheque = clear_cheque(
            cheque,
            user=request.user,
            treasury_account=account,
            clear_date=request.data.get("clear_date") or None,
            allocations=request.data.get("allocations"),
            # تأكيد الرصيد السالب يُقرأ من الطلب نفسه: بلا تمريره كانت
            # الخدمة تعتمد على سياق الطلب وحده، ومسار غير وسيط لا يراه.
            confirm_negative_treasury=_confirmed(request.data.get("confirm_negative_treasury")),
            active_branch=active_branch,
        )
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def bounce(self, request, pk=None):
        cheque = self.get_object()
        cheque = bounce_cheque(cheque, user=request.user, active_branch=self.get_active_branch())
        return Response(ChequeSerializer(cheque).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        cheque = self.get_object()
        cheque = cancel_cheque(cheque, user=request.user, active_branch=self.get_active_branch())
        return Response(ChequeSerializer(cheque).data)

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
            payload[key] = ChequeSerializer(qs[offset : offset + page_size], many=True).data
            has_next[key] = offset + page_size < counts[key]
        payload["counts"] = counts
        payload["has_next"] = has_next
        payload["page"] = page
        payload["page_size"] = page_size
        return Response(payload)
