"""واجهات المحاسبة: دليل الحسابات، القيود، ميزان المراجعة، القيد الافتتاحي."""

import datetime

from core.document_guards import assert_not_treasury_linked
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.history import DocumentHistoryMixin
from audit.services import audit_changes, audit_values, log_action, log_model_change
from core.cache_utils import TRIAL_BALANCE_TTL, trial_balance_cache_key
from core.confirmations import coerce_confirm_flag
from core.list_filters import filter_by_date_range, filter_by_status
from core.models import Company
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_company_wide_admin,
    branch_from_request,
    can_view_all_branches,
    company_from_request,
    report_branch_from_request,
)

from .account_links import account_link_sections, link_suggestions, set_account_link
from .journal_sources import (
    GROUP_TYPES,
    KNOWN_TYPES,
    SOURCE_GROUPS,
    resolve_source_numbers,
    source_label,
    source_types_for_document,
)
from .models import ChartOfAccount, JournalEntry, RecurringJournalTemplate
from .opening import opening_entry_status, post_opening_entry
from .serializers import (
    AccountingSettingsSerializer,
    ChartOfAccountSerializer,
    JournalCreateSerializer,
    JournalEntrySerializer,
    RecurringJournalTemplateSerializer,
)
from .services import (
    accounting_settings,
    generate_recurring_journals,
    journal_screen_reversal_allowed,
    post_draft_journal,
    post_journal,
    reverse_journal,
    trial_balance,
)
from cost_centers.models import CostCenter
from django.db import transaction
from django.db.models import Q
from core.clock import today as clock_today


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
        "confirm_estimated": ("accounting", "edit"),
    }

    @action(detail=False, methods=["post"], url_path="confirm-estimated")
    def confirm_estimated(self, request):
        """تأكيد جماعي موجّه لتصنيف تقديري (ق-5).

        {items: [{id, statement_class}]} لاختيار صريح لكل حساب، أو
        {confirm_suggested: true} لتأكيد المقترح من كلمات المدة الصريحة
        فقط — حساب بلا اقتراح (كلمة تمويل وحدها) يبقى تقديريًا ويُعدّ في
        `skipped_no_suggestion`، فلا يتحرك رقم بلا اختيار مستخدم.
        كل تأكيد حدث تدقيق قبل/بعد.
        """
        from django.db import transaction
        from rest_framework.exceptions import ValidationError as DRFValidationError

        from .statement_class import suggested_statement_class

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        assert_company_wide_admin(request.user, company, action="تأكيد تصنيف الحسابات")
        estimated = list(
            ChartOfAccount.objects.filter(company=company, statement_class_estimated=True).select_related("parent")
        )
        by_id = {account.pk: account for account in estimated}
        valid_by_kind = {
            "asset": {"CURRENT_ASSET", "NON_CURRENT_ASSET"},
            "liability": {"CURRENT_LIABILITY", "NON_CURRENT_LIABILITY"},
            "equity": {"EQUITY"},
            "revenue": {"REVENUE"},
            "expense": {"EXPENSE"},
        }
        decisions = {}
        if coerce_confirm_flag(request.data.get("confirm_suggested")) is True:
            for account in estimated:
                names, node, seen = [], account, set()
                while node is not None and node.pk not in seen:
                    seen.add(node.pk)
                    names.append(node.name_ar or "")
                    node = node.parent
                suggestion = suggested_statement_class(account.kind, names)
                if suggestion:
                    decisions[account.pk] = suggestion
        items = request.data.get("items") or []
        if not isinstance(items, list):
            raise DRFValidationError({"detail": "items يجب أن تكون قائمة."})
        for item in items:
            if not isinstance(item, dict) or item.get("id") not in by_id:
                raise DRFValidationError({"detail": "حساب غير موجود في قائمة التصنيف التقديري لهذه الشركة."})
            account = by_id[item["id"]]
            if item.get("statement_class") not in valid_by_kind.get(account.kind, set()):
                raise DRFValidationError({"detail": f"تصنيف غير صالح لحساب {account.code} ({account.kind})."})
            decisions[account.pk] = item["statement_class"]
        if not decisions:
            return Response(
                {
                    "confirmed": 0,
                    "skipped_no_suggestion": len(estimated),
                    "detail": "لا حساب له اقتراح من كلمات مدة صريحة — اختر تصنيف كل حساب بنفسك.",
                }
            )
        with transaction.atomic():
            for pk, new_class in sorted(decisions.items()):
                account = ChartOfAccount.objects.select_for_update().get(pk=pk, company=company)
                if not account.statement_class_estimated:
                    continue
                old_class = account.statement_class
                account.statement_class = new_class
                account.statement_class_estimated = False
                account.save(update_fields=["statement_class", "statement_class_estimated"])
                log_action(
                    user=request.user,
                    company=company,
                    action="update",
                    resource_type="chart_of_account",
                    object_id=account.pk,
                    label=f"{account.code} — {account.name_ar}",
                    details={
                        "event": "statement_class_confirmed",
                        "changes": [
                            {"field": "statement_class", "key": "statement_class", "old": old_class, "new": new_class}
                        ],
                    },
                )
        return Response(
            {
                "confirmed": len(decisions),
                "skipped_no_suggestion": len(estimated) - len(decisions),
                "remaining_estimated": ChartOfAccount.objects.filter(
                    company=company, statement_class_estimated=True
                ).count(),
            }
        )

    def get_queryset(self):
        qs = super().get_queryset()
        # ?treasury=1: حسابات النقدية والبنوك فقط — شاشة حساب الخزينة
        # كانت تعرض كل حسابات الأصول (عملاء، تأمينات، سلف، عهد سائقين)
        # فيختار المحاسب حسابًا لا يصح ربطه بخزينة.
        if self.request.query_params.get("treasury") in ("1", "true"):
            from .services import cash_bank_account_ids

            # الشجرة لا الكود الحرفي: حساب فرعي تحت «البنك» بنكٌ أيضًا،
            # وكانت القائمة تعرض 1000 و1010 فقط فيضيع البنك الجديد.
            qs = qs.filter(pk__in=cash_bank_account_ids(company_from_request(self.request)))
        # ?tree=1300: حسابات شجرة واحدة (الجذر وكل فروعه) — قوائم
        # المقدمات والمستحقات والعهد والدفعات المقدمة تختار منها فقط.
        tree_root = (self.request.query_params.get("tree") or "").strip()
        if tree_root:
            from .services import tree_account_ids

            qs = qs.filter(pk__in=tree_account_ids(company_from_request(self.request), tree_root))
        # ?estimated=1: الحسابات التي جاء تصنيفها من تخمين الاسم — شاشة
        # دليل الحسابات تعرضها في قائمة «تصنيف تقديري — أكّده».
        if self.request.query_params.get("estimated") in ("1", "true"):
            qs = qs.filter(statement_class_estimated=True)
        return qs

    def perform_create(self, serializer):
        """إنشاء حساب فرعي تحت النقدية/البنك ينشئ سجل خزينته معه.

        البنك والخزينة حقيقة واحدة: حساب في الدليل له وجه تشغيلي في
        الخزينة. بلا هذا الربط يُنشئ المستخدم البنك في دليل الحسابات
        فلا يجده في «الخزينة والبنوك» ولا في مطابقة البنك ولا في
        الشيكات، ويُضطر لإدخاله مرتين.
        """
        account = (
            serializer.save(company=self.get_company())
            if self.get_company() is not None and "company" in serializer.fields
            else serializer.save()
        )
        from treasury.services import ensure_ledger_treasury_account

        ensure_ledger_treasury_account(
            account,
            branch=branch_from_request(self.request),
            user=getattr(self.request, "user", None),
        )

    def perform_destroy(self, instance):
        from django.db.models import ProtectedError

        from rest_framework.exceptions import ValidationError as DRFValidationError

        # الفحوص نفسها في ChartOfAccount.delete (كل المسارات لا الشاشة وحدها)؛
        # هنا يبقى تحويل ProtectedError من بقية المفاتيح إلى رسالة عربية.
        try:
            instance.delete()
        except ProtectedError:
            raise DRFValidationError("الحساب مستخدم في سجلات أخرى — لا يمكن حذفه.") from None


