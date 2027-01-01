"""أعمار العهد والنثريات (P1-16) — تقرير على الحسابين الرقابيين 1160 و1020.

كانت بيانات العهد وصناديق النثريات مسجَّلة، والناقص هو التقرير الذي
يجمعها ويعمّرها: كم أمانة قائمة في يد الموظفين وفي الصناديق، ومنذ متى.

لكل بند هنا أربعة حراس (نفس نمط البنود الستة P1):
1. الإجمالي = مجموع الصفوف بالقرش (لا إجمالي محسوب بقاعدة ثانية).
2. المسار مسجَّل في REPORT_SPECS ويُصدَّر من نفس نتيجة الشاشة.
3. قراءة فقط: لا INSERT/UPDATE/DELETE أثناء بناء التقرير.
4. سقف استعلامات لا يتبع عدد الصفوف + سقف زمني — «أهم حاجة مش عاوز بطء».

العمر من تاريخ الحركة: العهدة من تاريخ صرفها، ورصيد الصندوق من تاريخ
آخر تمويل أو إعادة تعبئة (النقد القائم دخل الصندوق بتاريخه).
"""

import datetime
import time
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from petty_cash.models import PettyCashFund
from reports.export_specs import REPORT_SPECS, build_document
from reports.services import custody_petty_cash_aging
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

WRITE_KEYWORDS = ("INSERT INTO", "UPDATE ", "DELETE FROM")

# سقف الاستعلامات: ثابت لا يتبع عدد المستندات. القيمة المقاسة (٢٤/١٢)
# على صندوق واحد ثم على صندوقين + عهدتين — العدد لم يتغيّر.
QUERY_CAP = 20
TIME_CAP_SECONDS = 1.5


def _sum(rows, key):
    return sum((Decimal(str(row.get(key) or "0")) for row in rows), Decimal("0"))


class CustodyPettyCashAgingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        seed_company_hr_defaults(self.company)
        create_fiscal_year(self.company, 2026)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="cpa-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.employee = self._employee("CPA-1")
        self.employee2 = self._employee("CPA-2")

    def _employee(self, code):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(employee)
        return employee

    def _custody(self, employee, amount, issue_date):
        response = self.client.post(
            "/api/custody/custodies/",
            {
                "employee": employee.pk,
                "amount": amount,
                "purpose": "مشتريات مكتبية",
                "treasury_account": self.cash.pk,
                "issue_date": issue_date,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.data

    def _fund(self, code, approved, funding, funding_date, custodian=None):
        response = self.client.post(
            "/api/petty_cash/funds/",
            {
                "name": f"صندوق {code}",
                "code": code,
                "custodian": (custodian or self.employee).pk,
                "approved_amount": approved,
                "initial_funding_amount": funding,
                "funding_treasury_account": self.cash.pk,
                "funding_date": funding_date,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.data

    def _expense(self, fund_id, amount, expense_date, receipt):
        response = self.client.post(
            f"/api/petty_cash/funds/{fund_id}/expense/",
            {
                "expense_account": get_account(self.company, "6000").pk,
                "amount": amount,
                "description": "قرطاسية",
                "receipt_ref": receipt,
                "expense_date": expense_date,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.data

    def _report(self, as_of):
        return custody_petty_cash_aging(self.company, datetime.date.fromisoformat(as_of))

    def _bucket(self, data, key):
        return next(bucket for bucket in data["buckets"] if bucket["key"] == key)

    def _side(self, data, key):
        return next(side for side in data["sides"] if side["key"] == key)

    # ------------------------------------------------------------------ فارغ

    def test_empty_company_reports_zero_and_reconciles(self):
        data = self._report("2026-12-24")
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["totals"], {"custody": "0.00", "petty_cash": "0.00", "all": "0.00"})
        self.assertEqual(data["unallocated_total"], "0.00")
        self.assertEqual([bucket["total"] for bucket in data["buckets"]], ["0.00"] * 5)
        for side in data["sides"]:
            self.assertTrue(side["settlement"]["reconciled"], side["settlement"])
            self.assertEqual(side["settlement"]["ledger_balance"], "0.00")
        self.assertIn("custody-petty-cash-aging", REPORT_SPECS)

    # ------------------------------------------------------------ رصيد واحد

    def test_single_custody_ages_from_its_issue_date_and_ties_to_1160(self):
        self._custody(self.employee, "5000", "2026-11-20")
        data = self._report("2026-12-24")
        self.assertEqual(len(data["rows"]), 1)
        row = data["rows"][0]
        self.assertEqual(row["days"], 34)
        self.assertEqual(row["bucket"], "31_60")
        self.assertEqual(row["total"], "5000.00")
        self.assertEqual(Decimal(self._bucket(data, "31_60")["total"]), Decimal("5000"))
        self.assertEqual(self._bucket(data, "31_60")["count"], 1)
        self.assertEqual(Decimal(data["totals"]["custody"]), Decimal("5000"))
        custody = self._side(data, "custody")["settlement"]
        self.assertEqual(custody["ledger_balance"], "5000.00")
        self.assertEqual(custody["unallocated"], "0.00")
        self.assertTrue(custody["reconciled"])

    # ------------------------------------------------- شرائح متعددة

    def test_custody_and_fund_land_in_different_buckets(self):
        # عهدة منذ ٢٠٦ يومًا → أكثر من ٩٠، وصندوق آخر تمويل له منذ ٨٤ يومًا → ٦١–٩٠.
        self._custody(self.employee, "5000", "2026-06-01")
        fund = self._fund("CPA-PC-1", "10000", "10000", "2026-10-01", custodian=self.employee2)
        self._expense(fund["id"], "2000", "2026-11-01", "إيصال 1")
        data = self._report("2026-12-24")

        self.assertEqual(Decimal(self._bucket(data, "over_90")["total"]), Decimal("5000"))
        self.assertEqual(Decimal(self._bucket(data, "61_90")["total"]), Decimal("8000"))
        self.assertEqual(self._bucket(data, "current")["count"], 0)

        custody_rows = [row for row in data["rows"] if row["side"] == "custody"]
        petty_rows = [row for row in data["rows"] if row["side"] == "petty_cash"]
        self.assertEqual(Decimal(data["totals"]["custody"]), _sum(custody_rows, "total"))
        self.assertEqual(Decimal(data["totals"]["petty_cash"]), _sum(petty_rows, "total"))
        self.assertEqual(Decimal(data["totals"]["all"]), _sum(data["rows"], "total"))
        self.assertEqual(Decimal(data["totals"]["all"]), Decimal("13000"))

        # الصندوق: 10,000 تمويل − 2,000 مصروف = 8,000، و1020 في الدفتر نفسه.
        petty = self._side(data, "petty_cash")["settlement"]
        self.assertEqual(petty["ledger_balance"], "8000.00")
        self.assertEqual(petty["unallocated"], "0.00")
        self.assertTrue(petty["reconciled"])

    def test_petty_balance_equals_the_models_own_as_of_definition(self):
        fund = self._fund("CPA-PC-2", "10000", "10000", "2026-10-01")
        self._expense(fund["id"], "1500", "2026-11-01", "إيصال 2")
        as_of = datetime.date(2026, 12, 24)
        data = custody_petty_cash_aging(self.company, as_of)
        row = next(row for row in data["rows"] if row["side"] == "petty_cash")
        self.assertEqual(Decimal(row["total"]), PettyCashFund.objects.get(pk=fund["id"]).balance_as_of(as_of))

    def test_expense_after_as_of_does_not_reduce_the_historical_balance(self):
        fund = self._fund("CPA-PC-3", "10000", "10000", "2026-10-01")
        self._expense(fund["id"], "4000", "2026-12-20", "إيصال 3")
        before = self._report("2026-12-10")
        row = next(row for row in before["rows"] if row["side"] == "petty_cash")
        self.assertEqual(row["total"], "10000.00")

    # ------------------------------------------------------- المسار والتصدير

    def test_endpoint_serves_the_same_numbers_and_exports_them(self):
        self._custody(self.employee, "5000", "2026-11-20")
        url = reverse("custody-petty-cash-aging")
        self.assertEqual(url, "/api/reports/custody-petty-cash-aging/")
        response = self.client.get(url, {"as_of": "2026-12-24"})
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload["totals"]["custody"], "5000.00")
        document = build_document("custody-petty-cash-aging", payload)
        self.assertEqual(document.title, "أعمار العهد والنثريات — تسوية 1160/1020")
        self.assertEqual(document.sections[1].totals["total"], "5000.00")
        # إجمالي الشريحة في ذيل الجدول = مجموع صفوفها، لا صفرًا ولا رقمًا ثانيًا.
        self.assertEqual(document.sections[1].totals["31_60"], "5000.00")
        exported = self.client.get(url, {"as_of": "2026-12-24", "export": "csv"})
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported["X-Report-Export"], "custody-petty-cash-aging")

    def test_bad_as_of_is_rejected(self):
        response = self.client.get(reverse("custody-petty-cash-aging"), {"as_of": "24-12-2026"})
        self.assertEqual(response.status_code, 400, response.content)

    # --------------------------------------- قراءة فقط + سقف الاستعلامات

    def _measure(self, as_of="2026-12-24"):
        with CaptureQueriesContext(connection) as ctx:
            started = time.perf_counter()
            payload = self._report(as_of)
            elapsed = time.perf_counter() - started
        writes = [q["sql"] for q in ctx.captured_queries if any(word in q["sql"].upper() for word in WRITE_KEYWORDS)]
        return len(ctx.captured_queries), elapsed, writes, payload

    def test_report_is_read_only_and_query_count_does_not_grow_with_documents(self):
        self._custody(self.employee, "5000", "2026-06-01")
        self._fund("CPA-PC-4", "10000", "10000", "2026-10-01", custodian=self.employee2)
        count, elapsed, writes, _ = self._measure()
        self.assertEqual(writes, [], "التقرير كتب في قاعدة البيانات — التقارير قراءة فقط")
        self.assertLessEqual(count, QUERY_CAP, f"{count} استعلامًا")
        self.assertLess(elapsed, TIME_CAP_SECONDS, f"استغرق {elapsed:.3f} ثانية")

        # مستندات إضافية: نفس عدد الاستعلامات (لا N+1) والزمن لا يقفز.
        self._fund("CPA-PC-5", "10000", "6000", "2026-11-01")
        self._expense(
            PettyCashFund.objects.get(company=self.company, code="CPA-PC-5").pk, "500", "2026-11-05", "إيصال 5"
        )
        count2, elapsed2, writes2, payload = self._measure()
        self.assertEqual(writes2, [])
        self.assertEqual(count2, count, "عدد الاستعلامات نما مع المستندات")
        self.assertLess(elapsed2, TIME_CAP_SECONDS, f"استغرق {elapsed2:.3f} ثانية")
        self.assertEqual(Decimal(payload["totals"]["all"]), _sum(payload["rows"], "total"))
