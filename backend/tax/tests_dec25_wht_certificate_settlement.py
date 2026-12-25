"""بند ١ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): تسوية خصم المنبع مع شهادة مقاول باطن.

قبل الإصلاح: صف الشهادة في تقرير خصم المنبع يأتي بـ supplier_id=None، فبناء
مستند التسوية كان يرمي IntegrityError على العمود غير القابل للفراغ ولا
يُنشئ مستندًا ولا سدادًا — أكبر خصم منبع عمليًا (المقاولات) لا يُسوّى.

بعد الإصلاح: السطر يُنشأ (بمورّد المقاول المرتبط إن وُجد)، ولقطته تُبنى من
الشهادات نفسها، والسداد من المستند يعمل ويصفّر 2130. والصفوف تُدمج لكل
مورّد: مقاول مربوط بمورّد عنده فاتورة شراء في الفترة نفسها = سطر واحد،
وتفصيل المصدر (فاتورة/شهادة) في اللقطة لا في السطور.

أربعة اختبارات هنا. مسار فواتير الشراء العادي (بلا شهادات) مغطّى في
`tax.tests_dec18_wht_settlement` و`tax.tests_dec20_wht_open_items`.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import approve_subcontractor_certificate, create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from tax.models import WhtSettlement
from tax.services import create_wht_settlement, pay_wht_settlement, wht_account_balance
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    debit = sum((row.debit for row in rows), D("0"))
    credit = sum((row.credit for row in rows), D("0"))
    return (debit - credit).quantize(D("0.01"))


class WhtCertificateSettlementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = get_account(self.company, "2100")
        settings_row.withholding_tax_account = get_account(self.company, "2130")
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع تسوية الباطن")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=D("1000000"),
            retention_rate=D("0"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="WHT-CERT-1",
            purchase_price=D("1000"),
            sale_price=D("1500"),
            cost_method="FIFO",
        )
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق التسوية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )

    def _approved_certificate(self, amount=D("100000"), rate=D("3")):
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 6, 15),
            amount=amount,
            withholding_rate=rate,
            user=self.user,
        )
        return approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

    def test_settlement_is_created_from_a_subcontractor_certificate(self):
        self._approved_certificate()
        # الخصم 3% من 100,000 = 3,000 دائن 2130 — قبل الإصلاح: IntegrityError هنا.
        settlement = create_wht_settlement(
            self.company, datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30), user=self.user
        )
        self.assertEqual(settlement.total_withheld, D("3000.00"))
        line = settlement.lines.get()
        self.assertIsNone(line.supplier_id)
        self.assertEqual(line.supplier_name, "مقاول باطن")
        self.assertEqual(line.wht_amount, D("3000.00"))
        self.assertEqual(line.base_amount, D("100000.00"))
        self.assertEqual(line.invoices_count, 1)
        self.assertEqual(len(line.documents), 1)
        self.assertEqual(line.documents[0]["kind"], "subcontractor_certificate")
        self.assertEqual(line.documents[0]["wht"], "3000.00")
        self.assertEqual(wht_account_balance(self.company), D("3000.00"))

    def test_line_is_linked_to_the_subcontractor_supplier_when_it_has_one(self):
        supplier = create_supplier_with_opening(company=self.company, name="مقاول باطن", opening_balance=0)
        self.subcontractor.supplier = supplier
        self.subcontractor.save(update_fields=["supplier"])
        self._approved_certificate()
        settlement = create_wht_settlement(
            self.company, datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30), user=self.user
        )
        line = settlement.lines.get()
        self.assertEqual(line.supplier_id, supplier.pk)
        self.assertEqual(line.supplier_name, "مقاول باطن")

    def test_settlement_can_be_paid_after_creation(self):
        self._approved_certificate()
        settlement = create_wht_settlement(
            self.company, datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30), user=self.user
        )
        paid = pay_wht_settlement(
            settlement,
            amount=D("3000"),
            treasury_account=self.treasury,
            payment_date=datetime.date(YEAR, 7, 10),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(paid.status, WhtSettlement.Status.PAID)
        self.assertEqual(wht_account_balance(self.company), D("0.00"))

    def _posted_purchase_invoice(self, supplier, number="PI-MERGE-1", base="5000"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=datetime.date(YEAR, 6, 10),
            wht_rate=D("3"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D("1"),
            unit_cost=D(base),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def test_rows_are_merged_per_supplier_with_the_source_kept_in_documents(self):
        supplier = create_supplier_with_opening(company=self.company, name="مقاول باطن", opening_balance=0)
        self.subcontractor.supplier = supplier
        self.subcontractor.save(update_fields=["supplier"])
        self._approved_certificate()  # خصم 3,000 من شهادة 100,000
        self._posted_purchase_invoice(supplier)  # خصم 150 من فاتورة 5,000
        settlement = create_wht_settlement(
            self.company, datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30), user=self.user
        )
        self.assertEqual(settlement.lines.count(), 1)
        line = settlement.lines.get()
        self.assertEqual(line.supplier_id, supplier.pk)
        self.assertEqual(line.supplier_name, "مقاول باطن")
        self.assertEqual(line.wht_amount, D("3150.00"))
        self.assertEqual(line.base_amount, D("105000.00"))
        self.assertEqual(line.invoices_count, 2)
        self.assertEqual(
            sorted(doc["kind"] for doc in line.documents), ["purchase_invoice", "subcontractor_certificate"]
        )
        self.assertEqual(settlement.total_withheld, D("3150.00"))
        self.assertEqual(wht_account_balance(self.company), D("3150.00"))