# حقول ربط الحسابات في سطر التدقيق: كل ربط يوجّه ترحيل الشركة كلها،
# وتغييره بصمت يغيّر أرقام كل تقرير بعد تاريخه.
_ACCOUNTING_SETTINGS_AUDIT_FIELDS = (
    "company_id",
    "unbilled_revenue_account_id",
    "unbilled_receivable_account_id",
    "transport_cost_account_id",
    "expired_package_revenue_account_id",
    "owner_payable_account_id",
    "owner_wht_account_id",
    "owner_insurance_account_id",
    "owner_savings_account_id",
    "accrued_expense_account_id",
    "trip_expense_account_id",
    "lc_margin_account_id",
    "medical_claims_provision_account_id",
    "export_cost_account_id",
)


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
        instance = accounting_settings(company)
        before = audit_values(instance, _ACCOUNTING_SETTINGS_AUDIT_FIELDS)
        serializer = AccountingSettingsSerializer(
            instance,
            data=request.data,
            partial=True,
            context={"request": request, "company": company},
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        changes = audit_changes(before, audit_values(instance, _ACCOUNTING_SETTINGS_AUDIT_FIELDS))
        if changes:
            log_action(
                user=request.user,
                company=company,
                action="update",
                resource_type="accounting_settings",
                object_id=instance.pk,
                label=f"ربط حسابات {company.name}",
                details={
                    "event": "accounting_settings_updated",
                    "changes": changes,
                    "actor_id": request.user.pk,
                    "actor_username": request.user.username,
                },
            )
        return Response(serializer.data)


class AccountLinksView(APIView):
    """شاشة ربط الحسابات المحاسبية: كل روابط الشركة في مكان واحد.

    القراءة تعرض كل ربط بحسابه الحالي، والتعديل يخصّ ربطًا واحدًا في كل
    طلب (مصدر + حقل) بعد فحص الشركة والنشاط والنوع. الربط إعداد للشركة
    كلها، فلا تكفيه صلاحية تعديل فرع واحد.
    """

    permission_map = {"get": ("accounting", "view"), "patch": ("accounting", "edit")}

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"sections": account_link_sections(company)})

    def patch(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        assert_company_wide_admin(request.user, company, action="تعديل روابط الحسابات المحاسبية")
        source_key = request.data.get("source")
        field_name = request.data.get("field")
        if not source_key or not field_name:
            return Response(
                {"detail": "حدّد الربط المطلوب تعديله (source و field)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            row = set_account_link(
                company,
                source_key=source_key,
                field_name=field_name,
                account_id=request.data.get("account"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="account_link",
            object_id=company.pk,
            label=f"ربط حساب {field_name}",
            details={
                "event": "account_link_updated",
                "source": source_key,
                "field": field_name,
                "account": row.get("account"),
                "actor_id": request.user.pk,
            },
        )
        return Response(row)


class AccountLinkSuggestionsView(APIView):
    """اقتراحات ربط للأدوار غير المربوطة — **قراءة فقط، بلا أي حفظ**.

    الواجهة تعرض الاقتراحات، والمستخدم يوافق على الكل أو صفًا صفًا، والحفظ
    بعدها يمرّ على `AccountLinksView.patch` نفسه (فحص الشركة والنشاط والنوع).
    """

    permission_map = {"get": ("accounting", "view")}

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"suggestions": link_suggestions(company)})


class JournalEntryViewSet(DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    history_resource_type = "journal_entry"
    queryset = JournalEntry.objects.select_related("company", "currency").prefetch_related(
        # السطور تُجلب مع حساباتها وأطرافها ومراكز تكلفتها في استعلامات
        # الصفحة وحدها: عمود الطرف في التفاصيل واسم طرف القيد لا يفتحان
        # استعلامًا لكل سطر.
        "lines__account",
        "lines__cost_center",
        "lines__customer",
        "lines__supplier",
    )
    serializer_class = JournalEntrySerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "description", "source_id"]
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        "history": ("accounting", "view"),
        "for_document": ("accounting", "view"),
        "create": ("accounting", "post"),
        "destroy": ("accounting", "delete"),
        "cancel": ("accounting", "post"),
        "reverse": ("accounting", "reverse"),
        "post_draft": ("accounting", "post"),
        "source_groups": ("accounting", "view"),
    }

    def perform_destroy(self, instance):
        """حذف المسودة فقط — القيد المرحّل لا يُحذف أبدًا.

        قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): القيد **المرحّل** ممنوع حذفه نهائيًا
        (من الشاشة ومن قاعدة البيانات)، وتصحيحه بقيد عكسي. أما المسودة فما
        دخلتش الدفاتر ولا الأرصدة، فحذفها مسموح ويُسجَّل لقطة كاملة في
        التدقيق قبل اختفاء الصف. الحالة «ملغى» تبقى في السجل ولا تُحذف.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError

        if instance.status != JournalEntry.Status.DRAFT:
            raise DRFValidationError({"detail": "لا يمكن حذف قيد غير مسودة — القيد المرحّل يُعكس بدل أن يُحذف."})
        # قاعدة أحمد (٢٨/١٢): القيد الذي حرّك خزينة/بنك لا يُحذف ولو كان مسودة.
        assert_not_treasury_linked(instance, label="القيد")
        log_model_change(
            instance=instance,
            fields=("number", "entry_date", "description", "status", "branch", "source_type", "source_id"),
            action="delete",
            resource_type="journal_entry",
            user=self.request.user,
            label=str(instance),
        )
        super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """إلغاء مسودة قيد: تبقى في السجل بحالة «ملغى» ولا تُحذف أبدًا.

        قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): القيد لا يُحذف — لا من الشاشة ولا من
        قاعدة البيانات. المسودة كانت تُحذف حذفًا نهائيًا من هنا ومن شاشة
        القيود (كان مخرجها الوحيد)؛ الآن لها مخرج يحفظ أثرها: الحالة تصير
        CANCELLED، والسطور تبقى كما هي، والأرصدة لا تتأثر لأن
        EFFECTIVE_STATUSES تشمل المرحّل والمعكوس وحدهما.

        القيد المرحّل لا يُلغى من هنا: تصحيحه بقيد عكسي حتى يبقى الطرفان
        ظاهرين في الدفاتر.
        """
        entry = self.get_object()
        with transaction.atomic():
            locked = JournalEntry.objects.select_for_update().get(pk=entry.pk)
            if locked.status == JournalEntry.Status.CANCELLED:
                return Response(JournalEntrySerializer(locked).data)
            if locked.status != JournalEntry.Status.DRAFT:
                return Response(
                    {"detail": "لا يمكن إلغاء قيد مرحّل — اعكسه بدلًا من إلغائه."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            log_model_change(
                instance=locked,
                fields=("number", "entry_date", "description", "status", "branch", "source_type", "source_id"),
                action="cancel",
                resource_type="journal_entry",
                user=request.user,
                label=str(locked),
                details={"event": "journal_draft_cancelled", "from_status": locked.status},
            )
            locked.status = JournalEntry.Status.CANCELLED
            locked.save(update_fields=["status"])
        return Response(JournalEntrySerializer(locked).data)

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "entry_date")
        qs = self._filter_source(qs)
        return self.apply_branch_filter(qs)

    def _filter_source(self, qs):
        """قيود مصادر محددة: ?source_type=sales_invoice,purchase_invoice،
        أو ?source_group=sales,purchases — اختيار أكثر من مصدر في الطلب نفسه.

        القيمة المفردة تعمل كما كانت (‏?source_group=sales).
        """
        types = self._multi_values("source_type")
        # ?source_id=123 — قيود مستند واحد بعينه (شاشة المستند تعرض قيودها).
        source_id = (self.request.query_params.get("source_id") or "").strip()
        if source_id:
            qs = qs.filter(source_id=source_id)
        if types:
            # القيد اليدوي يُخزَّن بلا مصدر ("")، وتمرّره الشاشة باسم
            # manual — فيُطابق الاثنين بدل أن يختلط الفراغ بغياب الفلتر.
            if "manual" in types and "" not in types:
                types = [*types, ""]
            return qs.filter(source_type__in=types)
        groups = self._multi_values("source_group")
        if not groups:
            return qs
        selected: set[str] = set()
        include_other = False
        for group in groups:
            if group == "other":
                include_other = True
                continue
            group_types = GROUP_TYPES.get(group)
            if not group_types:
                return qs.none()
            selected.update(group_types)
        if not selected and not include_other:
            return qs.none()
        condition = Q(source_type__in=sorted(selected)) if selected else Q(pk__in=[])
        if include_other:
            condition |= ~Q(source_type__in=sorted(KNOWN_TYPES))
        return qs.filter(condition)

    def _multi_values(self, key):
        """قيم معامل متعدد: مكرر (?k=a&k=b) أو مفصول بفواصل (?k=a,b)."""
        values: list[str] = []
        for raw in self.request.query_params.getlist(key):
            for part in (raw or "").split(","):
                value = part.strip()
                if value and value not in values:
                    values.append(value)
        return values

    def list(self, request, *args, **kwargs):
        """قائمة القيود — أرقام المستندات الأصلية تُقرأ دفعة واحدة للصفحة.

        استعلام لكل نوع مصدر حاضر في الصفحة، لا استعلام لكل صف: صفحة
        ١٠٠ قيد من فواتير البيع تُكلّف استعلامًا واحدًا إضافيًا.
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        rows = page if page is not None else list(queryset)
        context = self.get_serializer_context()
        context["source_numbers"] = resolve_source_numbers(rows)
        serializer = self.get_serializer(rows, many=True, context=context)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=["get"], url_path="source-groups")
    def source_groups(self, request):
        """مجموعات المصادر المتاحة فعليًا لهذه الشركة، وكل نوع داخلها بعدده.

        `types` تُغذّي الفلتر المتعدد في الشاشة (تسمية عربية + عدد لكل نوع)،
        والمجموعة تجمعها. المجموعة الفارغة لا تُعاد."""
        from django.db.models import Count

        qs = self.apply_branch_filter(self.get_company_queryset())
        counts = {row["source_type"]: row["total"] for row in qs.values("source_type").annotate(total=Count("id"))}
        groups = []
        for key, label, types in SOURCE_GROUPS:
            total = sum(counts.get(t, 0) for t in types)
            if not total:
                continue
            groups.append(
                {
                    "key": key,
                    "label": label,
                    "count": total,
                    "types": [
                        {"value": t, "label": source_label(t), "count": counts.get(t, 0)}
                        for t in types
                        if counts.get(t, 0)
                    ],
                }
            )
        other_types = [
            {"value": source, "label": source_label(source), "count": total}
            for source, total in sorted(counts.items())
            if source not in KNOWN_TYPES
        ]
        other = sum(row["count"] for row in other_types)
        if other:
            groups.append({"key": "other", "label": "مصادر أخرى", "count": other, "types": other_types})
        return Response({"groups": groups, "total": sum(counts.values())})

    def get_company_queryset(self):
        return JournalEntry.objects.filter(company=self.get_company())

    @action(detail=False, methods=["get"], url_path="for-document")
    def for_document(self, request):
        """قيود مستند أصلي واحد — الربط العكسي من المستند إلى قيده.

        تُستدعى من صفحة المستند (‏/documents/<نوع الورقة>/<المعرّف>) بنوع
        ورقة الطباعة نفسه؛ الخريطة «نوع الورقة ← نوع المصدر» هنا فيبقى
        المصدر واحدًا في الخادم لا نسخة ثانية في الواجهة. مستند بلا قيد
        (مسودة لم تُرحّل، أو ورقة ليست مستندًا محاسبيًا) يرجع قائمة فارغة.
        """
        doc_type = (request.query_params.get("doc_type") or "").strip()
        doc_id = (request.query_params.get("doc_id") or "").strip()
        source_types = source_types_for_document(doc_type)
        if not source_types or not doc_id.isdigit():
            return Response({"entries": [], "source_types": source_types})
        qs = (
            self.apply_branch_filter(self.get_company_queryset())
            .filter(source_type__in=source_types, source_id=doc_id)
            .order_by("entry_date", "id")
        )
        entries = [
            {
                "id": entry.pk,
                "number": entry.number or "",
                "entry_date": entry.entry_date,
                "status": entry.status,
                "source_type": entry.source_type,
                "source_label": source_label(entry.source_type),
            }
            for entry in qs[:50]
        ]
        return Response({"entries": entries, "source_types": source_types})

    def create(self, request, *args, **kwargs):
        """قيد يدوي — يمر عبر post_journal (متوازن + فترة مفتوحة)."""
        serializer = JournalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        company = self.get_company()
        if company is None:
            # بلا شركة نشطة للطلب: الشركة من الحمولة تُقبل فقط لو كانت شركة
            # المستخدم نفسه (أو مشرف عام) — وإلا صار الحقل بابًا للكتابة في
            # دفاتر شركة أخرى.
            try:
                company = Company.objects.get(pk=data["company"])
            except Company.DoesNotExist:
                return Response(
                    {"detail": "الشركة غير موجودة."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not request.user.is_superuser and company.pk != getattr(request.user, "company_id", None):
                return Response(
                    {"detail": "الشركة المطلوبة ليست شركتك."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        try:
            payload_lines = [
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
                    # طرف السطر يُمرَّر بمعرّفه، وpost_journal يتحقق من
                    # أنه من شركة القيد (كائن أو معرّف).
                    "customer": line.get("customer"),
                    "supplier": line.get("supplier"),
                }
                for line in data["lines"]
            ]
            # حد اعتماد القيد اليدوي (M-035): مدين المصروفات/الخصم فوق حد
            # الشركة يُحفظ مسودة ولا يُرحَّل حتى يُعتمد من غير منشئه.
            from approvals.services import P_AND_L_ACCOUNT_KINDS

            # نفس مجموعة البوابة (قائمة الدخل: مصروفات وإيرادات) — وإلا فقيد
            # مدينه على حساب إيراد يمرّ بلا مسودة وبلا بوابة أصلًا.
            expense_debits = sum(
                (line["debit"] or 0) for line in payload_lines if line["account"].kind in P_AND_L_ACCOUNT_KINDS
            )
            needs_approval = expense_debits > (company.manual_journal_approval_threshold or 0)
            entry = post_journal(
                company=company,
                entry_date=data["entry_date"],
                description=data.get("description") or "",
                lines=payload_lines,
                source_type="",
                source_id="",
                created_by=request.user,
                # القيد اليدوي يُنسب للفرع النشط (أو فرع المستخدم بلا
                # اختيار) حتى يظهر في ميزان/تقارير الفرع نفسه؛ اختيار
                # «كل الفروع» يجعله قيدًا على مستوى الشركة (بلا فرع).
                branch=branch_from_request(request),
                as_draft=needs_approval,
            )
        except (ValueError, ChartOfAccount.DoesNotExist, CostCenter.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if entry.status == JournalEntry.Status.DRAFT:
            payload = JournalEntrySerializer(entry).data
            payload["approval_required"] = True
            payload["detail"] = (
                "القيد محفوظ كمسودة: مدين المصروفات/الخصم يتجاوز حد اعتماد الشركة. "
                "أنشئ طلب اعتماد مالي عليه واعتمده من غير منشئ القيد، ثم رحّله من زر الترحيل."
            )
            return Response(payload, status=status.HTTP_201_CREATED)
        return Response(JournalEntrySerializer(entry).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="post")
    def post_draft(self, request, pk=None):
        """ترحيل قيد مسودة بعد اعتماده (M-035) — يُرقَّم ويُرحَّل."""
        entry = self.get_object()
        try:
            posted = post_draft_journal(
                entry,
                created_by=request.user,
                confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
                # تأكيد تجاوز الموازنة لا يُمرَّر من الجسم مباشرة: الوسيط
                # يلتقطه من الترويسة/الجسم ويضعه في سياق الطلب، فيُفحص
                # معه شرط الصلاحية `budgets:override` (بند ١٦٥).
                confirm_budget_overrun=None,
            )
        except (ValueError, ChartOfAccount.DoesNotExist, CostCenter.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(posted).data)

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
            new_entry = reverse_journal(
                entry, created_by=request.user, entry_date=request.data.get("entry_date") or None
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(new_entry).data)


class TrialBalanceView(APIView):
    """ميزان المراجعة: GET ?company=<id>&date_from=&date_to="""

    required_permission = ("reports", "view")

    @staticmethod
    def _date_param(value):
        """نص تاريخ الواجهة ← date أو None؛ False للنص غير الصحيح.

        كان النص الخام يُمرَّر إلى `trial_balance` بلا تحليل: صيغة خاطئة
        تصل إلى `date.fromisoformat` داخل الخدمة فترجع 500، وفترة معكوسة
        تمرّ بلا اعتراض.
        """
        if not value:
            return None
        try:
            return datetime.date.fromisoformat(str(value))
        except ValueError:
            return False

    def get(self, request):
        # الشركة من الطلب وحده: لا احتياطي ?company=<id> يتيح قراءة ميزان
        # شركة أخرى بمجرد تخمين معرّفها — الشركة النشطة هي النطاق دائمًا.
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
        # قراءة ساخنة (لوحة المعلومات): تُخزَّن 60 ثانية وتُبطَل عند كل
        # ترحيل/عكس قيد — فلا يرى المستخدم رصيدًا قديمًا بعد ترحيله.
        from django.core.cache import cache

        date_from = self._date_param(request.query_params.get("date_from"))
        date_to = self._date_param(request.query_params.get("date_to"))
        if date_from is False or date_to is False:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        if date_from is not None and date_to is not None and date_from > date_to:
            # فترة معكوسة: يوم واحد (من = إلى) مقبول، والمعكوس يُرفض صراحةً
            # بدل ميزان بأرقام لا معنى لها.
            return Response(
                {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        date_from = date_from.isoformat() if date_from else None
        date_to = date_to.isoformat() if date_to else None
        # نطاق الفرع كما في تقارير /reports: الاختيار الصريح، وإلا فرع
        # المستخدم — فمستخدم محدود بفرع لا يقرأ ميزان فرع آخر؛ وكل
        # الفروع (شاملة القيود بلا فرع) لمدير الشركة/حامل branch:all.
        branch = report_branch_from_request(request)
        key = trial_balance_cache_key(company.pk, date_from, date_to, branch.pk if branch else None)
        result = cache.get(key)
        if result is None:
            result = trial_balance(company, date_from=date_from, date_to=date_to, branch=branch)
            cache.set(key, result, TRIAL_BALANCE_TTL)
        # ?export=xlsx|csv: نفس النتيجة المعروضة (نفس الفلاتر والفرع
        # والصلاحية) كملف Excel/CSV — بدل تنزيل JSON باسم xlsx.
        # استيراد كسول: reports يستورد accounting في الأعلى.
        from reports.exporting import export_response

        exported = export_response(request, result, "trial-balance", company=company, branch=branch)
        return exported if exported is not None else Response(result)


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
            # الافتتاحي على مستوى الشركة: يحتاج نطاق كل الفروع.
            assert_company_wide_admin(request.user, company, action="عرض افتتاحي الشركة كلها")
            branch = None
        elif raw_branch is not None:
            try:
                requested = company.branches.filter(pk=int(raw_branch)).first()
            except (TypeError, ValueError):
                requested = None
            if requested is None:
                return Response({"detail": "الفرع غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
            # ?branch=<id> كان يُقرأ من الشركة بلا فحص نطاق: مستخدم محدود
            # بفرع يقرأ حالة افتتاحي فرع آخر ومجاميعه.
            if requested.pk != getattr(request.user, "branch_id", None) and not can_view_all_branches(
                request.user, company
            ):
                return Response({"detail": "الفرع خارج نطاقك."}, status=status.HTTP_403_FORBIDDEN)
            branch = requested
        # ?date=YYYY-MM-DD: فحص السنة المالية المختارة قبل الإرسال (period_open).
        raw_date = request.query_params.get("date")
        entry_date = None
        if raw_date:
            try:
                entry_date = datetime.date.fromisoformat(str(raw_date))
            except ValueError:
                return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(opening_entry_status(company, branch, entry_date=entry_date))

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
            entry_date = datetime.date.fromisoformat(raw_date) if raw_date else clock_today()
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
            # الفرع من الحمولة بلا فحص نطاق: حامل accounting:post على فرع
            # كان يرحّل افتتاحيًا لفرع آخر.
            if branch.pk != getattr(request.user, "branch_id", None) and not can_view_all_branches(
                request.user, company
            ):
                return Response({"detail": "الفرع خارج نطاقك."}, status=status.HTTP_403_FORBIDDEN)
        else:
            # بلا فرع = افتتاحي الشركة كلها.
            assert_company_wide_admin(request.user, company, action="ترحيل افتتاحي الشركة كلها")
        try:
            entry = post_opening_entry(company, lines, entry_date, user=request.user, branch=branch)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JournalEntrySerializer(entry).data, status=status.HTTP_201_CREATED)


class RecurringJournalTemplateViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """قوالب القيود المتكررة (ه١): تعريف، وتوليد يدوي للمستحق.

    التوليد الافتراضي مسودة يراجعها المحاسب ويُرحّلها؛ والقالب الذي يختار
    «ترحيل تلقائي» يُرحَّل عند التوليد. التشغيل المتكرر لا يكرر قيدًا:
    المفتاح هو (القالب، تاريخ الاستحقاق).
    """

    queryset = RecurringJournalTemplate.objects.prefetch_related("lines__account").all()
    serializer_class = RecurringJournalTemplateSerializer
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        "create": ("accounting", "edit"),
        "update": ("accounting", "edit"),
        "partial_update": ("accounting", "edit"),
        "destroy": ("accounting", "edit"),
        "generate": ("accounting", "post"),
    }

    @action(detail=True, methods=["post"])
    def generate(self, request, pk=None):
        """توليد قيود هذا القالب المستحقة حتى تاريخ (أو اليوم)."""
        template = self.get_object()
        raw_date = request.data.get("date")
        today = datetime.date.fromisoformat(raw_date) if raw_date else timezone.localdate()
        result = generate_recurring_journals(
            today=today,
            company=self.get_company(),
            template_ids=[template.pk],
            dry_run=bool(request.data.get("dry_run")),
        )
        return Response(result)
