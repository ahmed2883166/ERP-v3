"""M-095 — الشيك المربوط بفاتورة يُخصَّص لها لا لأقدم فاتورة مفتوحة.

قبل الإصلاح: `clear_cheque` بلا تخصيصات صريحة يمرّر `None` للإيصال/الدفعة،
والتخصيص التلقائي FIFO على أقدم فواتير الطرف — فشيك فاتورة أغسطس يُغلق
فاتورة مايو ويترك أغسطس «مستحقة». بعد الإصلاح: التخصيص يبدأ بالفاتورة
المربوطة بحد متبقيها ثم يكمل FIFO، ويُخزَّن ويُفحص بالمسار الصريح.
"""

import datetime
from decimal import Decimal

from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PaymentAllocation
from purchasing.services import post_purchase_invoice
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    invoice_remaining_for_allocation,
    post_sales_invoice,
)
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount

from django.test import TestCase


class ChequeLinkedInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل شيكات", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد شيكات", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="M095-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="m095",
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )

    def _sales_invoice(self, number, invoice_date, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=invoice_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _purchase_invoice(self, number, invoice_date, amount):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=invoice_date,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_received_cheque_allocates_to_its_linked_invoice(self):
        older = self._sales_invoice("INV-OLD", self.today - datetime.timedelta(days=60), "1000")
        newer = self._sales_invoice("INV-NEW", self.today - datetime.timedelta(days=5), "1000")
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="900001",
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            related_invoice_id=newer.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        # بند ٣٢: الاستلام سدّد الفاتورة المربوطة بقيد مباشر بلا إيصال عميل،
        # فمتبقيها صفر والمتبقي الأقدم كما هو — وهذا دليل التخصيص.
        self.assertIsNone(cheque.clearance_receipt_id)
        # الفاتورة المربوطة سُدّدت، والأقدم بقيت مستحقة.
        self.assertEqual(invoice_remaining_for_allocation(self.company, newer), Decimal("0"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, older), Decimal("1000"))

    def test_issued_cheque_allocates_to_its_linked_invoice(self):
        older = self._purchase_invoice("PINV-OLD", self.today - datetime.timedelta(days=60), "1000")
        newer = self._purchase_invoice("PINV-NEW", self.today - datetime.timedelta(days=5), "1000")
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="900002",
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today - datetime.timedelta(days=1),
            supplier=self.supplier,
            related_invoice_id=newer.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        # البنك بلا رصيد في التست — الشيك الصادر يصرفه بتأكيد السحب على المكشوف.
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        allocations = PaymentAllocation.objects.filter(payment__pk=cheque.clearance_payment_id)
        self.assertEqual([row.invoice_id for row in allocations], [newer.pk])
        from purchasing.services import purchase_invoice_remaining_for_allocation

        self.assertEqual(purchase_invoice_remaining_for_allocation(self.company, newer), Decimal("0"))
        self.assertEqual(purchase_invoice_remaining_for_allocation(self.company, older), Decimal("1000"))

    def test_cheque_bigger_than_linked_invoice_spills_to_other_open_invoices(self):
        older = self._sales_invoice("INV-A", self.today - datetime.timedelta(days=60), "400")
        newer = self._sales_invoice("INV-B", self.today - datetime.timedelta(days=5), "600")
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="900003",
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            related_invoice_id=newer.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        # fix3-5: الشيك الصادر المستحق اليوم يُرحَّل عند الإصدار (دفعة مورد
        # + قيد وسيط)، فقيد التحصيل يقفل 2105/البنك بلا تخصيص جديد. دليل
        # التوزيع هو متبقي الفواتير: المربوطة ٦٠٠ سُدّدت والباقي ٤٠٠ على
        # الأقدم — لا فاتورة تبقى مفتوحة.
        self.assertEqual(invoice_remaining_for_allocation(self.company, newer), Decimal("0"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, older), Decimal("0"))
