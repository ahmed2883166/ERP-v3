"""اختبارات التقارير الضريبية حسب البلد — تقرأ النتائج المخزنة فقط.

مصر: ضريبة كسب العمل قانون 7/2024 من سطور دورات معتمدة، والتأمينات
الاجتماعية. السعودية: لا ضريبة دخل إطلاقًا + GOSI (سعودي/غير سعودي).
ضريبة المبيعات/المشتريات: من الضريبة المخزنة على الفواتير المرحّلة فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee, PayrollCycle, PayrollRuleSet
from hr.services import (
    approve_cycle,
    assign_default_components,
    calculate_payroll_cycle,
    seed_company_hr_defaults,
    send_cycle_to_review,
)
from modules.services import activate_activity, activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import post_purchase_invoice, post_purchase_return
from reports.services import payroll_tax, sales_tax, social_insurance
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
)
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


def make_tax_company(country="EG", currency="EGP", username="admin"):
    company = create_company_with_setup(
        name=unique_company_name(),
        currency_code=currency,
        country=country,
    )
    # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=username,
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    create_fiscal_year(company, 2027)
    return company, branch, admin


class TaxReportBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_tax_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.ruleset = PayrollRuleSet.objects.get(company=self.company)

    def _employee(self, code, basic, insured=True, insurance_wage=None, saudi=False, hire="2026-01-01"):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=self.branch,
            hire_date=hire,
            basic_salary=Decimal(basic),
            currency=self.company.currency,
            is_insured=insured,
            insurance_wage=Decimal(insurance_wage or basic),
            is_saudi_national=saudi,
        )
        assign_default_components(employee)
        return employee

    def _cycle(self, period=JAN_2027, stage="approved"):
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=period[0],
            period_end=period[1],
            payment_date=datetime.date(2027, 2, 5),
            rule_set=self.ruleset,
        )
        if stage in ("calculated", "review", "approved"):
            calculate_payroll_cycle(cycle.pk)
        if stage in ("review", "approved"):
            send_cycle_to_review(cycle.pk)
        if stage == "approved":
            approve_cycle(cycle.pk)
        return PayrollCycle.objects.get(pk=cycle.pk)


class EgyptPayrollTaxTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        # أساسي 51837 − تأمينات موظف 1837 = وعاء 50000 → ضريبة 9979.17
        # (المثال الموثق في hr/tests_tax.py).
        self._employee("E001", "51837", insurance_wage="30000")
        # أساسي 10000 − تأمينات 1100 = وعاء 8900 → ضريبة 592.50.
        self._employee("E002", "10000", insurance_wage="10000")
        self._cycle()

    def test_payroll_tax_rows_match_stored_lines(self):
        result = payroll_tax(self.company, *JAN_2027)
        self.assertTrue(result["has_income_tax"])
        self.assertEqual(result["country"], "EG")
        self.assertEqual(result["tax_law_reference"], "قانون 7 لسنة 2024")
        self.assertEqual(len(result["rows"]), 2)
        by_code = {r["employee_code"]: r for r in result["rows"]}
        first = by_code["E001"]
        self.assertEqual(Decimal(first["gross"]), Decimal("51837.00"))
        self.assertEqual(Decimal(first["taxable_base"]), Decimal("50000.00"))
        self.assertEqual(Decimal(first["tax"]), Decimal("9979.17"))
        self.assertEqual(Decimal(first["net_pay"]), Decimal("40020.83"))
        second = by_code["E002"]
        self.assertEqual(Decimal(second["taxable_base"]), Decimal("8900.00"))
        self.assertEqual(Decimal(second["tax"]), Decimal("592.50"))
        self.assertEqual(Decimal(second["net_pay"]), Decimal("8307.50"))
        totals = result["totals"]
        self.assertEqual(Decimal(totals["gross"]), Decimal("61837.00"))
        self.assertEqual(Decimal(totals["taxable_base"]), Decimal("58900.00"))
        self.assertEqual(Decimal(totals["tax"]), Decimal("10571.67"))
        self.assertEqual(Decimal(totals["net_pay"]), Decimal("48328.33"))
        self.assertEqual(totals["employee_count"], 2)
        self.assertEqual(totals["cycle_count"], 1)

    def test_social_insurance_rows_match_stored_lines(self):
        result = social_insurance(self.company, *JAN_2027)
        self.assertEqual(result["system_name_ar"], "التأمينات الاجتماعية")
        self.assertEqual(len(result["rows"]), 2)
        by_code = {r["employee_code"]: r for r in result["rows"]}
        first = by_code["E001"]
        # أجر 30000 مقيد عند الحد الأقصى 16700.
        self.assertEqual(Decimal(first["insurance_wage"]), Decimal("30000.00"))
        self.assertEqual(Decimal(first["insurance_base"]), Decimal("16700.00"))
        self.assertEqual(first["employee_rate"], "11")
        self.assertEqual(first["employer_rate"], "18.75")
        self.assertEqual(Decimal(first["employee_share"]), Decimal("1837.00"))
        self.assertEqual(Decimal(first["employer_share"]), Decimal("3131.25"))
        second = by_code["E002"]
        self.assertEqual(Decimal(second["insurance_base"]), Decimal("10000.00"))
        self.assertEqual(Decimal(second["employee_share"]), Decimal("1100.00"))
        self.assertEqual(Decimal(second["employer_share"]), Decimal("1875.00"))
        totals = result["totals"]
        self.assertEqual(Decimal(totals["employee_share"]), Decimal("2937.00"))
        self.assertEqual(Decimal(totals["employer_share"]), Decimal("5006.25"))
        self.assertEqual(Decimal(totals["total"]), Decimal("7943.25"))

    def test_empty_period_returns_zero_totals(self):
        result = payroll_tax(self.company, *FEB_2027)
        self.assertEqual(result["rows"], [])
        self.assertEqual(Decimal(result["totals"]["tax"]), Decimal("0.00"))
        result = social_insurance(self.company, *FEB_2027)
        self.assertEqual(result["rows"], [])
        self.assertEqual(Decimal(result["totals"]["total"]), Decimal("0.00"))

    def test_calculated_only_cycle_is_excluded(self):
        # دورة محسوبة فقط (بلا اعتماد) في فبراير — أرقامها غير نهائية.
        self._cycle(period=FEB_2027, stage="calculated")
        result = payroll_tax(self.company, *FEB_2027)
        self.assertEqual(result["rows"], [])
        self.assertEqual(Decimal(result["totals"]["tax"]), Decimal("0.00"))
        result = social_insurance(self.company, *FEB_2027)
        self.assertEqual(result["rows"], [])

    def test_payroll_tax_endpoint(self):
        resp = self.client.get(
            "/api/reports/payroll-tax/",
            {
                "company": self.company.pk,
                "date_from": str(JAN_2027[0]),
                "date_to": str(JAN_2027[1]),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["tax"], "10571.67")
        resp = self.client.get(
            "/api/reports/social-insurance/",
            {
                "company": self.company.pk,
                "date_from": str(JAN_2027[0]),
                "date_to": str(JAN_2027[1]),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["total"], "7943.25")


class SaudiTaxTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_tax_company(
            country="SA",
            currency="SAR",
            username="admin-sa",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.ruleset = PayrollRuleSet.objects.get(company=self.company)
        self.base = TaxReportBase()
        self.base.company = self.company
        self.base.branch = self.branch
        self.base.ruleset = self.ruleset
        # سعودي: أجر 10000 → موظف 975 / صاحب عمل 1175.
        self.base._employee("S001", "10000", saudi=True)
        # غير سعودي: أجر 10000 → موظف 0 / صاحب عمل 200 (أخطار مهنية).
        self.base._employee("S002", "10000", saudi=False)
        self.base._cycle()

    def test_payroll_tax_explicitly_no_income_tax(self):
        result = payroll_tax(self.company, *JAN_2027)
        self.assertFalse(result["has_income_tax"])
        self.assertEqual(result["rows"], [])
        self.assertEqual(Decimal(result["totals"]["tax"]), Decimal("0.00"))
        self.assertIn("لا تُطبق ضريبة دخل", result["note_ar"])
        self.assertEqual(result["tax_law_reference"], "لا ضريبة دخل على الرواتب — GOSI")
        resp = self.client.get(
            "/api/reports/payroll-tax/",
            {
                "company": self.company.pk,
                "date_from": str(JAN_2027[0]),
                "date_to": str(JAN_2027[1]),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["has_income_tax"])
        self.assertEqual(resp.data["rows"], [])

    def test_gosi_saudi_and_expat_rows(self):
        result = social_insurance(self.company, *JAN_2027)
        self.assertEqual(result["system_name_ar"], "التأمينات الاجتماعية GOSI")
        self.assertEqual(len(result["rows"]), 2)
        by_code = {r["employee_code"]: r for r in result["rows"]}
        saudi = by_code["S001"]
        self.assertTrue(saudi["is_saudi_national"])
        self.assertEqual(saudi["employee_rate"], "9.75")
        self.assertEqual(saudi["employer_rate"], "11.75")
        self.assertEqual(Decimal(saudi["employee_share"]), Decimal("975.00"))
        self.assertEqual(Decimal(saudi["employer_share"]), Decimal("1175.00"))
        expat = by_code["S002"]
        self.assertFalse(expat["is_saudi_national"])
        self.assertEqual(expat["employee_rate"], "0")
        self.assertEqual(expat["employer_rate"], "2")
        self.assertEqual(Decimal(expat["employee_share"]), Decimal("0.00"))
        self.assertEqual(Decimal(expat["employer_share"]), Decimal("200.00"))
        totals = result["totals"]
        self.assertEqual(Decimal(totals["employee_share"]), Decimal("975.00"))
        self.assertEqual(Decimal(totals["employer_share"]), Decimal("1375.00"))
        self.assertEqual(Decimal(totals["total"]), Decimal("2350.00"))


class SalesTaxTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
        )
        self.day = datetime.date(2027, 1, 15)

    def _sell(self, number, qty, tax_rate="14", date=None, post=True):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=date or self.day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal(tax_rate),
        )
        if post:
            submit_sales_invoice(invoice, user=self.user)
            approve_sales_invoice(invoice, user=self.approver)
            post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _buy(self, number, qty, tax_rate="14", date=None, post=True):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=date or self.day,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal("50"),
            tax_rate=Decimal(tax_rate),
        )
        if post:
            post_purchase_invoice(invoice, user=self.user)
        return invoice

    def test_sales_tax_posted_only(self):
        self._sell("INV-1", "4")  # ضريبة 56.00
        self._sell("INV-DRAFT", "2", post=False)  # مسودة — تُستبعد
        reversed_invoice = self._sell("INV-REV", "1")  # ضريبة 14 — تُعكس
        reverse_sales_invoice(reversed_invoice, created_by=self.user)
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SR-1",
            return_date=datetime.date(2027, 1, 20),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
            # تكلفة صريحة: المرتجع المستقل لا يخمّن التكلفة الحالية —
            # التست يختبر تقرير الضريبة لا التكلفة.
            unit_cost=Decimal("50"),
        )
        post_sales_return(ret, created_by=self.user)
        self._buy("PI-1", "10")  # ضريبة 70.00
        self._buy("PI-DRAFT", "5", post=False)  # مسودة — تُستبعد
        pret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-1",
            return_date=datetime.date(2027, 1, 22),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pret,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pret, user=self.user)

        result = sales_tax(self.company, *JAN_2027)
        out, inp = result["output"], result["input"]
        self.assertEqual(out["sales_invoices"], 1)
        self.assertEqual(Decimal(out["sales_tax"]), Decimal("56.00"))
        self.assertEqual(out["sales_returns"], 1)
        self.assertEqual(Decimal(out["sales_returns_tax"]), Decimal("14.00"))
        self.assertEqual(Decimal(out["net_output_tax"]), Decimal("42.00"))
        self.assertEqual(inp["purchase_invoices"], 1)
        self.assertEqual(Decimal(inp["purchase_tax"]), Decimal("70.00"))
        self.assertEqual(inp["purchase_returns"], 1)
        self.assertEqual(Decimal(inp["purchase_returns_tax"]), Decimal("14.00"))
        self.assertEqual(Decimal(inp["net_input_tax"]), Decimal("56.00"))
        self.assertEqual(Decimal(result["net_payable"]), Decimal("-14.00"))
        self.assertTrue(result["net_is_credit"])
        self.assertEqual(
            result["monthly"],
            [
                {
                    "month": "2027-01",
                    "output_tax": "42.00",
                    "input_tax": "56.00",
                    "net": "-14.00",
                }
            ],
        )

    def test_sales_tax_empty_period(self):
        result = sales_tax(self.company, *FEB_2027)
        self.assertEqual(Decimal(result["net_payable"]), Decimal("0.00"))
        self.assertFalse(result["net_is_credit"])
        self.assertEqual(result["monthly"], [])

    def test_sales_tax_endpoint(self):
        self._sell("INV-1", "4")
        resp = self.client.get(
            "/api/reports/sales-tax/",
            {
                "company": self.company.pk,
                "date_from": str(JAN_2027[0]),
                "date_to": str(JAN_2027[1]),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["output"]["net_output_tax"], "56.00")
        self.assertEqual(resp.data["net_payable"], "56.00")
