"""بند ٤٣ (متوسط باقٍ) — ضريبة القيمة المضافة على الاستيراد بره مدخلات الإقرار.

السيناريو من التقرير النهائي لإعادة الفحص (رأس e54aa31d، 2026-12-24):
مارس — مدخلات متوقعة 8,400 (7,700 استيراد + 700 محلي)، والإقرار أظهر 700
و«حركات أخرى» −7,700. الصافي كان صحيحًا والقراءة خاطئة: ضريبة الاستيراد
تُرحَّل مدين 2100 في البيان الجمركي بلا فاتورة شراء تحملها، فكانت تسقط من
سطر المدخلات وتظهر حركة أخرى سالبة.

الإصلاح: ضريبة الاستيراد (قيود `foreigntrade_customs` على 2100) تُضاف إلى
سطر المدخلات وتُستبعد من «حركات أخرى» بنفس المقدار — الصافي لا يتغير.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from django.test import TestCase
from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import PurchaseInvoice
from tax.services import vat_by_code, vat_preview

D = Decimal
START = datetime.date(2026, 3, 1)
END = datetime.date(2026, 3, 31)


class ImportVatInVatReturnInputTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد محلي")
        # فاتورة شراء محلية بضريبة 700 على 2100.
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=datetime.date(2026, 3, 10),
            status=PurchaseInvoice.Status.POSTED,
            subtotal=D("10000"),
            tax_total=D("700"),
            total=D("10700"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 10),
            description="فاتورة شراء محلية 700 ضريبة",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": D("10000"), "credit": D("0")},
                {"account": get_account(self.company, "2100"), "debit": D("700"), "credit": D("0")},
                {"account": get_account(self.company, "2000"), "debit": D("0"), "credit": D("10700")},
            ],
            source_type="purchase_invoice",
            source_id=str(self.invoice.pk),
            created_by=self.admin,
            branch=self.branch,
        )

    def _customs_vat(self, amount="7700"):
        """قيد البيان الجمركي كما يكتبه post_customs_declaration: مدين 2100 / دائن 2120."""
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 15),
            description="بيان جمركي — ضريبة استيراد",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": D(amount), "credit": D("0")},
                {"account": get_account(self.company, "2120"), "debit": D("0"), "credit": D(amount)},
            ],
            source_type="foreigntrade_customs",
            source_id="1",
            created_by=self.admin,
            branch=self.branch,
        )

    def test_import_vat_lands_in_the_input_line_not_in_other_movements(self):
        self._customs_vat()
        preview = vat_preview(self.company, START, END)
        # 700 محلي + 7,700 استيراد = 8,400 مدخلات.
        self.assertEqual(D(preview["input_tax"]), D("8400.00"))
        self.assertEqual(D(preview["import_vat"]), D("7700.00"))
        self.assertEqual(D(preview["other_movements"]), D("0.00"))
        # الصافي = −مدخلات 8,400 (لا مخرجات في الفترة).
        self.assertEqual(D(preview["net_payable"]), D("-8400.00"))

    def test_code_breakdown_totals_match_the_return(self):
        self._customs_vat()
        breakdown = vat_by_code(self.company, START, END)
        self.assertEqual(D(breakdown["input"]["total_tax"]), D("8400.00"))
        names = [row["name"] for row in breakdown["input"]["rows"]]
        self.assertIn("ضريبة استيراد (بيانات جمركية)", names)

    def test_without_import_vat_nothing_changes(self):
        preview = vat_preview(self.company, START, END)
        self.assertEqual(D(preview["input_tax"]), D("700.00"))
        self.assertEqual(D(preview["other_movements"]), D("0.00"))
        self.assertEqual(D(preview["net_payable"]), D("-700.00"))
