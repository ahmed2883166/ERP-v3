"""fixes29 wave6 — tax: تقرير خصم المنبع بنطاق الفرع."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.tests import make_company
from tax.services import withholding_tax_report


class WithholdingReportBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.supplier_a = create_supplier_with_opening(company=cls.company, name="مورّد أول", opening_balance=0)
        cls.supplier_b = create_supplier_with_opening(company=cls.company, name="مورّد ثانٍ", opening_balance=0)
        cls.day = datetime.date(2025, 3, 1)

    def _invoice(self, branch, supplier, number):
        return PurchaseInvoice.objects.create(
            company=self.company,
            branch=branch,
            supplier=supplier,
            number=number,
            invoice_date=self.day,
            status=PurchaseInvoice.Status.POSTED,
            subtotal=Decimal("1000"),
            wht_rate=Decimal("1"),
            wht_amount=Decimal("10"),
        )

    def test_report_is_limited_to_the_requested_branch(self):
        self._invoice(self.branch, self.supplier_a, "PI-1")
        self._invoice(self.other_branch, self.supplier_b, "PI-2")
        report = withholding_tax_report(self.company, self.day, self.day, branch=self.branch)
        names = {row["supplier_name"] for row in report["suppliers"]}
        self.assertEqual(names, {"مورّد أول"})

    def test_report_without_branch_covers_the_company(self):
        self._invoice(self.branch, self.supplier_a, "PI-1")
        self._invoice(self.other_branch, self.supplier_b, "PI-2")
        report = withholding_tax_report(self.company, self.day, self.day)
        names = {row["supplier_name"] for row in report["suppliers"]}
        self.assertEqual(names, {"مورّد أول", "مورّد ثانٍ"})
