"""اختبارات دفتر الأستاذ العام والمساعد والمصروف التحليلي.

القواعد المفحوصة:
- دفتر الأستاذ: رصيد افتتاحي (قبل الفترة) + حركات مرتبة برصيد متحرك
  + ختامي = افتتاحي + صافي الفترة؛ المسودة مستبعدة؛ القيد المعكوس
  يصفّر أثره (الأصل + قيد العكس معًا داخلان في الأرصدة).
- كشف الحساب: نفس مصادر أعمار الذمم والرصيد المستحق (فواتير آجلة
  مرحّلة، مرتجعات آجلة، إيصالات/مدفوعات)؛ فواتير النقد لا تمسّ
  الذمم فلا تظهر.
- التحليلي: مصروفات 6xxx حسب مركز التكلفة × الحساب، مع سلة
  «بدون مركز تكلفة»؛ قيد العكس يلغي الأثر في المركز نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import (
    get_account,
    post_journal,
    reverse_journal,
)
from core.services import create_fiscal_year
from cost_centers.models import CostCenter
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
)
from purchasing.tests import make_company
from reports.services import (
    analytical_expenses,
    general_ledger,
    partner_statement,
)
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
    create_customer_receipt,
    post_sales_invoice,
    post_sales_return,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount


class LedgerBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # يوم ٢٠ من الشهر الحالي: الحركات تُؤرَّخ بـ«أول الشهر + ١..٣ أيام»،
        # وفي أول الشهر تقع في المستقبل فلا تظهر في دفتر الأستاذ.
        self.today = datetime.date.today().replace(day=20)
        # حدود السنة: القيود في هذا الملف تُؤرَّخ بعد اليوم بعشرة أيام، وقد
        # تقع في السنة المالية التالية. تُنشأ سنتها أيضًا وإلا رفض الحارس
        # الترحيل بـ«لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ».
        create_fiscal_year(self.company, self.today.year + 1)
        self.first = self.today.replace(day=1)
        self.prev = self.first - datetime.timedelta(days=10)
        self.prev2 = self.prev + datetime.timedelta(days=4)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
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
            quantity=Decimal("100"),
        )

    def _journal(self, lines, date, description="قيد اختبار"):
        return post_journal(
            company=self.company,
            entry_date=date,
            description=description,
            lines=[
                {"account": get_account(self.company, code), "debit": Decimal(str(d)), "credit": Decimal(str(c))}
                for code, d, c in lines
            ],
            confirm_negative_treasury=True,
        )

    def _sell(self, number, qty, date, tax_rate="0", method="CREDIT"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=date,
            payment_method=getattr(SalesInvoice.PaymentMethod, method),
        )
        if method in ("CASH", "BANK"):
            invoice.treasury_account = self.cash
            invoice.save(update_fields=["treasury_account"])
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal(tax_rate),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice, line

    def _buy(self, number, qty, date, unit_cost="50"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, number=number, invoice_date=date
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice


class GeneralLedgerTests(LedgerBase):
    def test_opening_running_closing(self):
        # قبل الفترة: مدين 6000 بمبلغ 1000.
        self._journal([("6000", "1000", "0"), ("1000", "0", "1000")], self.prev)
        # داخل الفترة: مدين 500 ثم دائن 200.
        self._journal([("6000", "500", "0"), ("1000", "0", "500")], self.first + datetime.timedelta(days=1))
        self._journal([("1000", "200", "0"), ("6000", "0", "200")], self.first + datetime.timedelta(days=2))
        # بعد الفترة: يُستبعد من الحركات.
        self._journal([("6000", "700", "0"), ("1000", "0", "700")], self.today + datetime.timedelta(days=10))
        result = general_ledger(self.company, get_account(self.company, "6000"), self.first, self.today)
        self.assertEqual(Decimal(result["opening_balance"]), Decimal("1000.00"))
        self.assertEqual(len(result["lines"]), 2)
        self.assertEqual(Decimal(result["lines"][0]["balance"]), Decimal("1500.00"))
        self.assertEqual(Decimal(result["lines"][1]["balance"]), Decimal("1300.00"))
        self.assertEqual(Decimal(result["totals"]["debit"]), Decimal("500.00"))
        self.assertEqual(Decimal(result["totals"]["credit"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("1300.00"))
        # الختامي = الافتتاحي + صافي الفترة.
        self.assertEqual(
            Decimal(result["closing_balance"]),
            Decimal(result["opening_balance"])
            + Decimal(result["totals"]["debit"])
            - Decimal(result["totals"]["credit"]),
        )

    def test_liability_account_sign(self):
        # حساب خصم (2000): الافتتاحي والرصيد في اتجاه الدائن.
        self._journal([("3100", "800", "0"), ("2000", "0", "800")], self.prev)
        result = general_ledger(self.company, get_account(self.company, "2000"), self.first, self.today)
        self.assertEqual(Decimal(result["opening_balance"]), Decimal("800.00"))
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("800.00"))

    def test_reversal_nets_to_zero(self):
        entry = self._journal([("6000", "2000", "0"), ("1000", "0", "2000")], self.today)
        reverse_journal(entry, created_by=self.user)
        result = general_ledger(self.company, get_account(self.company, "6000"), self.first, self.today)
        self.assertEqual(len(result["lines"]), 2)
        self.assertEqual({line["entry_status"] for line in result["lines"]}, {"POSTED", "REVERSED"})
        self.assertEqual(Decimal(result["totals"]["debit"]), Decimal("2000.00"))
        self.assertEqual(Decimal(result["totals"]["credit"]), Decimal("2000.00"))
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("0.00"))

    def test_draft_excluded(self):
        entry = JournalEntry.objects.create(
            company=self.company,
            number="JE-DRAFT",
            entry_date=self.today,
            status=JournalEntry.Status.DRAFT,
            description="مسودة",
        )
        JournalLine.objects.create(
            entry=entry, account=get_account(self.company, "6000"), debit=Decimal("900"), credit=Decimal("0")
        )
        result = general_ledger(self.company, get_account(self.company, "6000"), self.first, self.today)
        self.assertEqual(result["lines"], [])
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("0.00"))

    def test_page_beyond_last_clamps_to_last_page(self):
        # ثلاث حركات، صفحة بحجم 2 => صفحتان. طلب صفحة 99 يجب أن يُضبط على 2.
        for day in (1, 2, 3):
            self._journal(
                [("6000", "100", "0"), ("1000", "0", "100")],
                self.first + datetime.timedelta(days=day),
            )
        result = general_ledger(
            self.company, get_account(self.company, "6000"), self.first, self.today, page=99, page_size=2
        )
        self.assertEqual(result["pagination"]["total_pages"], 2)
        self.assertEqual(result["pagination"]["page"], 2)
        self.assertEqual(len(result["lines"]), 1)
        self.assertFalse(result["pagination"]["has_next"])
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("300.00"))

    def test_page_size_capped_at_1000(self):
        self._journal([("6000", "100", "0"), ("1000", "0", "100")], self.today)
        result = general_ledger(
            self.company, get_account(self.company, "6000"), self.first, self.today, page=1, page_size=999999
        )
        self.assertEqual(result["pagination"]["page_size"], 1000)
        self.assertEqual(len(result["lines"]), 1)

    def test_no_page_size_returns_everything(self):
        # مسار الطباعة: بلا page_size يرجع كل الحركات بلا كائن ترقيم.
        self._journal([("6000", "100", "0"), ("1000", "0", "100")], self.today)
        self._journal([("6000", "50", "0"), ("1000", "0", "50")], self.today)
        result = general_ledger(self.company, get_account(self.company, "6000"), self.first, self.today)
        self.assertIsNone(result.get("pagination"))
        self.assertEqual(len(result["lines"]), 2)

    def test_page_size_zero_does_not_disable_pagination(self):
        # حساب عليه حركات كثيرة (25 سطرًا): page_size=0 كان يسقط لمسار «بلا ترقيم»
        # فيرجع الحركات كلها؛ صار صفحة من سطر واحد وإجمالي الفترة كما هو.
        for _ in range(25):
            self._journal(
                [("6000", "100", "0"), ("1000", "0", "100")],
                self.first,
            )
        result = general_ledger(
            self.company, get_account(self.company, "6000"), self.first, self.today, page=1, page_size=0
        )
        self.assertIsNotNone(result.get("pagination"))
        self.assertEqual(result["pagination"]["page_size"], 1)
        self.assertEqual(result["pagination"]["total_rows"], 25)
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("2500.00"))
        # وبلا page_size (مسار الطباعة) ما زالت كل الحركات ترجع.
        full = general_ledger(self.company, get_account(self.company, "6000"), self.first, self.today)
        self.assertIsNone(full.get("pagination"))
        self.assertEqual(len(full["lines"]), 25)

    def test_endpoint_rejects_page_size_zero(self):
        self._journal([("6000", "100", "0"), ("1000", "0", "100")], self.today)
        base = (
            f"/api/reports/general-ledger/?company={self.company.id}"
            f"&account=6000&date_from={self.first}&date_to={self.today}"
        )
        for bad in ("0", "-5"):
            resp = self.client.get(f"{base}&page=1&page_size={bad}")
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn("page_size", resp.data["detail"])

    def test_general_ledger_endpoint(self):
        self._journal([("6000", "100", "0"), ("1000", "0", "100")], self.today)
        resp = self.client.get(
            f"/api/reports/general-ledger/?company={self.company.id}"
            f"&account=6000&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["closing_balance"], "100.00")
        resp = self.client.get(
            f"/api/reports/general-ledger/?company={self.company.id}"
            f"&account=9999&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 404)


# «النهاردة» مثبتة على يوم ٢٠ من الشهر الحالي: مدفوعات/كشوف التست مؤرَّخة
# بأول الشهر + أيام، وفي أول الشهر تقع في المستقبل فيرفضها الحارس.
_DAY20 = datetime.date.today().replace(day=20)


@override_settings(TEST_TODAY=_DAY20)
class PartnerStatementTests(LedgerBase):
    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=100)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=1000)

    def test_customer_statement(self):
        # قبل الفترة: فاتورة آجلة 500 − تحصيل 200 → افتتاحي 400.
        self._sell("INV-OLD", "5", self.prev)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("200"),
            receipt_date=self.prev2,
            created_by=self.user,
        )
        # داخل الفترة: فاتورة 300، مرتجع 100، تحصيل 150.
        invoice, line = self._sell("INV-NEW", "3", self.first + datetime.timedelta(days=1))
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SR-1",
            return_date=self.first + datetime.timedelta(days=2),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("150"),
            receipt_date=self.first + datetime.timedelta(days=3),
            created_by=self.user,
        )
        # فاتورة نقدية 1000: لا تمسّ 1100 فلا تظهر في الكشف.
        self._sell("INV-CASH", "10", self.first + datetime.timedelta(days=3), method="CASH")
        result = partner_statement(self.company, "customer", self.customer, self.first, self.today)
        self.assertEqual(Decimal(result["opening_balance"]), Decimal("400.00"))
        # الرصيد الافتتاحي سطر أول في الكشف (لا صندوق منفصل) — من #720.
        self.assertEqual(len(result["lines"]), 4)
        self.assertEqual(
            [line["doc_type"] for line in result["lines"]],
            ["رصيد ما قبل الفترة", "فاتورة مبيعات", "مرتجع مبيعات", "إيصال تحصيل"],
        )
        self.assertEqual(Decimal(result["lines"][0]["balance"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["lines"][1]["balance"]), Decimal("700.00"))
        self.assertEqual(Decimal(result["lines"][2]["balance"]), Decimal("600.00"))
        self.assertEqual(Decimal(result["lines"][3]["balance"]), Decimal("450.00"))
        self.assertEqual(Decimal(result["totals"]["debit"]), Decimal("300.00"))
        self.assertEqual(Decimal(result["totals"]["credit"]), Decimal("250.00"))
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("450.00"))

    def test_supplier_statement(self):
        # قبل الفترة: فاتورة 800 − دفعة 500 → افتتاحي 1300 (مع افتتاحي 1000).
        self._buy("PI-OLD", "16", self.prev)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.prev2,
            amount=Decimal("500"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        # داخل الفترة: فاتورة 400، مرتجع 100، دفعة 200.
        self._buy("PI-NEW", "8", self.first + datetime.timedelta(days=1))
        pret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-1",
            return_date=self.first + datetime.timedelta(days=2),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pret,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pret, user=self.user)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.first + datetime.timedelta(days=3),
            amount=Decimal("200"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        result = partner_statement(self.company, "supplier", self.supplier, self.first, self.today)
        self.assertEqual(Decimal(result["opening_balance"]), Decimal("1300.00"))
        self.assertEqual(len(result["lines"]), 4)
        self.assertEqual(
            [line["doc_type"] for line in result["lines"]],
            ["رصيد ما قبل الفترة", "فاتورة شراء", "مرتجع مورّد", "دفعة لمورّد"],
        )
        self.assertEqual(Decimal(result["lines"][0]["balance"]), Decimal("1300.00"))
        self.assertEqual(Decimal(result["lines"][1]["balance"]), Decimal("1700.00"))
        self.assertEqual(Decimal(result["lines"][2]["balance"]), Decimal("1600.00"))
        self.assertEqual(Decimal(result["lines"][3]["balance"]), Decimal("1400.00"))
        self.assertEqual(Decimal(result["totals"]["debit"]), Decimal("300.00"))
        self.assertEqual(Decimal(result["totals"]["credit"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("1400.00"))

    def test_empty_statement(self):
        customer = create_customer_with_opening(company=self.company, name="عميل بلا حركات", opening_balance=0)
        result = partner_statement(self.company, "customer", customer, self.first, self.today)
        self.assertEqual(Decimal(result["opening_balance"]), Decimal("0.00"))
        self.assertEqual(result["lines"], [])
        self.assertEqual(Decimal(result["closing_balance"]), Decimal("0.00"))

    def test_partner_statement_endpoint(self):
        resp = self.client.get(
            f"/api/reports/partner-statement/?company={self.company.id}"
            f"&partner_type=customer&partner={self.customer.id}"
            f"&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["partner_name"], "عميل اختبار")
        resp = self.client.get(
            f"/api/reports/partner-statement/?company={self.company.id}"
            f"&partner_type=customer&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(
            f"/api/reports/partner-statement/?company={self.company.id}"
            f"&partner_type=other&partner={self.customer.id}"
            f"&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 400)


class AnalyticalExpensesTests(LedgerBase):
    def setUp(self):
        super().setUp()
        self.center_a = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        self.center_b = CostCenter.objects.create(company=self.company, code="CC-B", name="مبيعات")

    def _expense(self, code, amount, center, date):
        post_journal(
            company=self.company,
            entry_date=date,
            description="مصروف اختبار",
            lines=[
                {
                    "account": get_account(self.company, code),
                    "debit": Decimal(str(amount)),
                    "credit": Decimal("0"),
                    "cost_center": center,
                },
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal(str(amount))},
            ],
            confirm_negative_treasury=True,
        )

    def test_grouped_by_center_and_account(self):
        # قبل الفترة: يُستبعد تمامًا (لا افتتاحي في التقرير التحليلي).
        self._expense("6000", "700", self.center_a, self.prev)
        self._expense("6000", "1000", self.center_a, self.first + datetime.timedelta(days=1))
        self._expense("6100", "500", self.center_a, self.first + datetime.timedelta(days=2))
        self._expense("6000", "300", None, self.first + datetime.timedelta(days=2))
        self._expense("6000", "200", self.center_b, self.first + datetime.timedelta(days=3))
        # تكلفة بضاعة (5000) ليست من 6xxx فتُستبعد. بلا مركز تكلفة:
        # الإسناد مرفوض أصلًا على حساب خارج نطاق التقرير (6xxx).
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تكلفة",
            lines=[
                {
                    "account": get_account(self.company, "5000"),
                    "debit": Decimal("999"),
                    "credit": Decimal("0"),
                },
                {"account": get_account(self.company, "1200"), "debit": Decimal("0"), "credit": Decimal("999")},
            ],
        )
        result = analytical_expenses(self.company, self.first, self.today)
        by_code = {c["code"]: c for c in result["centers"]}
        self.assertEqual(Decimal(by_code["CC-A"]["total"]), Decimal("1500.00"))
        self.assertEqual(
            {a["code"]: a["amount"] for a in by_code["CC-A"]["accounts"]}, {"6000": "1000.00", "6100": "500.00"}
        )
        self.assertEqual(Decimal(by_code["CC-B"]["total"]), Decimal("200.00"))
        unassigned = [c for c in result["centers"] if c["id"] is None]
        self.assertEqual(len(unassigned), 1)
        self.assertEqual(Decimal(unassigned[0]["total"]), Decimal("300.00"))
        self.assertEqual(Decimal(result["grand_total"]), Decimal("2000.00"))

    def test_filter_by_center(self):
        self._expense("6000", "1000", self.center_a, self.today)
        self._expense("6000", "200", self.center_b, self.today)
        result = analytical_expenses(self.company, self.first, self.today, cost_center=self.center_a)
        self.assertEqual(len(result["centers"]), 1)
        self.assertEqual(result["centers"][0]["code"], "CC-A")
        self.assertEqual(Decimal(result["grand_total"]), Decimal("1000.00"))

    def test_reversal_cancels_in_same_center(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="مصروف",
            lines=[
                {
                    "account": get_account(self.company, "6000"),
                    "debit": Decimal("1000"),
                    "credit": Decimal("0"),
                    "cost_center": self.center_a,
                },
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            confirm_negative_treasury=True,
        )
        reverse_journal(entry, created_by=self.user)
        result = analytical_expenses(self.company, self.first, self.today)
        self.assertEqual(Decimal(result["grand_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["centers"][0]["total"]), Decimal("0.00"))

    def test_analytical_expenses_endpoint(self):
        self._expense("6000", "400", self.center_a, self.today)
        resp = self.client.get(
            f"/api/reports/analytical-expenses/?company={self.company.id}&date_from={self.first}&date_to={self.today}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["grand_total"], "400.00")
        resp = self.client.get(
            f"/api/reports/analytical-expenses/?company={self.company.id}"
            f"&date_from={self.first}&date_to={self.today}"
            f"&cost_center={self.center_a.id}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["centers"]), 1)
        resp = self.client.get(
            f"/api/reports/analytical-expenses/?company={self.company.id}"
            f"&date_from={self.first}&date_to={self.today}&cost_center=99999"
        )
        self.assertEqual(resp.status_code, 404)

    def test_non_numeric_cost_center_filter_is_400(self):
        # قيمة غير رقمية كانت تمرّ إلى filter(pk=...) فترفع ValueError
        # وتُرجع 500 — صارت 400 برسالة عربية.
        for raw in ("abc", "12abc", "1.5", "-"):
            resp = self.client.get(
                f"/api/reports/analytical-expenses/?company={self.company.id}"
                f"&date_from={self.first}&date_to={self.today}&cost_center={raw}"
            )
            self.assertEqual(resp.status_code, 400, raw)
            self.assertIn("رقمي", resp.data["detail"])
