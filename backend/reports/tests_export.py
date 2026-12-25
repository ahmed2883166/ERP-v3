"""تصدير التقارير (Excel/CSV): الصلاحية والفرع ومطابقة الأرقام للشاشة.

القواعد المفحوصة:
- التصدير على نفس مسار العرض ونفس صلاحيته: من لا يملك reports:view لا
  يُنزّل ملفًا (403)، ومن لا يملك reports:view_payroll لا يُنزّل تقرير
  المرتبات — لا مسار تصدير يتساهل.
- نطاق الفرع نفسه: مستخدم محدود بفرع يُصدّر أرقام فرعه فقط، ولا يفتح
  تصدير فرع آخر (403).
- الأرقام في الملف أرقام فعلية (لا نصوص) مطابقة لأرقام الشاشة، والتواريخ
  تواريخ حقيقية.
- الترويسة: اسم الشركة والفرع والتقرير والفترة والعملة ومن أعدّه ومتى.
- CSV: UTF-8 مع BOM، أرقام بلا فواصل آلاف، وعناوين عربية.
"""

import datetime
import io
from decimal import Decimal

from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from core.models import Branch, User
from core.services import create_fiscal_year
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

YEAR = 2026
DAY = datetime.date(YEAR, 6, 15)


def _rows_of(worksheet):
    """كل صفوف الورقة كقوائم قيم."""
    return [[cell.value for cell in row] for row in worksheet.iter_rows()]


def _find_value(worksheet, label):
    """قيمة الخلية التي تلي خلية تحمل النص المطلوب في أول عمود."""
    for row in _rows_of(worksheet):
        if row and row[0] == label:
            return row[1] if len(row) > 1 else None
    return None


def _table_header_row(worksheet, label):
    """رقم صف رأس جدول فيه عنوان العمود المطلوب (1-based)."""
    for index, row in enumerate(_rows_of(worksheet), start=1):
        if label in row:
            return index
    return None


class ReportExportTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.admin = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        create_fiscal_year(self.company, YEAR)
        self.roles = seed_default_roles(self.company)
        view_perm = Permission.objects.get(module__code="reports", action="view")
        RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=view_perm)
        self.limited = self._user("limited", self.branch_a, self.roles["accountant"])
        # دور بلا أي صلاحية: يُسند صراحةً فلا يسقط المستخدم إلى احتياطي
        # حقل الدور القديم (كل أدوار النظام الافتراضية تحمل reports:view).
        no_reports_role = Role.objects.create(company=self.company, code="no_reports", name_ar="بلا تقارير")
        self.no_permission = self._user("no_perm", self.branch_a, no_reports_role)
        self._entry(self.branch_a, "500")
        self._entry(self.branch_b, "900")
        self._entry(None, "200")

    # ————— تجهيز —————

    def _user(self, username, branch, role):
        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        if role is not None:
            assign_role(user, role, self.company, branch)
        return user

    def _entry(self, branch, amount):
        post_journal(
            company=self.company,
            entry_date=DAY,
            description=f"قيد فرع {branch.pk if branch else 'بلا فرع'}",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            branch=branch,
        )

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _get(self, user, path, **params):
        query = {"company": self.company.pk}
        query.update(params)
        return self._client(user).get(path, query)

    def _workbook(self, response):
        return load_workbook(io.BytesIO(response.content)).active

    # ————— الصلاحية —————

    def test_trial_balance_is_a_financial_report_for_permission_checks(self):
        report_role = Role.objects.create(company=self.company, code="trial_balance_report", name_ar="ميزان فقط")
        report_permission = Permission.objects.get(module__code="reports", action="view")
        RolePermission.objects.create(role=report_role, permission=report_permission)
        report_user = self._user("trial_balance_report_user", self.branch_a, report_role)
        visible = self._get(report_user, "/api/accounting/trial-balance/")
        self.assertEqual(visible.status_code, 200, visible.content)

        accounting_role = Role.objects.create(
            company=self.company, code="trial_balance_accounting", name_ar="محاسبة فقط"
        )
        accounting_permission = Permission.objects.get(module__code="accounting", action="view")
        RolePermission.objects.create(role=accounting_role, permission=accounting_permission)
        accounting_user = self._user("trial_balance_accounting_user", self.branch_a, accounting_role)
        hidden = self._get(accounting_user, "/api/accounting/trial-balance/")
        self.assertEqual(hidden.status_code, 403, hidden.content)

        no_permission = self._get(self.no_permission, "/api/accounting/trial-balance/")
        self.assertEqual(no_permission.status_code, 403, no_permission.content)

    def test_export_requires_reports_view_permission(self):
        """من لا يملك reports:view لا يصدّر — بنفس رفض العرض على الشاشة."""
        screen = self._get(self.no_permission, "/api/reports/income-statement/")
        export = self._get(self.no_permission, "/api/reports/income-statement/", export="xlsx")
        self.assertEqual(screen.status_code, 403, screen.content)
        self.assertEqual(export.status_code, 403, export.content)

    def test_payroll_report_export_requires_payroll_permission(self):
        """تقرير المرتبات بصلاحيته الخاصة: reports:view وحدها لا تكفي للتصدير."""
        response = self._get(
            self.limited,
            "/api/reports/payroll-tax/",
            export="xlsx",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        self.assertEqual(response.status_code, 403, response.content)

    def test_unknown_export_format_is_rejected(self):
        response = self._get(self.admin, "/api/reports/income-statement/", export="pdf")
        self.assertEqual(response.status_code, 400, response.content)

    def test_export_does_not_open_another_company(self):
        """?company= لغير المشرف العام مرفوض في التصدير كما في العرض."""
        response = self._get(
            self.limited, "/api/reports/income-statement/", export="xlsx", company=self.company.pk + 999
        )
        self.assertEqual(response.status_code, 403, response.content)

    # ————— نطاق الفرع —————

    def test_export_is_scoped_to_user_branch(self):
        """مستخدم فرع: أرقام الملف = أرقام شاشته = فرعه وحده (500 لا 1400)."""
        screen = self._get(
            self.limited, "/api/reports/income-statement/", date_from=f"{YEAR}-01-01", date_to=f"{YEAR}-12-31"
        )
        self.assertEqual(screen.status_code, 200, screen.content)
        export = self._get(
            self.limited,
            "/api/reports/income-statement/",
            export="xlsx",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        self.assertEqual(export.status_code, 200, export.content)
        worksheet = self._workbook(export)
        # اسم البند في قائمة الدخل صار «إيرادات النشاط» (تمييزًا عن الإيرادات
        # الأخرى التي تُعرض أسفل المجمل)؛ التست كان يبحث عن الاسم القديم.
        revenue = _find_value(worksheet, "إيرادات النشاط")
        self.assertIsNotNone(revenue, _rows_of(worksheet))
        self.assertEqual(Decimal(str(revenue)), Decimal(screen.data["revenue"]))
        self.assertEqual(Decimal(str(revenue)), Decimal("500.00"))

    def test_export_cannot_request_another_branch(self):
        response = self._get(
            self.limited,
            "/api/reports/income-statement/",
            export="xlsx",
            branch=self.branch_b.pk,
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        self.assertEqual(response.status_code, 403, response.content)

    def test_aging_export_totals_match_screen(self):
        """إجمالي الملف = إجمالي الشاشة في تقرير آخر (أعمار الذمم)."""
        screen = self._get(self.admin, "/api/reports/ar-aging/", as_of=f"{YEAR}-12-31")
        export = self._get(self.admin, "/api/reports/ar-aging/", export="xlsx", as_of=f"{YEAR}-12-31")
        self.assertEqual(screen.status_code, 200, screen.content)
        self.assertEqual(export.status_code, 200, export.content)
        worksheet = self._workbook(export)
        self.assertEqual(Decimal(str(_find_value(worksheet, "إجمالي الذمم"))), Decimal(screen.data["total"]))

    # ————— الشكل والأرقام —————

    def test_numbers_are_written_as_numbers(self):
        """الخلايا الرقمية أرقام فعلية في الملف، لا نصوص."""
        response = self._get(
            self.admin,
            "/api/reports/income-statement/",
            export="xlsx",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        worksheet = self._workbook(response)
        revenue_cell = None
        for row in worksheet.iter_rows():
            if row and row[0].value == "إيرادات النشاط":
                revenue_cell = row[1]
                break
        self.assertIsNotNone(revenue_cell)
        self.assertNotIsInstance(revenue_cell.value, str)
        self.assertIn("#,##0.00", revenue_cell.number_format)

    def test_header_carries_company_branch_period_and_user(self):
        response = self._get(
            self.admin,
            "/api/reports/income-statement/",
            export="xlsx",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        worksheet = self._workbook(response)
        values = [cell for row in _rows_of(worksheet) for cell in row]
        self.assertIn(self.company.name, values)
        self.assertIn("كل الفروع", values)  # مدير الشركة بلا فرع = كل الفروع
        self.assertIn("قائمة الدخل", values)
        # الفترة في الترويسة بقت dd/mm/yyyy زي باقي الواجهة (باتش 02-export).
        self.assertIn(f"من 01/01/{YEAR} إلى 31/12/{YEAR}", values)
        self.assertIn("EGP", values)
        self.assertIn(self.admin.username, values)
        self.assertIn("تاريخ الإعداد", values)

    def test_dates_are_real_dates_in_ledger_export(self):
        """تواريخ دفتر الأستاذ تواريخ حقيقية بتنسيق تاريخ لا نصوص."""
        response = self._get(
            self.admin,
            "/api/reports/general-ledger/",
            export="xlsx",
            account="1000",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        self.assertEqual(response.status_code, 200, response.content)
        worksheet = self._workbook(response)
        header_row = _table_header_row(worksheet, "التاريخ")
        self.assertIsNotNone(header_row)
        first_data_row = list(worksheet.iter_rows(min_row=header_row + 1, max_row=header_row + 1))[0]
        self.assertIsInstance(first_data_row[0].value, datetime.datetime)
        self.assertEqual(first_data_row[0].number_format, "dd/mm/yyyy")

    def test_general_ledger_export_ignores_pagination(self):
        """الملف كامل: الترقيم للشاشة، فلا يُقصّ التصدير إلى صفحة واحدة."""
        response = self._get(
            self.admin,
            "/api/reports/general-ledger/",
            export="xlsx",
            account="1000",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
            page=1,
            page_size=1,
        )
        self.assertEqual(response.status_code, 200, response.content)
        worksheet = self._workbook(response)
        header_row = _table_header_row(worksheet, "رقم القيد")
        ledger_rows = 0
        for row in worksheet.iter_rows(min_row=header_row + 1, values_only=True):
            if row[1] is not None and row[0] is not None:
                ledger_rows += 1
        self.assertEqual(ledger_rows, 3)  # ثلاثة قيود في ثلاث فروع

    def test_csv_is_utf8_with_bom_and_plain_numbers(self):
        response = self._get(
            self.admin,
            "/api/reports/income-statement/",
            export="csv",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertTrue(response.content.startswith("\ufeff".encode("utf-8")))
        text = response.content.decode("utf-8-sig")
        self.assertIn("قائمة الدخل", text)
        self.assertIn("إيرادات النشاط", text)
        # 1600.00 لا "1,600.00": الأرقام بلا فواصل آلاف ليقرأها Excel رقمًا.
        self.assertIn("1600.00", text)
        self.assertNotIn("1,600.00", text)

    def test_xlsx_filename_and_content_type(self):
        response = self._get(self.admin, "/api/reports/income-statement/", export="xlsx")
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn("income-statement-", response["Content-Disposition"])
        self.assertTrue(response["Content-Disposition"].endswith('.xlsx"'))

    def test_comparison_variant_exports_both_years(self):
        """قائمة الدخل بسنة المقارنة: عمودا الحالي والسابق في الملف."""
        response = self._get(
            self.admin,
            "/api/reports/income-statement/",
            export="xlsx",
            date_from=f"{YEAR}-01-01",
            date_to=f"{YEAR}-12-31",
            compare_year=YEAR - 1,
        )
        self.assertEqual(response.status_code, 200, response.content)
        worksheet = self._workbook(response)
        values = [cell for row in _rows_of(worksheet) for cell in row]
        self.assertIn("الفترة الحالية", values)
        self.assertIn("سنة المقارنة", values)
        self.assertIn("التغير %", values)

    def test_arabic_sheet_direction(self):
        response = self._get(self.admin, "/api/reports/income-statement/", export="xlsx")
        worksheet = self._workbook(response)
        self.assertTrue(worksheet.sheet_view.rightToLeft)

    def test_formula_like_text_is_not_a_formula(self):
        """نص يبدأ بـ = يُكتب نصًا — لا صيغة تُنفَّذ عند فتح الملف."""
        from reports.export_engine import Column, Document, Header, Section, TEXT, render_xlsx

        document = Document(
            title="اختبار",
            sections=[Section(title="جدول", columns=[Column("a", "بيان", TEXT)], rows=[{"a": "=1+1"}])],
        )
        header = Header(
            company_name="شركة",
            branch_name="فرع",
            currency="EGP",
            exported_by="مستخدم",
            exported_at=datetime.datetime(YEAR, 1, 1, 9, 0),
        )
        worksheet = load_workbook(io.BytesIO(render_xlsx(document, header))).active
        cell = worksheet.cell(row=worksheet.max_row, column=1)
        self.assertEqual(cell.value, "=1+1")
        self.assertEqual(cell.data_type, "s")
