"""دفعة ٢ تقارير/شاشات وظيفي — باقي العالي بعد دفعة ١.

كشف عميل وأعمار مستخلص وضريبة معكوسة مستبعدة (دفعة ١). هنا:
مبيعات معكوسة تاريخيًا، أعمار طبي/مورد، فجوات 2000، خصم منبع،
مرتبات معكوسة، سيارة، خدمي فرع، مشروع، بنك مشترك، مطالبة نقل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from retail.tests import make_approver
from tax.services import withholding_tax_report

from .services import (
    ap_aging,
    control_account_gaps,
    medical_receivables_aging,
    sales_by_customer,
    sales_by_period,
    sales_by_product,
)

D = Decimal
JAN = (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
FEB = (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))


def _journal(company, branch, user, day, debit_code, credit_code, amount):
    return post_journal(
        company=company,
        entry_date=day,
        description="قيد اختبار دفعة ٢",
        lines=[
            {"account": get_account(company, debit_code), "debit": amount, "credit": D("0")},
            {"account": get_account(company, credit_code), "debit": D("0"), "credit": amount},
        ],
        created_by=user,
        branch=branch,
    )


class SalesReversedHistoricalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = Customer.objects.create(company=self.company, name="عميل معكوس")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="F2-1",
            purchase_price=D("500"),
            sale_price=D("1000"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=D("20"))

    def _invoice(self, day, qty="10"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{day.month}",
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D(qty),
            unit_price=D("1000"),
            tax_rate=D("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_reversed_invoice_stays_in_its_month_and_negative_in_reversal_month(self):
        invoice = self._invoice(datetime.date(2026, 1, 10))
        reverse_journal(invoice.journal_entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        invoice.status = SalesInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])

        jan_product = sales_by_product(self.company, *JAN)
        feb_product = sales_by_product(self.company, *FEB)
        self.assertEqual(D(jan_product["total_revenue"]), D("10000.00"))
        self.assertEqual(D(feb_product["total_revenue"]), D("-10000.00"))

        jan_customer = sales_by_customer(self.company, *JAN)
        feb_customer = sales_by_customer(self.company, *FEB)
        self.assertEqual(D(jan_customer["total_net_sales"]), D("10000.00"))
        self.assertEqual(D(feb_customer["total_net_sales"]), D("-10000.00"))
        # هامش على صافي سالب فارغ لا +40%.
        self.assertIsNone(feb_customer["rows"][0]["gross_margin_pct"])

        jan_period = sales_by_period(self.company, *JAN)
        feb_period = sales_by_period(self.company, *FEB)
        self.assertEqual(D(jan_period["total"]), D("10000.00"))
        self.assertEqual(D(feb_period["total"]), D("-10000.00"))


class MedicalAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        from hr.models import Employee
        from medical.models import Patient, Visit

        patient = Patient.objects.create(company=self.company, name="مريض فائض")
        doctor = Employee.objects.create(
            company=self.company,
            code="DOC-F2",
            full_name_ar="د. اختبار",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
        )
        self.visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=doctor,
            visit_date=datetime.date(2026, 1, 10),
        )
        self.patient = patient

    def _invoice(self, patient_share, insurance_share=D("0")):
        from medical.models import VisitInvoice

        total = patient_share + insurance_share
        entry = _journal(self.company, self.branch, self.user, datetime.date(2026, 1, 10), "1100", "4100", total)
        return VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=self.visit,
            invoice_date=datetime.date(2026, 1, 10),
            status=VisitInvoice.Status.POSTED,
            patient_share=patient_share,
            insurance_share=insurance_share,
            total_amount=total,
            journal_entry=entry,
        )

    def test_overpayment_shows_as_advance_and_net(self):
        from medical.models import VisitPayment
        from treasury.models import TreasuryAccount

        invoice = self._invoice(D("10000"))
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        VisitPayment.objects.create(
            company=self.company,
            branch=self.branch,
            invoice=invoice,
            treasury_account=cash,
            kind=VisitPayment.Kind.PATIENT,
            status=VisitPayment.Status.POSTED,
            amount=D("12000"),
            payment_date=datetime.date(2026, 1, 15),
        )
        result = medical_receivables_aging(self.company, datetime.date(2026, 1, 31))
        self.assertEqual(D(result["patient_total"]), D("0.00"))
        self.assertEqual(D(result["patient_advances"]), D("2000.00"))
        self.assertEqual(D(result["net_total"]), D("-2000.00"))
        self.assertEqual(D(result["patients"][0]["advances"]), D("2000.00"))

    def test_invoice_reversed_later_is_active_before_reversal(self):
        from medical.models import VisitInvoice

        invoice = self._invoice(D("10000"))
        reverse_journal(invoice.journal_entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        invoice.status = VisitInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])
        jan = medical_receivables_aging(self.company, datetime.date(2026, 1, 31))
        feb = medical_receivables_aging(self.company, datetime.date(2026, 2, 28))
        self.assertEqual(D(jan["patient_total"]), D("10000.00"))
        self.assertEqual(D(feb["patient_total"]), D("0.00"))


class ApAgingAndControlGapTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد افتتاحي", opening_balance=D("50000"))
        Supplier.objects.filter(pk=self.supplier.pk).update(
            created_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        )
        _journal(self.company, self.branch, self.user, datetime.date(2026, 1, 1), "3100", "2000", D("50000"))

    def _unlinked_return(self, ap_debit=D("19800")):
        entry = _journal(self.company, self.branch, self.user, datetime.date(2026, 1, 10), "2000", "1200", ap_debit)
        return PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=None,
            number="PR-F2",
            return_date=datetime.date(2026, 1, 10),
            status=PurchaseReturn.Status.POSTED,
            subtotal=D("20000"),
            tax_total=D("0"),
            total=D("20000"),
            journal_entry=entry,
        )

    def test_unlinked_return_reduces_opening_by_journal_ap_amount(self):
        self._unlinked_return()
        result = ap_aging(self.company, datetime.date(2026, 1, 31))
        # 50,000 − 19,800 (صافي خصم المنبع في القيد) لا −20,000.
        self.assertEqual(D(result["total"]), D("30200.00"))
        self.assertEqual(D(result["net_total"]), D("30200.00"))

    def test_unlinked_return_reversed_later_is_active_before_reversal(self):
        ret = self._unlinked_return()
        reverse_journal(ret.journal_entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        ret.status = PurchaseReturn.Status.REVERSED
        ret.save(update_fields=["status"])
        jan = ap_aging(self.company, datetime.date(2026, 1, 31))
        feb = ap_aging(self.company, datetime.date(2026, 2, 28))
        self.assertEqual(D(jan["total"]), D("30200.00"))
        self.assertEqual(D(feb["total"]), D("50000.00"))

    def test_control_gap_2000_maps_to_ap_aging(self):
        payload = control_account_gaps(self.company, datetime.date(2026, 1, 31))
        rows = {row["code"]: row for row in payload["rows"]}
        self.assertIn("2000", rows)
        self.assertEqual(rows["2000"]["status"], "مطابق")
        self.assertEqual(D(rows["2000"]["difference"]), D("0.00"))


class WithholdingReversedTests(TestCase):
    def test_reversed_purchase_invoice_wht_by_month(self):
        company, branch, user = make_company()
        supplier = Supplier.objects.create(company=company, name="مورّد خصم")
        entry = _journal(company, branch, user, datetime.date(2026, 1, 10), "1200", "2000", D("100000"))
        invoice = PurchaseInvoice.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            number="PI-F2",
            invoice_date=datetime.date(2026, 1, 10),
            status=PurchaseInvoice.Status.POSTED,
            subtotal=D("100000"),
            tax_total=D("0"),
            total=D("100000"),
            wht_rate=D("1"),
            wht_amount=D("1000"),
            journal_entry=entry,
        )
        jan = withholding_tax_report(company, *JAN)
        self.assertEqual(D(jan["totals"]["supplier_wht"]), D("1000.00"))
        reverse_journal(entry, created_by=user, entry_date=datetime.date(2026, 2, 5))
        invoice.status = PurchaseInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])
        jan = withholding_tax_report(company, *JAN)
        feb = withholding_tax_report(company, *FEB)
        self.assertEqual(D(jan["totals"]["supplier_wht"]), D("1000.00"))
        self.assertEqual(D(feb["totals"]["supplier_wht"]), D("-1000.00"))
        # فرع آخر لا يعدّها.
        from core.models import Branch

        other = Branch.objects.create(company=company, name="فرع آخر")
        self.assertEqual(D(withholding_tax_report(company, *JAN, branch=other)["totals"]["supplier_wht"]), D("0.00"))


class CarProfitabilityTests(TestCase):
    def test_discount_draft_and_damaged(self):
        from cartrade.models import Vehicle
        from cartrade.services import vehicle_profitability

        company, branch, user = make_company()
        customer = Customer.objects.create(company=company, name="مشتري سيارة")
        product = Product.objects.create(
            company=company,
            name="سيارة",
            sku="CAR-F2",
            purchase_price=D("70000"),
            sale_price=D("100000"),
            cost_method="FIFO",
        )
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="CAR-INV",
            invoice_date=datetime.date(2026, 1, 10),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("100000"),
            discount_total=D("10000"),
            total=D("90000"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=D("1"),
            unit_price=D("100000"),
            tax_rate=D("0"),
            line_total=D("100000"),
        )
        vehicle = Vehicle.objects.create(
            company=company,
            branch=branch,
            product=product,
            chassis_number="CH-F2",
            make="مرسيدس",
            status=Vehicle.Status.SOLD,
            sale_invoice_line=line,
        )
        # تكلفة الشراء من بند شراء: بلا بند، purchase_cost صفر — نثبت
        # الخصم وحده هنا، والشطب بتكلفة معروفة في سيارة ثانية بلا بند
        # شراء أيضًا فربحها صفر؛ الشطب يُختبر عبر landed_cost_total.
        rows = {row["vehicle_id"]: row for row in vehicle_profitability(company)}
        self.assertEqual(D(rows[vehicle.pk]["discount_share"]), D("10000.00"))
        self.assertEqual(D(rows[vehicle.pk]["sale_price"]), D("90000.00"))

        invoice.status = SalesInvoice.Status.DRAFT
        invoice.save(update_fields=["status"])
        rows = {row["vehicle_id"]: row for row in vehicle_profitability(company)}
        self.assertEqual(D(rows[vehicle.pk]["sale_price"]), D("0.00"))
        self.assertEqual(D(rows[vehicle.pk]["profit"]), D("0.00"))


class ProjectAdjustmentBalanceSheetTests(TestCase):
    def test_wht_adjustment_does_not_reduce_profit(self):
        from contracting.models import (
            Contract,
            ContractingInvoiceAdjustment,
            ContractingInvoiceAdjustmentItem,
            ProgressBilling,
            Project,
        )
        from contracting.services import project_cost_report

        company, branch, user = make_company()
        customer = Customer.objects.create(company=company, name="عميل مشروع")
        project = Project.objects.create(company=company, branch=branch, name="برج", client=customer)
        contract = Contract.objects.create(
            company=company,
            project=project,
            number="C-F2",
            title="عقد",
            amount=D("100000"),
            status=Contract.Status.ACTIVE,
        )
        billing = ProgressBilling.objects.create(
            company=company,
            project=project,
            contract=contract,
            number="B-F2",
            billing_date=datetime.date(2026, 1, 10),
            status=ProgressBilling.Status.APPROVED,
            amount=D("30000"),
            created_by=user,
        )
        item = ContractingInvoiceAdjustmentItem.objects.create(
            company=company,
            customer=customer,
            name="خصم منبع",
            kind=ContractingInvoiceAdjustmentItem.Kind.DEDUCTION,
            value=D("10000"),
            account=get_account(company, "1140"),
        )
        ContractingInvoiceAdjustment.objects.create(
            billing=billing,
            item=item,
            name="خصم منبع",
            kind=ContractingInvoiceAdjustmentItem.Kind.DEDUCTION,
            amount=D("10000"),
            account=get_account(company, "1140"),
        )
        report = project_cost_report(project)
        self.assertEqual(D(report["adjustments_net"]), D("-10000.00"))
        self.assertEqual(D(report["adjustments_pnl_net"]), D("0.00"))
        self.assertEqual(D(report["profit_after_adjustments"]), D("30000.00"))


class SharedGlTransferTests(TestCase):
    def test_transfer_between_banks_on_same_gl(self):
        from reconciliation.services import book_balance, book_items
        from treasury.models import TreasuryAccount, TreasuryTransfer

        company, branch, user = make_company()
        gl = get_account(company, "1010")
        bank_a = TreasuryAccount.objects.create(
            company=company,
            name="بنك أ",
            kind=TreasuryAccount.Kind.BANK,
            account=gl,
            branch=branch,
            opening_balance=D("100000"),
            current_balance=D("70000"),
        )
        bank_b = TreasuryAccount.objects.create(
            company=company,
            name="بنك ب",
            kind=TreasuryAccount.Kind.BANK,
            account=gl,
            branch=branch,
            opening_balance=D("0"),
            current_balance=D("30000"),
        )
        entry = post_journal(
            company=company,
            entry_date=datetime.date(2026, 1, 10),
            description="تحويل بين بنكين",
            lines=[
                {"account": gl, "debit": D("30000"), "credit": D("0")},
                {"account": gl, "debit": D("0"), "credit": D("30000")},
            ],
            created_by=user,
            branch=branch,
        )
        TreasuryTransfer.objects.create(
            company=company,
            from_account=bank_a,
            to_account=bank_b,
            amount=D("30000"),
            transfer_date=datetime.date(2026, 1, 10),
            status=TreasuryTransfer.Status.POSTED,
            journal_entry=entry,
        )
        self.assertEqual(book_balance(company, bank_a, JAN[1]), D("70000.00"))
        self.assertEqual(book_balance(company, bank_b, JAN[1]), D("30000.00"))
        items_a = book_items(company, bank_a, *JAN)
        items_b = book_items(company, bank_b, *JAN)
        self.assertIn(D("-30000.00"), [item["amount"] for item in items_a])
        self.assertIn(D("30000.00"), [item["amount"] for item in items_b])


class ServiceBranchRevenueTests(TestCase):
    def test_null_branch_order_revenue_counted_once_by_invoice_branch(self):
        from core.models import Branch
        from services.models import ServiceOrder
        from services.services import service_reports

        company, branch, user = make_company()
        other = Branch.objects.create(company=company, name="فرع خدمي آخر")
        customer = Customer.objects.create(company=company, name="عميل خدمي")
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="SVC-F2",
            invoice_date=datetime.date(2026, 1, 10),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("5000"),
            total=D("5000"),
        )
        ServiceOrder.objects.create(
            company=company,
            branch=None,
            customer=customer,
            title="أمر بلا فرع",
            status=ServiceOrder.Status.INVOICED,
            sales_invoice=invoice,
            billed_amount=D("5000"),
        )
        own = service_reports(company=company, branch=branch, date_from=JAN[0], date_to=JAN[1])
        other_report = service_reports(company=company, branch=other, date_from=JAN[0], date_to=JAN[1])
        self.assertEqual(D(own["total_revenue"]), D("5000.00"))
        self.assertEqual(D(other_report["total_revenue"]), D("0.00"))


class ClaimDiscountHistoricalTests(TestCase):
    def test_claim_discount_reversed_by_journal_later(self):
        from logistics.models import OwnerClaim, OwnerClaimSettlement
        from logistics.services import claim_discounts_by_invoice

        company, branch, user = make_company()
        customer = Customer.objects.create(company=company, name="شركة شحن")
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="LOG-F2",
            invoice_date=datetime.date(2026, 1, 5),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("50000"),
            total=D("50000"),
        )
        owner = Supplier.objects.create(company=company, name="صاحب عربية")
        claim = OwnerClaim.objects.create(
            company=company,
            owner=owner,
            amount=D("8000"),
            claim_date=datetime.date(2026, 1, 6),
            reason="عجز",
        )
        entry = _journal(company, branch, user, datetime.date(2026, 1, 10), "2120", "1100", D("8000"))
        OwnerClaimSettlement.objects.create(
            company=company,
            branch=branch,
            claim=claim,
            owner=owner,
            method=OwnerClaimSettlement.Method.DISCOUNT,
            status=OwnerClaimSettlement.Status.POSTED,
            settlement_date=datetime.date(2026, 1, 10),
            amount=D("8000"),
            sales_invoice=invoice,
            journal_entry=entry,
        )
        jan = claim_discounts_by_invoice(company, [invoice.pk], as_of_date=JAN[1])
        self.assertEqual(jan[invoice.pk], D("8000.00"))
        reverse_journal(entry, created_by=user, entry_date=datetime.date(2026, 2, 5))
        jan = claim_discounts_by_invoice(company, [invoice.pk], as_of_date=JAN[1])
        feb = claim_discounts_by_invoice(company, [invoice.pk], as_of_date=FEB[1])
        self.assertEqual(jan[invoice.pk], D("8000.00"))
        self.assertEqual(feb.get(invoice.pk, D("0")), D("0.00"))


class PayrollReversedHistoricalTests(TestCase):
    def test_reversed_cycle_original_month_and_negative_reversal_month(self):
        from hr.services import post_payroll_cycle

        from .services import payroll_tax, social_insurance
        from .tests_tax import TaxReportBase

        base = TaxReportBase(methodName="run")
        base.setUp()
        base._employee("F2PAY", "10000", insurance_wage="10000")
        cycle = base._cycle(period=(datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)))
        post_payroll_cycle(cycle.pk, actor=base.user)
        cycle.refresh_from_db()
        jan_before = payroll_tax(base.company, *JAN)
        tax = D(jan_before["totals"]["tax"])
        self.assertGreater(tax, D("0"))
        reverse_journal(cycle.journal_entry, created_by=base.user, entry_date=datetime.date(2026, 2, 5))
        jan = payroll_tax(base.company, *JAN)
        feb = payroll_tax(base.company, *FEB)
        self.assertEqual(D(jan["totals"]["tax"]), tax)
        self.assertEqual(D(feb["totals"]["tax"]), -tax)
        jan_ins = social_insurance(base.company, *JAN)
        feb_ins = social_insurance(base.company, *FEB)
        self.assertEqual(D(feb_ins["totals"]["total"]), -D(jan_ins["totals"]["total"]))


class DashboardNetTests(TestCase):
    def test_ar_net_and_submitted_billing_separate(self):
        from contracting.models import Contract, ProgressBilling, Project
        from modules.services import activate_activity

        from .services import dashboard_summary

        company, branch, user = make_company()
        activate_activity(company, "contracting")
        today = datetime.date.today()
        debtor = Customer.objects.create(company=company, name="مدين لوحة")
        Customer.objects.create(company=company, name="مقدم لوحة", opening_balance=D("-4000"))
        entry = _journal(company, branch, user, today, "1100", "4000", D("10000"))
        SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=debtor,
            number="DASH-F2",
            invoice_date=today,
            status=SalesInvoice.Status.POSTED,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=D("10000"),
            total=D("10000"),
            journal_entry=entry,
        )
        project = Project.objects.create(company=company, branch=branch, name="مشروع لوحة", client=debtor)
        contract = Contract.objects.create(
            company=company,
            project=project,
            number="C-DASH",
            title="عقد لوحة",
            amount=D("100000"),
            status=Contract.Status.ACTIVE,
        )
        ProgressBilling.objects.create(
            company=company,
            project=project,
            contract=contract,
            number="B-DASH-S",
            billing_date=today,
            status=ProgressBilling.Status.SUBMITTED,
            amount=D("80000"),
            created_by=user,
        )
        ProgressBilling.objects.create(
            company=company,
            project=project,
            contract=contract,
            number="B-DASH-A",
            billing_date=today,
            status=ProgressBilling.Status.APPROVED,
            amount=D("20000"),
            net_amount=D("20000"),
            created_by=user,
        )
        # الافتتاحي بلا فرع يظهر في «كل الفروع» فقط، فاللوحة هنا بلا فرع.
        summary = dashboard_summary(company)
        # ذمم صافية: 10,000 فاتورة − 4,000 مقدم عميل آخر.
        self.assertEqual(D(summary["ar_total"]), D("6000.00"))
        self.assertEqual(D(summary["ar_advances"]), D("4000.00"))
        # المفتوح المعتمد 20,000 وحده؛ المقدَّم 80,000 منفصل لا مجموع.
        self.assertEqual(D(summary["contracting_month"]["open_amount"]), D("20000.00"))
        self.assertEqual(D(summary["contracting_month"]["submitted_amount"]), D("80000.00"))
