"""واجهات التقارير التجارية (قراءة فقط)."""

import datetime

from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api_guards import assert_company_activity, assert_screen_module_active
from core.permissions import company_from_request, report_branch_from_request

# ملاحظة: ModulePermission كلاس افتراضي في REST_FRAMEWORK — يكفي تعريف
# permission_map على كل View لفرض (الموديول:الإجراء).

from retail.models import Product
from warehouses.models import Warehouse

from . import services
from .exporting import export_response, requested_format
from core.clock import today as clock_today


def _get_company(request):
    """شركة التقرير محصورة بشركة المستخدم — ?company= لغير المشرف
    العام لا يفتح شركة أخرى (403)، والمشرف العام وحده يختار أي شركة."""
    raw = request.query_params.get("company")
    if raw:
        try:
            company_id = int(raw)
        except (TypeError, ValueError):
            return None, Response({"detail": "الشركة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        if not request.user.is_superuser and company_id != request.user.company_id:
            return None, Response(
                {"detail": "ليس لديك صلاحية عرض بيانات شركة أخرى."},
                status=status.HTTP_403_FORBIDDEN,
            )
    company = company_from_request(request)
    if company is None:
        if raw:
            return None, Response({"detail": "الشركة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        return None, Response({"detail": "حدد الشركة (company)."}, status=status.HTTP_400_BAD_REQUEST)
    return company, None


def _parse_date(value, default):
    if not value:
        return default
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


class _ReportView(APIView):
    permission_map = {"get": ("reports", "view")}
    # شاشة تقرير تخص نشاطًا (طبي/مقاولات/تجارة): الوصول مرفوض إن لم يكن
    # النشاط مفعّلًا للشركة — التصفية في القوائم وحدها ليست حماية.
    required_activity = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        company = company_from_request(request)
        assert_company_activity(company, getattr(self, "required_activity", None))
        # شاشة تقرير لموديولها: تعطيل الموديول يرفض تقريره (403) لا يعرضه
        # بالبيانات. الموديول من نشاط الشاشة أو من بند قائمتها — تعريف واحد.
        assert_screen_module_active(
            company,
            request.path,
            module_code=getattr(self, "required_activity", None),
        )

    def _respond(self, request, key, payload):
        """التقرير كما تعرضه الشاشة، أو ملف تصديره إن طُلب ?export=xlsx|csv.

        التصدير يُبنى من نفس النتيجة المعروضة — بعد نفس الفلاتر ونفس
        نطاق الفرع ونفس الصلاحية — فلا يخرج رقم في الملف ليس في الشاشة،
        ولا يقرأ مستخدم محدود بفرع بيانات فرع آخر من مسار التصدير.
        """
        exported = export_response(request, payload, key, branch=self._branch(request))
        return exported if exported is not None else Response(payload)

    def _branch(self, request):
        """نطاق فرع التقرير — الاختيار الصريح (X-Branch أو ?branch=)،
        وإلا فرع المستخدم: مستخدم محدود بفرع يرى فرعه وحده، وكل
        الفروع لمدير الشركة/حامل branch:all فقط (وحده يقرأ القيود
        بلا فرع أيضًا). فمجموع تقرير فرع قد لا يطابق تقرير الشركة —
        متوقع ومقبول، وليس عيبًا."""
        return report_branch_from_request(request)

    def _period(self, request):
        date_from = _parse_date(
            request.query_params.get("date_from"),
            clock_today().replace(day=1),
        )
        date_to = _parse_date(request.query_params.get("date_to"), clock_today())
        if date_from is None or date_to is None:
            return (
                None,
                None,
                Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST),
            )
        if date_from > date_to:
            # فترة معكوسة: أيامها سالبة فتُحسب نسب وأرقام بلا معنى (٣١ ديسمبر
            # ← ١ يناير = ‎−٣٦٣‎ يومًا). الرفض صريح بدل رقم صامت خاطئ.
            return (
                None,
                None,
                Response(
                    {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                    status=status.HTTP_400_BAD_REQUEST,
                ),
            )
        return date_from, date_to, None

    def _compare_mode(self, request):
        """وضع المقارنة: `compare=previous` = الفترة السابقة مباشرة.

        ولا يُجمع مع `compare_year`: طلبان متضادان في نفس الاستدعاء
        يُرفضان صراحةً بدل أن يفوز أحدهما صامتًا على الآخر.
        """
        raw = (request.query_params.get("compare") or "").strip()
        if not raw:
            return None, None
        if raw != "previous":
            return None, Response(
                {"detail": "قيمة compare غير مدعومة — المدعوم: previous (الفترة السابقة)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (request.query_params.get("compare_year") or "").strip():
            return None, Response(
                {"detail": "اختر مقارنة واحدة: compare=previous أو compare_year، لا الاثنين."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return "previous", None

    def _compare_year(self, request):
        """سنة المقارنة الاختيارية (compare_year) — عدد صحيح 1900..2100."""
        raw = request.query_params.get("compare_year")
        if not raw:
            return None, None
        try:
            year = int(raw)
        except (TypeError, ValueError):
            return None, Response(
                {"detail": "compare_year يجب أن تكون سنة (مثال: 2025)."}, status=status.HTTP_400_BAD_REQUEST
            )
        if year < 1900 or year > 2100:
            return None, Response(
                {"detail": "compare_year يجب أن تكون بين 1900 و 2100."}, status=status.HTTP_400_BAD_REQUEST
            )
        return year, None


class _FinancialStatementView(_ReportView):
    """قائمة مالية: أرقام الشركة كاملة — صلاحية مستقلة عن «عرض التقارير».

    `reports:view` تعني «يفتح التقارير»، ولا تعني «يقرأ الميزانية وقائمة
    الدخل». الميزانية العمومية وقائمة الدخل وحقوق الملكية والتدفقات
    النقدية وميزان المراجعة المقارن تُقرأ بـ`reports:view_financials`،
    وهي لا تأتي مع حزمة العرض العامة (دور «مشاهدة فقط» لا يملكها).
    """

    permission_map = {"get": ("reports", "view_financials")}


class SubcontractorPayablesView(_ReportView):
    """التزامات مقاولي الباطن (2000 + المحجوز 2300) — قراءة فقط."""

    required_activity = "contracting"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        payload = services.subcontractor_payables_report(company, branch=self._branch(request))
        return Response(payload)


class SubcontractorStatementView(_ReportView):
    """كشف حساب مقاول باطن — حركة ذمّته ومطابقة رصيد 2000.

    GET ?company=&subcontractor=<id>&contract=<id>&date_from=&date_to=
    بلا date_from = كل حركات المقاول (نفس قاعدة كشف حساب الشريك)."""

    required_activity = "contracting"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_subcontractor = (request.query_params.get("subcontractor") or "").strip()
        if not raw_subcontractor:
            return Response({"detail": "حدد مقاول الباطن (subcontractor)."}, status=status.HTTP_400_BAD_REQUEST)
        from contracting.models import Subcontractor, SubcontractorContract

        subcontractor = Subcontractor.objects.filter(company=company, pk=raw_subcontractor).first()
        if subcontractor is None:
            return Response({"detail": "مقاول الباطن غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        contract = None
        raw_contract = (request.query_params.get("contract") or "").strip()
        if raw_contract:
            contract = SubcontractorContract.objects.filter(
                company=company, pk=raw_contract, subcontractor=subcontractor
            ).first()
            if contract is None:
                return Response({"detail": "العقد غير موجود لهذا المقاول."}, status=status.HTTP_404_NOT_FOUND)
        raw_from = (request.query_params.get("date_from") or "").strip()
        raw_to = (request.query_params.get("date_to") or "").strip()
        date_to = _parse_date(raw_to, clock_today())
        date_from = _parse_date(raw_from, None) if raw_from else None
        if date_to is None or (raw_from and date_from is None):
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        # بلا تاريخ بداية: من أول حركة — الكشف لا يفتح فاضيًا لمقاول حركاته أقدم.
        if date_from is None:
            date_from = datetime.date(1900, 1, 1)
        if date_from > date_to:
            return Response(
                {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        payload = services.subcontractor_statement(
            company, subcontractor, date_from, date_to, branch=self._branch(request), contract=contract
        )
        return self._respond(request, "subcontractor-statement", payload)


class ServiceContractProfitabilityView(_ReportView):
    """ربحية العقد الخدمي — إيراد مفوتر ناقص الخامات وعمالة الفنيين."""

    required_activity = "services"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        contract = None
        raw_contract = (request.query_params.get("contract") or "").strip()
        if raw_contract:
            from services.models import ServiceContract

            contract = ServiceContract.objects.filter(company=company, pk=raw_contract).first()
            if contract is None:
                return Response({"detail": "العقد غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        payload = services.service_contract_profitability(
            company, date_from, date_to, branch=self._branch(request), contract=contract
        )
        return self._respond(request, "service-contract-profitability", payload)


class OwnerProfitabilityView(_ReportView):
    """ربحية صاحب العربية — الإيراد وربح الشركة وصافي التسوية لكل صاحب."""

    required_activity = "logistics"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        # owner: صاحب عربية واحد — كان الفلتر مطلوبًا بعد ما اتشال جدول
        # الأرصدة من تقارير النقل (٢٧/١٢)، فبقيت دي الشاشة الوحيدة للأرباح.
        owner = request.query_params.get("owner")
        try:
            owner_id = int(owner) if owner not in (None, "") else None
        except (TypeError, ValueError):
            return Response({"detail": "owner يجب أن يكون رقمًا."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.owner_profitability_report(
            company,
            date_from,
            date_to,
            branch=self._branch(request),
            owner=owner_id,
        )
        return self._respond(request, "owner-profitability", payload)


class FxReclassReviewView(_ReportView):
    """قيود إعادة تصنيف فروق العملة القديمة بلا رابط مستند — قراءة فقط."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.fx_reclass_review(company, date_from, date_to, branch=self._branch(request))
        return Response(payload)


class StockLedgerView(_ReportView):
    """دفتر حركة المخزون: كل حركة برصيدها بعدها، مطابقة الطبقات، وتقييم NRV."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        product = None
        product_id = (request.query_params.get("product") or "").strip()
        if product_id:
            product = Product.objects.filter(company=company, pk=product_id).first()
            if product is None:
                return Response({"detail": "الصنف غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        warehouse = None
        warehouse_id = (request.query_params.get("warehouse") or "").strip()
        if warehouse_id:
            # المخزن يُقرأ داخل شركة التقرير: مخزن شركة أخرى كان يرد
            # 200 بدفتر فارغ، فيُستدل بوجود المخزن من فرق الرد عن 404.
            warehouse = Warehouse.objects.filter(company=company, pk=warehouse_id).first()
            if warehouse is None:
                return Response({"detail": "المخزن غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        # التصدير يحتاج كل السطور؛ الشاشة تحتاج صفحة واحدة.
        exporting = (request.query_params.get("export") or "").strip().lower() in {"xlsx", "csv"}
        payload = services.stock_ledger(
            company,
            date_from=date_from,
            date_to=date_to,
            product=product,
            warehouse=warehouse,
            branch=self._branch(request),
            page=request.query_params.get("page") or 1,
            page_size=None
            if exporting
            else (request.query_params.get("page_size") or services.DEFAULT_LEDGER_PAGE_SIZE),
        )
        return self._respond(request, "stock-ledger", payload)


class IncomeStatementView(_FinancialStatementView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        compare_year, err = self._compare_year(request)
        if err:
            return err
        compare, err = self._compare_mode(request)
        if err:
            return err
        if compare_year is not None or compare == "previous":
            payload = services.income_statement_comparison(
                company, date_from, date_to, compare_year, branch=self._branch(request), compare=compare
            )
        else:
            payload = services.income_statement(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "income-statement", payload)


class BalanceSheetView(_FinancialStatementView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        compare_year, err = self._compare_year(request)
        if err:
            return err
        compare, err = self._compare_mode(request)
        if err:
            return err
        if compare_year is not None or compare == "previous":
            payload = services.balance_sheet_comparison(
                company, as_of, compare_year, branch=self._branch(request), compare=compare
            )
        else:
            payload = services.balance_sheet(company, as_of, branch=self._branch(request))
        return self._respond(request, "balance-sheet", payload)


class EquityStatementView(_FinancialStatementView):
    """قائمة التغيرات في حقوق الملكية — مكوّناتها وحركات الفترة."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.equity_statement(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "equity-statement", payload)


class TrialBalanceComparisonView(_FinancialStatementView):
    """ميزان المراجعة مع سنة المقارنة — بدون compare_year يرجع الميزان العادي."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from = _parse_date(request.query_params.get("date_from"), None)
        date_to = _parse_date(request.query_params.get("date_to"), clock_today())
        if date_from is None and request.query_params.get("date_from"):
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        if date_to is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        if date_from is not None and date_from > date_to:
            return Response(
                {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        compare_year, err = self._compare_year(request)
        if err:
            return err
        # بلا compare_year تحدد الخدمة السنة المالية السابقة نفسها؛ سنة
        # التقويم السابقة (date_to.year - 1) كانت تعطي مدى مقلوبًا لسنة ١/٧.
        compare, err = self._compare_mode(request)
        if err:
            return err
        payload = services.trial_balance_comparison(
            company, date_from, date_to, compare_year, branch=self._branch(request), compare=compare
        )
        return self._respond(request, "trial-balance", payload)


class CashFlowView(_FinancialStatementView):
    """قائمة التدفقات النقدية (الطريقة المباشرة) — مع سنة المقارنة اختياريًا."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        compare_year, err = self._compare_year(request)
        if err:
            return err
        compare, err = self._compare_mode(request)
        if err:
            return err
        if compare_year is not None or compare == "previous":
            payload = services.cash_flow_comparison(
                company, date_from, date_to, compare_year, branch=self._branch(request), compare=compare
            )
        else:
            payload = services.cash_flow(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "cash-flow", payload)


class CashFlowIndirectView(_FinancialStatementView):
    """قائمة التدفقات النقدية بالطريقة غير المباشرة — ومطابقتها مع المباشرة."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.cash_flow_indirect(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "cash-flow-indirect", payload)


class RatiosView(_ReportView):
    """النسب المالية — الحالية + سنة المقارنة (افتراضيًا السنة السابقة)."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        compare_year, err = self._compare_year(request)
        if err:
            return err
        # بلا compare_year تحدد الخدمة السنة المالية السابقة نفسها.
        payload = services.financial_ratios(company, date_from, date_to, compare_year, branch=self._branch(request))
        return self._respond(request, "ratios", payload)


class ArAgingView(_ReportView):
    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.ar_aging(company, as_of, branch=self._branch(request))
        return self._respond(request, "ar-aging", payload)


class UnifiedAgingView(_ReportView):
    """أعمار موحدة — العملاء والموردون بسطر تسوية 1100/2000.

    كل جانب يعرض شرائحه وصافيه كما في تقريره المستقل، ثم سطر «غير
    مُوزَّع» يربط الدفتري الفرعي برصيد الحساب الرقابي في الدفتر، فمجموع
    الجانب = رصيد الحساب بالقرش. الفرق يُعرض ولا يُسوّى (قرار معتمد).
    """

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        # include_zero: كان فلترًا في شاشة أعمار الذمم الدائنة قبل دمجها هنا
        # (٢٧/١٢) — يُمرَّر لجانب الموردين حتى لا تضيع القدرة على إظهار
        # الموردين ذوي الرصيد الصفري.
        include_zero = str(request.query_params.get("include_zero", "")).lower() in (
            "1",
            "true",
            "yes",
        )
        payload = services.unified_aging(
            company,
            as_of,
            branch=self._branch(request),
            include_zero=include_zero,
        )
        return self._respond(request, "unified-aging", payload)


class CustodyPettyCashAgingView(_ReportView):
    """أعمار العهد والنثريات — 1160/1020 بسطر تسوية لكل حساب.

    العهدة تُعمر من تاريخ صرفها، ورصيد الصندوق من تاريخ آخر تمويل أو
    إعادة تعبئة. الفرق بين الدفتري الفرعي والحساب الرقابي يُعرض ولا
    يُسوّى (نفس قرار الأعمار الموحدة).
    """

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.custody_petty_cash_aging(company, as_of, branch=self._branch(request))
        return self._respond(request, "custody-petty-cash-aging", payload)


class ActivityProfitabilityView(_ReportView):
    """ربحية النشاط الموحدة — إيراد وتكلفة مباشرة لكل نشاط + غير مُوزَّع."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.activity_profitability(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "activity-profitability", payload)


class AsOfSnapshotView(_ReportView):
    """لقطة بتاريخ معيّن: ميزانية + ميزان + أعمار + مخزون + نقدية."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.as_of_snapshot(company, as_of, branch=self._branch(request))
        return self._respond(request, "as-of-snapshot", payload)


class PeriodDepreciationView(_ReportView):
    """إهلاك الفترة ومطابقة 1400/1410 مع سجل الأصول — قراءة فقط."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.period_depreciation(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "period-depreciation", payload)


class MedicalReceivablesAgingView(_ReportView):
    """أعمار ذمم المرضى وشركات التأمين — مكمّل لأعمار ذمم العملاء."""

    required_activity = "medical"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.medical_receivables_aging(company, as_of, branch=self._branch(request))
        return self._respond(request, "medical-receivables-aging", payload)


class ControlAccountGapsView(_ReportView):
    """أرصدة رقابية بلا تفصيل — رصيد الدفتر مقابل الدفتر الفرعي (MED-M5ب)."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.control_account_gaps(company, as_of, branch=self._branch(request))
        return self._respond(request, "control-account-gaps", payload)


class ApAgingView(_ReportView):
    """أعمار الذمم الدائنة — مرآة أعمار الذمم المدينة لجانب الموردين."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        as_of = _parse_date(request.query_params.get("as_of"), clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        # include_zero فلتر على الخادم: الصفوف الصفرية تُبنى هنا لا في المتصفح.
        include_zero = str(request.query_params.get("include_zero", "")).lower() in ("1", "true", "yes")
        payload = services.ap_aging(company, as_of, branch=self._branch(request), include_zero=include_zero)
        return self._respond(request, "ap-aging", payload)


class SalesByProductView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.sales_by_product(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "sales-by-product", payload)


class SalesAnalysisView(_ReportView):
    """تحليل المبيعات: شاشة واحدة تجمّع بالعميل أو المنتج أو الاثنين."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        group_by = (request.query_params.get("group_by") or "customer").strip().lower()
        if group_by not in ("customer", "product", "both"):
            return Response(
                {"detail": "group_by يقبل customer أو product أو both."}, status=status.HTTP_400_BAD_REQUEST
            )
        customer = request.query_params.get("customer") or None
        product = request.query_params.get("product") or None
        try:
            customer_id = int(customer) if customer else None
            product_id = int(product) if product else None
        except ValueError:
            return Response({"detail": "customer/product معرّف رقمي."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.sales_analysis(
            company,
            date_from,
            date_to,
            group_by=group_by,
            branch=self._branch(request),
            customer=customer_id,
            product=product_id,
        )
        return self._respond(request, "sales-analysis", payload)


class SalesByCustomerView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.sales_by_customer(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "sales-by-customer", payload)


class SalesByInvoiceView(_ReportView):
    """ربحية كل فاتورة بيع مرحّلة (صافي قبل الضريبة − تكلفة بنودها)."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        # التكلفة والهامش خلف retail:view_cost: بلا الصلاحية يعمل التقرير
        # بالإيراد وحده، ولا يُصفَّر رقم التكلفة (الصفر يعني «بلا تكلفة»).
        from permissions.services import user_has_permission_in_request

        with_cost = user_has_permission_in_request(request, company, "retail", "view_cost")
        payload = services.sales_by_invoice(
            company, date_from, date_to, branch=self._branch(request), with_cost=with_cost
        )
        return self._respond(request, "sales-by-invoice", payload)


class SalesByPeriodView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        group = request.query_params.get("group", "month")
        if group not in ("day", "month"):
            return Response({"detail": "group يجب أن تكون day أو month."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.sales_by_period(company, date_from, date_to, group=group, branch=self._branch(request))
        return self._respond(request, "sales-by-period", payload)


class StockReportView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch = self._branch(request)
        # قيمة المخزون ومتوسط التكلفة خلف صلاحية retail:view_cost —
        # الكميات تبقى ظاهرة، والأرقام ترجع None لغير المصرح لا صفرًا.
        from permissions.services import user_has_permission_in_request

        with_cost = user_has_permission_in_request(request, company, "retail", "view_cost")
        # تاريخ التقرير: بدونه رصيد اليوم؛ وبتاريخ ماضٍ رصيد ذلك التاريخ من
        # دفتر الحركة. تاريخ بصيغة خاطئة يرد 400 لا يُتجاهل ويُقرأ اليوم.
        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = _parse_date(raw_as_of, None)
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.stock_report(
            company, branch_id=branch.pk if branch else None, with_cost=with_cost, as_of=as_of
        )
        return self._respond(request, "stock", payload)


class ReorderSuggestionsView(_ReportView):
    """كمية الطلب المقترحة — صف واحد لكل (صنف، فرع) تحت حد الطلب."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch = self._branch(request)
        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = _parse_date(raw_as_of, None)
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        from permissions.services import user_has_permission_in_request

        with_cost = user_has_permission_in_request(request, company, "retail", "view_cost")
        payload = services.reorder_suggestions_report(
            company,
            branch_id=branch.pk if branch else None,
            with_cost=with_cost,
            as_of=as_of,
        )
        return self._respond(request, "reorder-suggestions", payload)


class DeadStockView(_ReportView):
    """المخزون الراكد — أصناف لم تتحرك منذ عدد أيام يختاره المستخدم."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch = self._branch(request)
        raw_days = (request.query_params.get("days") or "").strip()
        days = 90
        if raw_days:
            try:
                days = int(raw_days)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "عدد الأيام (days) يجب أن يكون رقمًا صحيحًا."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if days < 1 or days > services.DEAD_STOCK_MAX_DAYS:
                return Response(
                    {"detail": f"عدد الأيام يجب أن يكون بين 1 و{services.DEAD_STOCK_MAX_DAYS}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = _parse_date(raw_as_of, None)
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        from permissions.services import user_has_permission_in_request

        with_cost = user_has_permission_in_request(request, company, "retail", "view_cost")
        payload = services.dead_stock_report(
            company,
            days=days,
            as_of=as_of,
            branch_id=branch.pk if branch else None,
            with_cost=with_cost,
        )
        return self._respond(request, "dead-stock", payload)


class InventoryTurnoverView(_ReportView):
    """دوران المخزون لكل صنف — تكلفة المبيعات ÷ متوسط قيمة المخزون."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.inventory_turnover_report(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "inventory-turnover", payload)


class WorkingCapitalView(_ReportView):
    """رأس المال العامل كقائمة بنود — مع تاريخ مقارنة اختياري."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = _parse_date(raw_as_of, clock_today())
        if as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        raw_compare = (request.query_params.get("compare_as_of") or "").strip()
        compare_as_of = _parse_date(raw_compare, None)
        if raw_compare and compare_as_of is None:
            return Response(
                {"detail": "صيغة تاريخ المقارنة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST
            )
        payload = services.working_capital_report(
            company, as_of, branch=self._branch(request), compare_as_of=compare_as_of
        )
        return self._respond(request, "working-capital", payload)


class PeriodComparisonView(_ReportView):
    """مقارنة فترة بفترة — بلا تواريخ مقارنة تُقارن بالفترة السابقة بنفس الطول."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        raw_from = (request.query_params.get("compare_from") or "").strip()
        raw_to = (request.query_params.get("compare_to") or "").strip()
        compare_from = _parse_date(raw_from, None)
        compare_to = _parse_date(raw_to, None)
        if (raw_from and compare_from is None) or (raw_to and compare_to is None):
            return Response(
                {"detail": "صيغة تواريخ المقارنة غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST
            )
        if compare_from is None or compare_to is None:
            # الفترة السابقة مباشرة بنفس عدد الأيام — الأساس المعتاد للمقارنة.
            length = (date_to - date_from).days + 1
            compare_to = date_from - datetime.timedelta(days=1)
            compare_from = compare_to - datetime.timedelta(days=length - 1)
        if compare_from > compare_to:
            return Response(
                {"detail": f"فترة المقارنة معكوسة: البداية {compare_from} بعد النهاية {compare_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        payload = services.period_comparison(
            company,
            date_from,
            date_to,
            compare_from,
            compare_to,
            branch=self._branch(request),
        )
        return self._respond(request, "period-comparison", payload)


class PatientStatementView(_ReportView):
    """كشف حساب مريض — زيارات وفواتير وتحصيلات ورصيد جاري."""

    required_activity = "medical"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_patient = (request.query_params.get("patient") or "").strip()
        if not raw_patient:
            return Response({"detail": "حدد المريض (patient)."}, status=status.HTTP_400_BAD_REQUEST)
        from medical.models import Patient

        patient = Patient.objects.filter(company=company, pk=raw_patient).first()
        if patient is None:
            return Response({"detail": "المريض غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.patient_statement(company, patient, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "patient-statement", payload)


class ProjectProfitabilityView(_ReportView):
    """ربحية كل المشاريع في تقرير واحد — من تقرير تكلفة المشروع نفسه."""

    required_activity = "contracting"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_date_to = (request.query_params.get("date_to") or "").strip()
        date_to = _parse_date(raw_date_to, None)
        if raw_date_to and date_to is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        raw_project = (request.query_params.get("project") or "").strip()
        try:
            project_id = int(raw_project) if raw_project else None
        except (TypeError, ValueError):
            return Response({"detail": "project يجب أن يكون رقمًا."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.project_profitability_report(
            company,
            date_to=date_to,
            branch=self._branch(request),
            project=project_id,
        )
        return self._respond(request, "project-profitability", payload)


class BatchReconciliationView(_ReportView):
    """مطابقة رصيد المخزون مع مجموع أرصدة التشغيلات (أصناف متتبعة بالتشغيلة)."""

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch = self._branch(request)
        payload = services.batch_reconciliation(company, branch_id=branch.pk if branch else None)
        return self._respond(request, "batch-reconciliation", payload)


class InventoryBookValueReconciliationView(_ReportView):
    """مطابقة قيمة المخزون الدفترية مع رصيد 1200 لكل فرع.

    `inventory_book_value_reconciliation` كانت معرَّفة ومختبَرة بلا أي
    مستدعٍ: لا مسار API ولا شاشة، فالفرق بين قيمة صفوف المخزون ورصيد
    حساب المخزون (حركة رُحّلت على 1200 بلا تحديث قيمة الصف أو العكس)
    لا يراه أحد. هنا يُعرض الفرق لكل فرع مع عدد الفروع التي تحتاج مراجعة.
    """

    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        branch = self._branch(request)
        payload = services.inventory_book_value_reconciliation(company, branch_id=branch.pk if branch else None)
        return self._respond(request, "inventory-book-value", payload)


class DashboardSummaryView(_ReportView):
    """ملخص لوحة التحكم — أعداد وإجماليات فقط من الخادم، بلا تحميل
    قوائم كاملة في المتصفح. الفرع من الترويسة/?branch= كغيره.

    صلاحية منفصلة `reports:view_financials` (بند ١٦): اللوحة أرقام مالية
    صريحة (الخزينة، الإيراد، المصروف، صافي الشهر، أعمار العملاء). كانت
    تعمل بـ`reports:view` العام، فيقرأها «مشاهدة فقط» كاملة — و«مجمّعة»
    ليست إخفاءً. من لا يملك الأرقام المالية لا يراها، ومن يملكها (المدير
    المالي/المحاسب/المدير) يراها كما كانت.
    """

    permission_map = {"get": ("reports", "view_financials")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_as_of = (request.query_params.get("as_of") or "").strip()
        as_of = _parse_date(raw_as_of, None)
        if raw_as_of and as_of is None:
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        payload = services.dashboard_summary(company, branch=self._branch(request), as_of=as_of)
        return self._respond(request, "dashboard-summary", payload)


class PayrollTaxView(_ReportView):
    """تقرير ضريبة كسب العمل حسب البلد — من دورات معتمدة فقط.

    صلاحية منفصلة `reports:view_payroll`: بيانات مرتبات أفراد، فلا
    يكفي `reports:view` العام (محاسب/مشاهد/مبيعات).
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.payroll_tax(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "payroll-tax", payload)


class EmployeeEarningsView(_ReportView):
    """بيان استحقاقات الموظفين — صف لكل موظف لفترة حرة.

    نفس صلاحية الرواتب ``reports:view_payroll``: بيانات أفراد لا يكفيها
    ``reports:view`` العام.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        employee = request.query_params.get("employee") or None
        payload = services.employee_earnings(
            company,
            date_from,
            date_to,
            branch=self._branch(request),
            employee=employee,
        )
        return self._respond(request, "employee-earnings", payload)


class DoctorRevenueView(_ReportView):
    """تقرير إيراد الأطباء — عدد الزيارات والكشف والإيراد وحصة كل طبيب.

    بيانات الموديول الطبي وحده: التقرير يخص نشاطًا، فتعطيل «طبي» يرفضه.
    """

    required_activity = "medical"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        raw_doctor = (request.query_params.get("doctor") or "").strip()
        doctor = None
        if raw_doctor:
            if not raw_doctor.isdigit():
                return Response({"detail": "الطبيب غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
            doctor = raw_doctor
        payload = services.doctor_revenue(company, date_from, date_to, branch=self._branch(request), doctor=doctor)
        return self._respond(request, "doctor-revenue", payload)


class SocialInsuranceView(_ReportView):
    """تقرير التأمينات الاجتماعية / GOSI حسب البلد — من دورات معتمدة فقط.

    نفس صلاحية الرواتب `reports:view_payroll` (أجور واشتراكات أفراد).
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.social_insurance(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "social-insurance", payload)


class SalesTaxView(_ReportView):
    """ملخص ضريبة المبيعات والمشتريات — من الفواتير المرحّلة فقط."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.sales_tax(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "sales-tax", payload)


class GeneralLedgerView(_ReportView):
    """دفتر الأستاذ العام لحساب واحد — GET ?company=&account=<code>&date_from=&date_to="""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        code = request.query_params.get("account")
        if not code:
            return Response({"detail": "حدد الحساب (account) بكوده."}, status=status.HTTP_400_BAD_REQUEST)
        from accounting.models import ChartOfAccount

        account = ChartOfAccount.objects.filter(company=company, code=code).first()
        if account is None:
            return Response({"detail": "الحساب غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        # التصدير ملف كامل: الترقيم عرض للشاشة فقط، فلا يُمرَّر مع التصدير
        # وإلا خرج الملف بصفحة واحدة بينما يطلب المستخدم التقرير كله.
        exporting = requested_format(request) is not None
        page = None if exporting else request.query_params.get("page")
        page_size = None if exporting else request.query_params.get("page_size")
        try:
            page = int(page) if page not in (None, "") else None
            page_size = int(page_size) if page_size not in (None, "") else None
        except (TypeError, ValueError):
            return Response(
                {"detail": "page و page_size لازم يكونوا أرقامًا صحيحة."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if page_size is not None and page_size < 1:
            # page_size=0 كان يُفهم كـ«بلا ترقيم» فيرجّع كل الحركات؛
            # صار خطأً صريحًا بدل تعطيل الترقيم بالخطأ.
            return Response(
                {"detail": "page_size لازم يكون 1 على الأقل."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        payload = services.general_ledger(
            company,
            account,
            date_from,
            date_to,
            branch=self._branch(request),
            page=page,
            page_size=page_size,
        )
        return self._respond(request, "general-ledger", payload)


class PartnerStatementView(_ReportView):
    """دفتر الأستاذ المساعد — كشف حساب عميل/مورد.
    GET ?company=&partner_type=customer|supplier&partner=<id>&date_from=&date_to="""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        # الفترة هنا ليست إلزامية: غياب date_from يعني «كل حركات الطرف» من
        # أول حركة، لا الشهر الحالي. الافتراضي القديم (أول الشهر) كان يجعل
        # الكشف يفتح فاضيًا لمن حركاته أقدم، فيظن أن الشاشة لا تعمل.
        raw_from = (request.query_params.get("date_from") or "").strip()
        raw_to = (request.query_params.get("date_to") or "").strip()
        date_to = _parse_date(raw_to, clock_today())
        date_from = _parse_date(raw_from, None) if raw_from else None
        if date_to is None or (raw_from and date_from is None):
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        if date_from is not None and date_from > date_to:
            return Response(
                {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        partner_type = request.query_params.get("partner_type")
        if partner_type not in ("customer", "supplier"):
            return Response(
                {"detail": "partner_type يجب أن تكون customer أو supplier."}, status=status.HTTP_400_BAD_REQUEST
            )
        partner_id = request.query_params.get("partner")
        if not partner_id:
            return Response({"detail": "حدد الشريك (partner)."}, status=status.HTTP_400_BAD_REQUEST)
        from partners.models import Customer, Supplier

        model = Customer if partner_type == "customer" else Supplier
        partner = model.objects.filter(company=company, pk=partner_id).first()
        if partner is None:
            return Response({"detail": "الشريك غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        payload = services.partner_statement(
            company, partner_type, partner, date_from, date_to, branch=self._branch(request)
        )
        return self._respond(request, "partner-statement", payload)


class PartnersMovementsView(_ReportView):
    """حركات كل العملاء والموردين في جدول واحد.
    GET ?company=&partner_type=customer|supplier|all&partner=<id>&date_from=&date_to=&doc_types=a,b
    بلا date_from = كل الحركات (نفس قاعدة كشف الحساب)."""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        raw_from = (request.query_params.get("date_from") or "").strip()
        raw_to = (request.query_params.get("date_to") or "").strip()
        date_to = _parse_date(raw_to, clock_today())
        date_from = _parse_date(raw_from, None) if raw_from else None
        if date_to is None or (raw_from and date_from is None):
            return Response({"detail": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        if date_from is not None and date_from > date_to:
            return Response(
                {"detail": f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        partner_type = (request.query_params.get("partner_type") or "all").strip()
        if partner_type not in ("customer", "supplier", "all"):
            return Response(
                {"detail": "partner_type يجب أن تكون customer أو supplier أو all."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        partner = None
        raw_partner = (request.query_params.get("partner") or "").strip()
        if raw_partner:
            from partners.models import Customer, Supplier

            try:
                partner_id = int(raw_partner)
            except (TypeError, ValueError):
                return Response({"detail": "معرّف الشريك يجب أن يكون رقمًا."}, status=status.HTTP_400_BAD_REQUEST)
            models = []
            if partner_type in ("customer", "all"):
                models.append(Customer)
            if partner_type in ("supplier", "all"):
                models.append(Supplier)
            for model in models:
                partner = model.objects.filter(company=company, pk=partner_id).first()
                if partner is not None:
                    break
            if partner is None:
                return Response({"detail": "الشريك غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        doc_types = [part.strip() for part in (request.query_params.get("doc_types") or "").split(",") if part.strip()]
        payload = services.partners_movements(
            company,
            date_from,
            date_to,
            partner_type=None if partner_type == "all" else partner_type,
            partner=partner,
            doc_types=doc_types or None,
            branch=self._branch(request),
        )
        return self._respond(request, "partners-movements", payload)


class AnalyticalExpensesView(_ReportView):
    """المصروفات التحليلية حسب مركز التكلفة — GET ?company=&date_from=&date_to=&cost_center=<id>"""

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        cost_center = None
        raw = request.query_params.get("cost_center")
        if raw:
            from cost_centers.models import CostCenter

            # معرّف مركز التكلفة رقمي دائمًا؛ قيمة غير رقمية كانت تُمرَّر
            # إلى filter(pk=...) فترفع ValueError وتُرجع 500 — تُرفض هنا
            # برسالة عربية واضحة قبل الاستعلام.
            try:
                cost_center_id = int(raw)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "مركز التكلفة يجب أن يُمرَّر كمعرّف رقمي."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            cost_center = CostCenter.objects.filter(company=company, pk=cost_center_id).first()
            if cost_center is None:
                return Response({"detail": "مركز التكلفة غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        payload = services.analytical_expenses(
            company, date_from, date_to, cost_center=cost_center, branch=self._branch(request)
        )
        return self._respond(request, "analytical-expenses", payload)


# ---------------------------------------------------------------------------
# الحزمة (ب): تحليلات المشتريات
# ---------------------------------------------------------------------------


class PurchaseBySupplierView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.purchase_by_supplier(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "purchase-by-supplier", payload)


class PurchaseByProductView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.purchase_by_product(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "purchase-by-product", payload)


class PurchasePriceVarianceView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.purchase_price_variance(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "purchase-price-variance", payload)


class PurchaseOnTimeDeliveryView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.purchase_on_time_delivery(company, date_from, date_to, branch=self._branch(request))
        return self._respond(request, "purchase-on-time-delivery", payload)


class TopSuppliersView(_ReportView):
    required_activity = "retail"

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        try:
            limit = int(request.query_params.get("limit") or 10)
        except ValueError:
            limit = 10
        payload = services.top_suppliers(
            company, date_from, date_to, limit=max(1, min(limit, 50)), branch=self._branch(request)
        )
        return self._respond(request, "top-suppliers", payload)


class BonusReportView(_ReportView):
    """تقرير المكافآت — سطر لكل مكافأة موظف داخل دورة مكافآت.

    فلترة: الفترة (فترة الصرف المستهدفة) · الموظف · القسم · الفرع ·
    نوع المكافأة (ثابت/نسبة) · الحالة. صلاحية الرواتب `reports:view_payroll`:
    أجر أفراد لا يكفيه `reports:view` العام.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.bonus_report(
            company,
            date_from,
            date_to,
            branch=self._branch(request),
            employee=request.query_params.get("employee") or None,
            department=request.query_params.get("department") or None,
            calculation=request.query_params.get("calculation") or None,
            status=request.query_params.get("status") or None,
        )
        return self._respond(request, "bonus-report", payload)


class SeparateSheetReportView(_ReportView):
    """كشف الإضافي وكشف الجمع — صف لكل موظف في كشوف البند «كشف منفصل».

    العمود المتغيّر بين الكشفين مدخل البند نفسه: نسبة الإضافة للإضافي،
    وعدد الأيام للجمع. الصفوف من لقطة مستند التطبيق لا من إعادة حساب.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        from hr.models import PayrollComponent

        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        kind = (request.query_params.get("kind") or "overtime").lower()
        if kind not in ("overtime", "allowance"):
            return Response({"detail": "كشف غير معروف."}, status=400)
        component = None
        component_id = request.query_params.get("component")
        if component_id:
            component = PayrollComponent.objects.filter(company=company, pk=component_id).first()
            if component is None:
                return Response({"detail": "اختر بندًا من الشركة."}, status=400)
        payload = services.separate_sheet_report(
            company,
            date_from,
            date_to,
            kind=kind,
            component=component,
            branch=self._branch(request),
            employee=request.query_params.get("employee") or None,
        )
        return self._respond(request, "separate-sheet", payload)


class SalaryIncreaseReportView(_ReportView):
    """تقرير العلاوات — سطر لكل موظف شمله قرار زيادة مُطبَّق.

    فلترة: الفترة (شهر السريان) · الموظف · القسم · الفرع · نوع العقد.
    نفس صلاحية الرواتب `reports:view_payroll`.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.salary_increase_report(
            company,
            date_from,
            date_to,
            branch=self._branch(request),
            employee=request.query_params.get("employee") or None,
            department=request.query_params.get("department") or None,
            contract_type=request.query_params.get("contract_type") or None,
        )
        return self._respond(request, "salary-increase-report", payload)


class InsuranceWageReportView(_ReportView):
    """الأجر التأميني الجديد: الأساسي + بنود الأجر المتغير ÷ ١٢ (قرار أحمد ٢٨/١٢).

    فلتر على «خاضع للتأمينات» في الموظف نفسه، والفترة يختارها المستخدم.
    نفس صلاحية تقارير الرواتب `reports:view_payroll`.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.insurance_wage_report(
            company,
            date_from=date_from,
            date_to=date_to,
            branch=self._branch(request),
            overrides=self._wage_overrides(request),
        )
        return self._respond(request, "insurance-wage-report", payload)

    @staticmethod
    def _wage_overrides(request):
        """تعديلات اليد من ?wages=12:1234.5,15:900 — الشاشة تمرّرها في
        التصدير نفسه، فيطلع الإكسل بنفس أرقام الشاشة المطبوعة."""
        raw = request.query_params.get("wages") or ""
        overrides = {}
        for chunk in raw.split(","):
            if ":" not in chunk:
                continue
            employee_id, value = chunk.split(":", 1)
            try:
                overrides[int(employee_id)] = value
            except ValueError:
                continue
        return overrides


class ApplyInsuranceWageView(_ReportView):
    """«تطبيق على الكل»: يحدّث أجر التأمين للموظفين بتاريخ المراجعة.

    التطبيق يمرّ على أحداث التأمين (`WAGE_CHANGE`) لا على الحقل مباشرة،
    فيبقى السجل التاريخي كاملًا، ويُقيَّد في سجل التدقيق.
    """

    permission_map = {"post": ("hr", "edit")}

    def post(self, request):
        company, err = _get_company(request)
        if err:
            return err
        rows = request.data.get("rows") or []
        event_date = request.data.get("event_date") or None
        if not rows:
            return Response({"detail": "لا صفوف لتطبيقها."}, status=400)
        from hr.services import apply_insurance_wage_changes

        try:
            result = apply_insurance_wage_changes(
                company,
                [(int(row["employee"]), row["wage"]) for row in rows],
                event_date=datetime.date.fromisoformat(event_date) if event_date else None,
                actor=request.user,
            )
        except ValidationError as exc:
            return Response({"detail": getattr(exc, "message_dict", None) or exc.messages}, status=400)
        return Response(result)


class PayrollCycleReportView(_ReportView):
    """تقرير دورة مرتبات مجمّع — رأس بالدورة وإجمالياتها وتفصيل بالبنود.

    `?cycle=<id>` يحدد الدورة؛ بلا معرّف تُقرأ أحدث دورة تتقاطع مع الفترة.
    الإجماليات من الحقول المخزّنة في الدورة نفسها التي تُرحَّل بها، فلا
    يخرج رقم لا يطابقها. نفس صلاحية الرواتب `reports:view_payroll`.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        date_from, date_to, err = self._period(request)
        if err:
            return err
        payload = services.payroll_cycle_report(
            company,
            cycle_id=request.query_params.get("cycle") or None,
            date_from=date_from,
            date_to=date_to,
            branch=self._branch(request),
        )
        return self._respond(request, "payroll-cycle-report", payload)


class BonusSignatureSheetView(_ReportView):
    """كشف توقيعات دورة مكافآت: اسم الموظف · الأساس · المستحق · توقيع.

    `?run=<id>` يحدد الدورة. الأعمدة تتغيّر مع طريقة حساب الدورة: مبلغ ثابت
    (اسم · مستحق · توقيع) · نسبة (اسم · أساسي · مستحق · توقيع) · عدد أيام
    (اسم · أساسي · عدد الأيام · مستحق · توقيع).
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        payload = services.bonus_signature_sheet(
            company,
            run_id=request.query_params.get("run") or None,
            branch=self._branch(request),
        )
        return self._respond(request, "bonus-signature-sheet", payload)


class HolidayAllowanceSignatureSheetView(_ReportView):
    """كشف توقيعات دورة بدل عطلات: اسم الموظف · أيام العطلات · أجر اليوم · المستحق.

    `?run=<id>` يحدد الدورة؛ بلا `run` يرجع كشفًا فاضيًا بملاحظة توجيهية.
    """

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        payload = services.holiday_allowance_signature_sheet(
            company,
            run_id=request.query_params.get("run") or None,
            branch=self._branch(request),
        )
        return self._respond(request, "holiday-allowance-signature-sheet", payload)


class SalaryIncreaseSignatureSheetView(_ReportView):
    """كشف توقيعات قرار زيادة: الأساس قبل · الزيادة · الأساس بعد · تاريخ السريان."""

    permission_map = {"get": ("reports", "view_payroll")}

    def get(self, request):
        company, err = _get_company(request)
        if err:
            return err
        payload = services.salary_increase_signature_sheet(
            company,
            decision_id=request.query_params.get("decision") or None,
            branch=self._branch(request),
        )
        return self._respond(request, "salary-increase-signature-sheet", payload)
