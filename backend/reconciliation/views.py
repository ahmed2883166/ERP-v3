"""واجهات مطابقة البنك — المحاسب يطابَق ويكمل؛ المشاهد يعرض فقط."""

import functools
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from accounting.models import JournalEntry
from core.permissions import BranchScopedMixin, CompanyScopedMixin, assert_treasury_in_branch, branch_from_request
from treasury.models import TreasuryAccount

from .models import BankReconciliation, StatementImportMapping, StatementLine
from .serializers import (
    BankReconciliationDetailSerializer,
    BankReconciliationSerializer,
    StatementImportMappingSerializer,
    StatementLineSerializer,
    StatementMatchAllocationSerializer,
)
from .services import (
    _summary_for_api,
    add_statement_line,
    complete_reconciliation,
    compute_summary,
    confirm_match_allocations,
    create_reconciliation,
    delete_statement_line,
    import_statement_csv,
    match_proposals,
    match_statement_line,
    preview_statement_import,
    reopen_reconciliation,
    create_entry_from_statement_line,
    unmatch_statement_line,
)

READ = ("reconciliation", "view")
# نفس أعلام النظام في tax/views: "1"/"true"/"yes" فقط تُقرأ صحيحة.
_TRUE_FLAGS = {"1", "true", "yes"}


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


class BankReconciliationViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = BankReconciliation.objects.select_related(
        "treasury_account",
        "company",
        "completed_by",
        "created_by",
    )
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    # المطابقة فرعُها فرعُ حساب البنك المطابَق: قائمة وسجلًا وتعديلًا
    # وإكمالًا وإعادة فتح وحذفًا. كانت الواجهة شركةً فقط، فكان محاسب
    # فرع يطابَق ويُكمل ويُعيد فتح مطابقة بنك فرع آخر بمعرفة رقمها.
    branch_field = "treasury_account__branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("reconciliation", "create"),
        "partial_update": ("reconciliation", "edit"),
        "destroy": ("reconciliation", "delete"),
        "add_statement_line": ("reconciliation", "edit"),
        "delete_statement_line": ("reconciliation", "edit"),
        "match": ("reconciliation", "edit"),
        "unmatch": ("reconciliation", "edit"),
        "complete": ("reconciliation", "post"),
        "reopen": ("reconciliation", "post"),
        "import_preview": ("reconciliation", "edit"),
        "import_csv": ("reconciliation", "edit"),
        "proposals": READ,
        "confirm_match": ("reconciliation", "edit"),
        "import_mappings": READ,  # POST يُفحص داخل الإجراء (edit)
    }

    def get_serializer_class(self):
        if self.action == "retrieve":
            return BankReconciliationDetailSerializer
        return BankReconciliationSerializer

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        account = self.request.query_params.get("treasury_account")
        if account:
            qs = qs.filter(treasury_account_id=account)
        year = self.request.query_params.get("year")
        if year:
            qs = qs.filter(year=year)
        month = self.request.query_params.get("month")
        if month:
            qs = qs.filter(month=month)
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        try:
            account = TreasuryAccount.objects.get(pk=request.data.get("treasury_account"), company=company)
        except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الفرع: مطابقة بنك فرع آخر مرفوضة لمستخدم محدود بفرع ولو
        # أرسل رقم حسابها.
        assert_treasury_in_branch(account, branch_from_request(request))
        try:
            recon = create_reconciliation(
                company=company,
                treasury_account=account,
                year=int(request.data.get("year") or 0),
                month=int(request.data.get("month") or 0),
                statement_balance=request.data.get("statement_balance"),
                opening_statement_balance=request.data.get("opening_statement_balance"),
                created_by=request.user,
            )
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BankReconciliationSerializer(recon).data, status=status.HTTP_201_CREATED)

    @_service_error
    def partial_update(self, request, *args, **kwargs):
        """تعديل رصيد كشف البنك — مسودة فقط."""
        recon = self.get_object()
        if recon.status != BankReconciliation.Status.DRAFT:
            return Response(
                {"detail": "المطابقة مكتملة ومقفلة — أعد فتحها أولًا للتعديل."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        balance = request.data.get("statement_balance")
        opening = request.data.get("opening_statement_balance")
        if balance is None and opening is None:
            return Response(
                {"detail": "أدخل رصيد كشف البنك أو رصيد بداية الفترة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        updated = []
        try:
            if balance is not None:
                recon.statement_balance = Decimal(str(balance))
                updated.append("statement_balance")
            if opening is not None:
                # رصيد بداية الفترة المعتمد: يُدخَل صراحةً لشهر بلا مطابقة
                # سابقة مكتملة، فيصير مرجع الاستمرارية بدل رفض الإكمال.
                recon.opening_statement_balance = None if str(opening).strip() == "" else Decimal(str(opening))
                updated.append("opening_statement_balance")
            recon.full_clean(exclude=["treasury_account", "company"])
            recon.save(update_fields=updated)
        except (DjangoValidationError, ValueError, InvalidOperation) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BankReconciliationSerializer(recon).data)

    @_service_error
    def destroy(self, request, *args, **kwargs):
        recon = self.get_object()
        if recon.status != BankReconciliation.Status.DRAFT:
            return Response(
                {"detail": "لا يمكن حذف مطابقة مكتملة — أعد فتحها أولًا."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @_service_error
    @action(detail=True, methods=["post"], url_path="statement-lines")
    def add_statement_line(self, request, pk=None):
        recon = self.get_object()
        line = add_statement_line(
            recon=recon,
            line_date=request.data.get("line_date"),
            description=request.data.get("description") or "",
            amount=request.data.get("amount"),
            user=request.user,
            reference=request.data.get("reference") or "",
        )
        return Response(StatementLineSerializer(line).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["delete"], url_path=r"statement-lines/(?P<line_id>[^/.]+)")
    def delete_statement_line(self, request, pk=None, line_id=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=line_id)
        except (StatementLine.DoesNotExist, ValueError):
            return Response({"detail": "بند الكشف غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        delete_statement_line(recon=recon, line=line)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @_service_error
    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            entry = JournalEntry.objects.get(pk=request.data.get("journal_entry"))
        except (JournalEntry.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "القيد الدفتري غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        line = match_statement_line(recon=recon, line=line, journal_entry=entry, user=request.user)
        return Response(StatementLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="create-entry")
    def create_entry(self, request, pk=None):
        """إنشاء قيد من بند الكشف (رسوم/فوائد بنكية) ومطابقته فورًا."""
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.models import ChartOfAccount

        try:
            account = ChartOfAccount.objects.get(pk=request.data.get("counterpart_account"), company=recon.company)
        except (ChartOfAccount.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "الحساب المقابل غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        create_entry_from_statement_line(
            recon=recon,
            line=line,
            counterpart_account=account,
            user=request.user,
            description=request.data.get("description") or "",
            exchange_rate=request.data.get("exchange_rate"),
        )
        line.refresh_from_db()
        return Response(StatementLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def unmatch(self, request, pk=None):
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        line = unmatch_statement_line(recon=recon, line=line)
        return Response(StatementLineSerializer(line).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        recon = self.get_object()
        # نص "false"/"0" كان يُقرأ True بـ bool()؛ التحليل نفس أعلام بقية النظام.
        recon = complete_reconciliation(
            recon,
            user=request.user,
            confirm_gap=str(request.data.get("confirm_gap", "")).strip().lower() in _TRUE_FLAGS,
        )
        summary = compute_summary(recon)
        return Response(
            {
                "detail": "اكتملت المطابقة بفرق صفر.",
                "reconciliation": BankReconciliationSerializer(recon).data,
                "summary": _summary_for_api(summary),
            }
        )

    @_service_error
    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        recon = self.get_object()
        recon = reopen_reconciliation(recon, user=request.user)
        return Response(
            {
                "detail": "أُعيد فتح المطابقة.",
                "reconciliation": BankReconciliationSerializer(recon).data,
            }
        )

    # -- استيراد CSV + اقتراحات مطابقة -----------------------------------
    def _import_params(self, request, recon):
        """CSV من ملف مرفوع أو csv_text، والتعيين inline أو mapping_id محفوظ."""
        upload = request.FILES.get("file") if hasattr(request, "FILES") else None
        if upload is not None:
            csv_text = upload.read()
        else:
            csv_text = request.data.get("csv_text") or request.data.get("csv") or ""
        mapping = request.data.get("mapping")
        if isinstance(mapping, str):
            import json

            try:
                mapping = json.loads(mapping)
            except ValueError:
                mapping = None
        params = {
            "mapping": mapping or {},
            "delimiter": request.data.get("delimiter") or ",",
            "date_format": request.data.get("date_format") or "",
            "has_header": str(request.data.get("has_header", True)).lower() not in ("false", "0", "no"),
            "debit_is_negative": str(request.data.get("debit_is_negative", True)).lower() not in ("false", "0", "no"),
        }
        mapping_id = request.data.get("mapping_id")
        if mapping_id:
            saved = StatementImportMapping.objects.filter(pk=mapping_id, company=recon.company).first()
            if saved is None:
                raise DRFValidationError("تعيين الأعمدة المحفوظ غير موجود.")
            params = {
                "mapping": saved.mapping,
                "delimiter": saved.delimiter,
                "date_format": saved.date_format,
                "has_header": saved.has_header,
                "debit_is_negative": saved.debit_is_negative,
            }
        return csv_text, params

    @_service_error
    @action(detail=True, methods=["post"], url_path="import-preview")
    def import_preview(self, request, pk=None):
        """معاينة استيراد CSV — بلا أي حفظ."""
        recon = self.get_object()
        csv_text, params = self._import_params(request, recon)
        return Response(preview_statement_import(recon, csv_text, **params))

    @_service_error
    @action(detail=True, methods=["post"], url_path="import-csv")
    def import_csv(self, request, pk=None):
        """استيراد CSV فعلي (بنود كشف فقط، بلا قيود)."""
        recon = self.get_object()
        csv_text, params = self._import_params(request, recon)
        skip = str(request.data.get("skip_duplicates", True)).lower() not in ("false", "0", "no")
        result = import_statement_csv(recon, csv_text, skip_duplicates=skip, user=request.user, **params)
        return Response(result, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["get"], url_path="match-proposals")
    def proposals(self, request, pk=None):
        recon = self.get_object()
        return Response(match_proposals(recon, window_days=request.query_params.get("window_days") or 10))

    @_service_error
    @action(detail=True, methods=["post"], url_path="confirm-match")
    def confirm_match(self, request, pk=None):
        """تأكيد توزيعات مطابقة بند كشف على قيد/عدة قيود دفترية."""
        recon = self.get_object()
        try:
            line = StatementLine.objects.get(pk=request.data.get("statement_line"))
        except (StatementLine.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "بند الكشف غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        allocations = request.data.get("allocations")
        if not allocations and request.data.get("journal_entry"):
            allocations = [{"journal_entry": request.data.get("journal_entry"), "amount": request.data.get("amount")}]
        created = confirm_match_allocations(recon=recon, line=line, allocations=allocations, user=request.user)
        return Response(
            {
                "allocations": StatementMatchAllocationSerializer(created, many=True).data,
                "summary": _summary_for_api(compute_summary(recon)),
            },
            status=status.HTTP_201_CREATED,
        )

    @_service_error
    @action(detail=False, methods=["get", "post"], url_path="import-mappings")
    def import_mappings(self, request):
        if request.method == "POST":
            from permissions.services import user_has_permission

            if not user_has_permission(request.user, self.get_company(), "reconciliation", "edit"):
                return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
            return self._create_import_mapping(request)
        company = self.get_company()
        # تعيين الأعمدة المحفوظ يخصّ حساب بنك محدّد: قائمته ومطابقته
        # داخل فرع الحساب.
        qs = self.apply_branch_filter(StatementImportMapping.objects.filter(company=company))
        account = request.query_params.get("treasury_account")
        if account:
            qs = qs.filter(treasury_account_id=account)
        return Response(StatementImportMappingSerializer(qs, many=True).data)

    def _create_import_mapping(self, request):
        company = self.get_company()
        account = None
        if request.data.get("treasury_account"):
            account = TreasuryAccount.objects.filter(pk=request.data.get("treasury_account"), company=company).first()
            if account is None:
                return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
            assert_treasury_in_branch(account, branch_from_request(request))
        serializer = StatementImportMappingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(company=company, treasury_account=account, created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
