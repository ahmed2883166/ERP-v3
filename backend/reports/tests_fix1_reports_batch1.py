"""دفعة إصلاح ١ — تقارير فرعية (78617e94): كشف عميل يتصل بين الشهور،
أعمار مستخلص معكوس التحصيل، وضريبة طبي/مقاولات معكوسة لاحقًا.

السيناريوهات من تقرير إعادة المطابقة:
- أولًا-٩ + كسر جديد ١: تخصيص مقدمة وشيك مؤجل واسترداد نقدي قبل الفترة
  لا يدخلون افتتاحي الكشف فينقطع الشهران.
- أولًا-٧: تحصيل مستخلص عُكس لاحقًا يختفي من أعمار ما قبل العكس،
  وفائض التحصيل يُتخطى.
- ثانيًا-١٤: ضريبة مستخلص/زيارة عُكست لاحقًا تسقط من شهرها ولا تظهر
  سالبة في شهر العكس.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal, seed_default_chart
from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque
from contracting.models import BillingCollection, BillingLine, BOQItem, Contract, ProgressBilling, Project
from contracting.services import approve_billing, collect_billing, reverse_billing, reverse_collection, submit_billing
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from medical.models import Patient, Visit, VisitInvoice
from modules.services import activate_core_modules
from partners.models import Customer
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import CustomerRefund
from reports.services import ar_aging, partner_statement, sales_tax
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    allocate_customer_advance,
    create_customer_advance,
    create_customer_receipt,
    post_sales_invoice,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def _months(today):
    """(أول الشهر السابق، آخره، أول الحالي) — فترة الكشفين المتصلين."""
    current_start = today.replace(day=1)
    prev_end = current_start - datetime.timedelta(days=1)
    prev_start = prev_end.replace(day=1)
    return prev_start, prev_end, current_start


class CustomerStatementContinuityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.prev_start, self.prev_end, self.current_start = _months(self.today)
        create_fiscal_year(self.company, self.prev_start.year)
        create_fiscal_year(self.company, self.today.year)
        self.customer = create_customer_with_opening(company=self.company, name="عميل الكشف", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف الكشف",
            sku="P-FIX1-STMT",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5000"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="fix1-stmt",
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الكشف",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )

    def _invoice(self, amount, number, day):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(amount) / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _prev_statement(self):
        return partner_statement(self.company, "customer", self.customer, self.prev_start, self.prev_end)

    def _current_statement(self):
        return partner_statement(self.company, "customer", self.customer, self.current_start, self.today)

    def test_advance_allocation_before_period_enters_opening(self):
        invoice = self._invoice("100000", "SI-FIX1-ALLOC", self.prev_start + datetime.timedelta(days=4))
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("40000"),
            advance_date=self.prev_start + datetime.timedelta(days=5),
            created_by=self.user,
        )
        allocate_customer_advance(
            advance,
            invoice=invoice,
            amount=Decimal("40000"),
            allocation_date=self.prev_start + datetime.timedelta(days=6),
            created_by=self.user,
        )
        prev = self._prev_statement()
        current = self._current_statement()
        self.assertEqual(Decimal(prev["closing_balance"]), Decimal("60000.00"))
        self.assertEqual(Decimal(current["opening_balance"]), Decimal("60000.00"))
        self.assertEqual(Decimal(current["closing_balance"]), Decimal("60000.00"))

    def test_post_dated_cheque_before_period_enters_opening_and_bounce_is_a_move(self):
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self._invoice("100000", "SI-FIX1-CHQ", self.prev_start + datetime.timedelta(days=4))
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-FIX1-1",
            bank_name="بنك مصر",
            amount=Decimal("60000"),
            issue_date=self.prev_start + datetime.timedelta(days=5),
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        prev = self._prev_statement()
        current = self._current_statement()
        self.assertEqual(Decimal(prev["closing_balance"]), Decimal("40000.00"))
        self.assertEqual(Decimal(current["opening_balance"]), Decimal("40000.00"))

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        # كشف الشهر السابق لا يُعاد كتابته، والارتداد حركة في شهره.
        self.assertEqual(Decimal(self._prev_statement()["closing_balance"]), Decimal("40000.00"))
        current = self._current_statement()
        self.assertEqual(Decimal(current["opening_balance"]), Decimal("40000.00"))
        self.assertEqual(Decimal(current["closing_balance"]), Decimal("100000.00"))
        labels = [line["doc_type"] for line in current["lines"]]
        self.assertIn("عكس استلام شيك وارد مؤجل", labels)

    def test_cash_refund_appears_and_enters_opening(self):
        self._invoice("100000", "SI-FIX1-REF", self.prev_start + datetime.timedelta(days=4))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("100000"),
            receipt_date=self.prev_start + datetime.timedelta(days=5),
            created_by=self.user,
        )
        refund_txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("30000"),
            transaction_date=self.prev_start + datetime.timedelta(days=6),
            description="استرداد نقدي للعميل",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        CustomerRefund.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            receipt=receipt,
            treasury_account=self.bank,
            treasury_transaction=refund_txn,
            refund_date=self.prev_start + datetime.timedelta(days=6),
            amount=Decimal("30000"),
            status=CustomerRefund.Status.POSTED,
        )
        prev = self._prev_statement()
        current = self._current_statement()
        self.assertEqual(Decimal(prev["closing_balance"]), Decimal("30000.00"))
        self.assertIn("استرداد نقدي للعميل", [line["doc_type"] for line in prev["lines"]])
        self.assertEqual(Decimal(current["opening_balance"]), Decimal("30000.00"))
        self.assertEqual(Decimal(current["closing_balance"]), Decimal("30000.00"))


class ContractingAgingAndTaxTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(
            name="شركة مقاولات دفعة ١", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="fix1-con-user", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        self.today = datetime.date.today()
        self.prev_start, self.prev_end, self.current_start = _months(self.today)
        create_fiscal_year(company, self.prev_start.year)
        create_fiscal_year(company, self.today.year)
        self.company = company
        self.branch = branch
        self.customer = Customer.objects.create(company=company, name="عميل المشروع")
        self.cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الخزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
        )
        post_treasury_transaction(
            company=company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=self.prev_start,
            counterpart_account=get_account(company, "3000"),
            created_by=self.user,
        )
        self.project = Project.objects.create(company=company, branch=branch, name="برج", client=self.customer)
        self.contract = Contract.objects.create(
            company=company,
            project=self.project,
            number="C-FIX1",
            title="تنفيذ",
            amount=Decimal("1000000"),
            retention_rate=Decimal("0"),
        )
        self.boq = BOQItem.objects.create(
            company=company,
            project=self.project,
            code="B1",
            description="خرسانة",
            quantity=Decimal("1000"),
            unit_price=Decimal("1000"),
        )

    def _approved_billing(self, number, qty="100", tax_rate="0", day=None):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=day or (self.prev_start + datetime.timedelta(days=4)),
            retention_rate=Decimal("0"),
            tax_rate=Decimal(tax_rate),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000")
        )
        submit_billing(billing.pk, company=self.company, actor=self.user)
        return approve_billing(billing.pk, company=self.company, actor=self.user)

    def test_reversed_collection_keeps_past_aging_and_statement(self):
        billing = self._approved_billing("BILL-FIX1-1", qty="72")
        collection = collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=self.prev_start + datetime.timedelta(days=6),
            amount=Decimal("50000"),
            user=self.user,
        )
        self.assertEqual(Decimal(ar_aging(self.company, self.prev_end)["total"]), Decimal("22000.00"))

        reverse_collection(collection.pk, company=self.company, actor=self.user)
        # أعمار وكشف ما قبل العكس كما كانا، والعكس حركة في شهره.
        self.assertEqual(Decimal(ar_aging(self.company, self.prev_end)["total"]), Decimal("22000.00"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("72000.00"))
        prev = partner_statement(self.company, "customer", self.customer, self.prev_start, self.prev_end)
        current = partner_statement(self.company, "customer", self.customer, self.current_start, self.today)
        self.assertEqual(Decimal(prev["closing_balance"]), Decimal("22000.00"))
        self.assertEqual(Decimal(current["opening_balance"]), Decimal("22000.00"))
        self.assertEqual(Decimal(current["closing_balance"]), Decimal("72000.00"))
        self.assertIn("عكس تحصيل مستخلص", [line["doc_type"] for line in current["lines"]])

    def test_overcollection_surplus_is_a_credit_in_aging(self):
        billing = self._approved_billing("BILL-FIX1-2", qty="72")
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=self.prev_start + datetime.timedelta(days=6),
            amount=Decimal("72000"),
            user=self.user,
        )
        # تحصيل زائد قديم/يدوي فوق المستحق: رصيد دائن على 1100.
        extra_txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("8000"),
            transaction_date=self.prev_start + datetime.timedelta(days=7),
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        BillingCollection.objects.create(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            treasury_transaction=extra_txn,
            number="COL-FIX1-EXTRA",
            collection_date=self.prev_start + datetime.timedelta(days=7),
            amount=Decimal("8000"),
            status=BillingCollection.Status.POSTED,
        )
        aging = ar_aging(self.company, self.prev_end)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))
        self.assertEqual(Decimal(aging["advances"]), Decimal("8000.00"))
        self.assertEqual(Decimal(aging["net_total"]), Decimal("-8000.00"))

    def test_reversed_billing_tax_stays_in_its_month_and_negative_in_reversal_month(self):
        billing = self._approved_billing("BILL-FIX1-TAX", qty="100", tax_rate="14")
        self.assertEqual(billing.tax_total, Decimal("14000.00"))
        reverse_billing(billing.pk, company=self.company, actor=self.user)

        prev = sales_tax(self.company, self.prev_start, self.prev_end)
        self.assertEqual(Decimal(prev["output"]["contracting_tax"]), Decimal("14000.00"))
        self.assertEqual(Decimal(prev["output"]["net_output_tax"]), Decimal("14000.00"))
        current = sales_tax(self.company, self.current_start, self.today)
        self.assertEqual(Decimal(current["output"]["contracting_tax"]), Decimal("-14000.00"))
        # الشهري يطابق الإجمالي في الشهرين.
        prev_monthly = {row["month"]: row for row in prev["monthly"]}
        self.assertEqual(Decimal(prev_monthly[self.prev_start.strftime("%Y-%m")]["output_tax"]), Decimal("14000.00"))
        current_monthly = {row["month"]: row for row in current["monthly"]}
        self.assertEqual(
            Decimal(current_monthly[self.current_start.strftime("%Y-%m")]["output_tax"]), Decimal("-14000.00")
        )

    def test_reversed_medical_tax_stays_in_its_month_and_negative_in_reversal_month(self):
        patient = Patient.objects.create(company=self.company, name="مريض دفعة ١")
        doctor = Employee.objects.create(
            company=self.company, code="DOC-FIX1", full_name_ar="د. دفعة ١", branch=self.branch, hire_date=self.today
        )
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=doctor,
            visit_date=self.prev_start + datetime.timedelta(days=4),
        )
        entry = post_journal(
            company=self.company,
            entry_date=self.prev_start + datetime.timedelta(days=4),
            description="فاتورة زيارة طبية",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("11400"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("10000")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("1400")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        invoice = VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            number="MED-FIX1-1",
            invoice_date=self.prev_start + datetime.timedelta(days=4),
            total_amount=Decimal("11400"),
            tax_total=Decimal("1400"),
            patient_share=Decimal("11400"),
            journal_entry=entry,
            status=VisitInvoice.Status.POSTED,
        )
        reverse_journal(entry, created_by=self.user)
        invoice.status = VisitInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])

        prev = sales_tax(self.company, self.prev_start, self.prev_end)
        self.assertEqual(Decimal(prev["output"]["medical_tax"]), Decimal("1400.00"))
        current = sales_tax(self.company, self.current_start, self.today)
        self.assertEqual(Decimal(current["output"]["medical_tax"]), Decimal("-1400.00"))
        current_monthly = {row["month"]: row for row in current["monthly"]}
        self.assertEqual(
            Decimal(current_monthly[self.current_start.strftime("%Y-%m")]["output_tax"]), Decimal("-1400.00")
        )
        # مرجع تقويمي: آخر يوم في الشهر السابق محسوب لا مخمّن.
        self.assertEqual(self.prev_end.day, calendar.monthrange(self.prev_start.year, self.prev_start.month)[1])
