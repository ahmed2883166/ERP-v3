"""واجهات المحاسبة: دليل الحسابات، القيود، ميزان المراجعة، القيد الافتتاحي."""

import datetime

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from core.cache_utils import TRIAL_BALANCE_TTL, trial_balance_cache_key
from core.list_filters import filter_by_date_range, filter_by_status
from core.models import Company
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_company_wide_admin,
    branch_from_request,
    company_from_request,
    report_branch_from_request,
)

from .models import ChartOfAccount, JournalEntry
from .opening import opening_entry_status, post_opening_entry
from .serializers import (
    AccountingSettingsSerializer,
    ChartOfAccountSerializer,
    JournalCreateSerializer,
    JournalEntrySerializer,
)
from .services import (
    accounting_settings,
    journal_screen_reversal_allowed,
    post_journal,
    reverse_journal,
    trial_balance,
)
from cost_centers.models import CostCenter
from django.utils import timezone


class ChartOfAccountViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = ChartOfAccount.objects.select_related("parent")
    serializer_class = ChartOfAccountSerializer
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        "create": ("accounting", "create"),
        "update": ("accounting", "edit"),
        "partial_update": ("accounting", "edit"),
        "destroy": ("accounting", "delete"),
    }


class AccountingSettingsView(APIView):
    """ربط الحسابات المحاسبية للشركة — قراءة وتعديل جزئي."""

    permission_map = {"get": ("accounting", "view"), "patch": ("accounting", "edit")}

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = AccountingSettingsSerializer(
            accounting_settings(company), context={"request": request, "company": company}
        )
        return Response(serializer.data)

    def patch(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        # ربط الحسابات المحاسبية إعداد واحد للشركة كلها: تعديله من فرع
        # واحد يغيّر ترحيل كل الفروع، فلا تكفيه صلاحية accounting:edit.
        assert_company_wide_admin(request.user, company, action="تعديل الإعدادات المحاسبية")
        serializer = AccountingSettingsSerializer(
            accounting_settings(company),
            data=request.data,
            partial=True,
            context={"request": request, "company": company},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class JournalEntryViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = JournalEntry.objects.select_related("company", "currency").prefetch_related("lines__account")
    serializer_class = JournalEntrySerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "description", "source_id"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        "create": ("accounting", "post"),
        "reverse": ("accounting", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "entry_date")
        return self.apply_branch_filter(qs)

    def create(self, request, *args, **kwargs):
        """قيد يدوي — يمر عبر post_journal (متوازن + فترة مفتوحة)."""
        serializer = JournalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        company = self.get_company()
        if company is None:
            try:
                company = Company.objects.get(pk=data["company"])
            except Company.DoesNotExist:
                return Response(
                    {"detail": "الشركة غير موجودة."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            entry = post_journal(
                company=company,
                entry_date=data["entry_date"],
                description=data.get("description") or "",
                lines=[
                    {
                        "account": ChartOfAccount.objects.get(pk=line["account"], company=company),
                        "debit": line["debit"],
                        "credit": line["credit"],
                        "description": line.get("description") or "",
                        "cost_center": (
                            CostCenter.objects.get(pk=line["cost_center"], company=company)
                            if line.get("cost_center")
                            else None
                        ),
                    }
                    for line in data["lines"]
                ],
                source_type="",
                source_id="",
                created_by=request.user,
                # القيد اليدوي يُنسب للفرع النشط (أو فرع المستخدم بلا
                # اختيار) حتى يظهر في ميزان/تقارير الفرع نفسه؛ اختيار
                # «كل الفروع» يجعله قيدًا على مستوى الشركة (بلا فرع).
                branch=branch_from_request(request),
            )
        except (ValueError, ChartOfAccount.DoesNotExist, CostCenter.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(entry).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """عكس قيد مرحّل."""
        entry = self.get_object()
        if not journal_screen_reversal_allowed(entry):
            return Response(
                {"detail": "هذا قيد مستند — ألغِ المستند من شاشته ليتبع الإلغاء مخزونه وحالته وضريبته."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            new_entry = reverse_journal(entry, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(new_entry).data)


class TrialBalanceView(APIView):
    """ميزان المراجعة: GET ?company=<id>&date_from=&date_to="""

    required_permission = ("accounting", "view")

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            company_id = request.query_params.get("company")
            company = Company.objects.filter(pk=company_id).first() if company_id else None
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        # قراءة ساخنة (لوحة المعلومات): تُخزَّن 60 ثانية وتُبطَل عند كل
        # ترحيل/عكس قيد — فلا يرى المستخدم رصيدًا قديمًا بعد ترحيله.
        from django.core.cache import cache

        date_from = request.query_params.get("date_from")
        date_to = request.query_params.get("date_to")
        # نطاق الفرع كما في تقارير /reports: الاختيار الصريح، وإلا فرع
        # المستخدم — فمستخدم محدود بفرع لا يقرأ ميزان فرع آخر؛ وكل
        # الفروع (شاملة القيود بلا فرع) لمدير الشركة/حامل branch:all.
        branch = report_branch_from_request(request)
        key = trial_balance_cache_key(company.pk, date_from, date_to, branch.pk if branch else None)
        result = cache.get(key)
        if result is None:
            result = trial_balance(company, date_from=date_from, date_to=date_to, branch=branch)
            cache.set(key, result, TRIAL_BALANCE_TTL)
        return Response(result)


class OpeningEntryView(APIView):
    """القيد الافتتاحي العام — GET للحالة، POST للترحيل."""

    required_permission = ("accounting", "view")

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الحالة: ?branch=<id> لفرع محدد، و?branch=all/company لقيد
        # الشركة بلا فرع، والغياب يعني فرع المستخدم النشط (نفس نطاق بقية
        # الشاشات) — وإلا رأى مستخدم الفرع «لا قيد» بعد ما رحّل افتتاحي
        # فرعه، ولا يظهر فرع القيد في رد الحالة.
        from core.permissions import branch_from_request

        branch = branch_from_request(request)
        raw_branch = request.query_params.get("branch")
        if raw_branch in ("", "all", "company"):
            branch = None
        elif raw_branch is not None:
            try:
                branch = company.branches.filter(pk=int(raw_branch)).first()
            except (TypeError, ValueError):
                branch = None
            if branch is None:
                return Response({"detail": "الفرع غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(opening_entry_status(company, branch))

    def post(self, request):
        from permissions.services import user_has_permission

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        if not user_has_permission(request.user, company, "accounting", "post"):
            return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
        raw_lines = request.data.get("lines") or []
        raw_date = request.data.get("entry_date")
        try:
            entry_date = datetime.date.fromisoformat(raw_date) if raw_date else timezone.localdate()
        except ValueError:
            return Response({"detail": "التاريخ غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        lines = []
        for index, raw in enumerate(raw_lines, start=1):
            account = raw.get("account")
            if isinstance(account, str):
                account = ChartOfAccount.objects.filter(company=company, code=account).first()
                if account is None:
                    return Response(
                        {"detail": f"السطر {index}: الحساب {raw.get('account')} غير موجود."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            elif isinstance(account, int):
                account = ChartOfAccount.objects.filter(pk=account, company=company).first()
                if account is None:
                    return Response({"detail": f"السطر {index}: الحساب غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            else:
                # سطر بلا حساب صالح كان يُسقَط بصمت فيُرحَّل القيد ناقصًا.
                return Response(
                    {"detail": f"السطر {index}: الحساب مطلوب (كود الحساب أو معرّفه)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            lines.append(
                {
                    "account": account,
                    "debit": raw.get("debit") or "0",
                    "credit": raw.get("credit") or "0",
                }
            )
        branch = None
        raw_branch = request.data.get("branch")
        if raw_branch not in (None, "", "all"):
            try:
                branch = company.branches.filter(pk=int(raw_branch)).first()
            except (TypeError, ValueError):
                branch = None
            if branch is None:
                return Response({"detail": "الفرع غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            entry = post_opening_entry(company, lines, entry_date, user=request.user, branch=branch)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(entry).data, status=status.HTTP_201_CREATED)
