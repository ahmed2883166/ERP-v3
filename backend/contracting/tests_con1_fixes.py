"""إصلاحات مقاولات: إقفال مع مستخلص معتمد، محجوز مقاول باطن، ضريبة مستخلص."""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.closing import close_fiscal_year, pre_close_check
from accounting.services import effective_journal_lines, get_account, post_journal
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from tax.services import vat_preview
from treasury.models import TreasuryAccount

from .models import BOQItem, BillingLine, Contract, ProgressBilling, Project, Subcontractor, SubcontractorContract
from .services import (
    approve_billing,
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    create_subcontractor_payment,
)
from .tests import make_approver, make_company

D = Decimal
YEAR = 2026


class ContractingCon1Tests(TestCase):
    def _close_after_year_end(self):
        year = self.fy
        with override_settings(TEST_TODAY=year.end_date + datetime.timedelta(days=1)):
            return close_fiscal_year(self.company, year, user=self.user)

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.fy = create_fiscal_year(self.company, YEAR)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("500000"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, 1, 1),
            description="رأس مال",
            lines=[
                {"account": "1000", "debit": D("500000"), "credit": D("0")},
                {"account": "3000", "debit": D("0"), "credit": D("500000")},
            ],
            branch=self.branch,
        )
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج", client=self.customer, status="ACTIVE"
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=D("1000000"),
            retention_rate=D("5"),
            status="ACTIVE",
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=D("1000"),
            unit_price=D("1000"),
        )

    def gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((r.debit - r.credit for r in rows), D("0"))

    def _billing(self, qty="500", tax_rate="14"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=f"BILL-{qty}-{tax_rate}",
            billing_date=datetime.date(YEAR, 6, 15),
            retention_rate=D("5"),
            tax_rate=D(tax_rate),
            created_by=self.user,
        )
        BillingLine.objects.create(billing=billing, boq_item=self.boq, executed_quantity=D(qty), unit_price=D("1000"))
        return approve_billing(billing.pk, actor=self.approver, company=self.company)

    def test_approved_uncollected_billing_does_not_block_year_close(self):
        billing = self._billing(qty="100", tax_rate="0")
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        kinds = {b["kind"] for b in pre_close_check(self.company, self.fy)}
        self.assertNotIn("progress_billings", kinds)
        self._close_after_year_end()
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)

    def test_subcontractor_retention_rate_applied_at_certificate(self):
        sub = Subcontractor.objects.create(company=self.company, supplier=self.supplier, name="مقاول باطن")
        contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-1",
            title="أعمال",
            amount=D("200000"),
            retention_rate=D("5"),
            status="ACTIVE",
        )
        cert = create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(YEAR, 6, 15),
            amount=D("120000"),
            user=self.user,
        )
        cert = approve_subcontractor_certificate(cert.pk, actor=self.approver, company=self.company)
        self.assertEqual(cert.retention_amount, D("6000.00"))
        self.assertEqual(self.gl("2300"), D("-6000"))
        self.assertEqual(self.gl("2000"), D("-114000"))
        self.assertEqual(self.gl("6300"), D("120000"))
        # محجوز يدوي إضافي مرفوض (لا ازدواج)، والصافي يُدفع كاملًا.
        with self.assertRaises(ValueError):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=contract,
                treasury_account=self.cash,
                payment_date=datetime.date(YEAR, 6, 20),
                amount=D("1000"),
                retention_held=D("100"),
                certificate=cert,
                user=self.user,
            )
        create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=contract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 6, 20),
            amount=D("114000"),
            certificate=cert,
            user=self.user,
        )
        self.assertEqual(self.gl("2000"), D("0"))
        self.assertEqual(self.gl("2300"), D("-6000"))

    def test_billing_tax_journal_and_vat_return(self):
        billing = self._billing(qty="500", tax_rate="14")
        self.assertEqual(billing.amount, D("500000.00"))
        self.assertEqual(billing.tax_total, D("70000.00"))
        self.assertEqual(billing.retention_amount, D("25000.00"))
        self.assertEqual(billing.net_amount, D("545000.00"))
        self.assertEqual(self.gl("2100"), D("-70000"))
        self.assertEqual(self.gl("4300"), D("-500000"))
        preview = vat_preview(self.company, datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30))
        self.assertEqual(preview["output_tax"], "70000.00")
        rows = preview["by_code"]["output"]["rows"]
        self.assertTrue(any(r["name"] == "مستخلصات مقاولات" and r["tax"] == "70000.00" for r in rows))
