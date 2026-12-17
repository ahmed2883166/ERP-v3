"""سند دفع المورد يُخصَّص تلقائيًا على فاتورته (بند «الفواتير المسددة»).

قبل التعديل: دفعة بلا تخصيص صريح كانت تُرحَّل بلا أي PaymentAllocation،
فيظهر عمود «الفواتير المسددة» «—» وتبقى الفاتورة غير مسددة رغم أن مبلغ
الدفعة = إجماليها، ويبقى 2000 برصيد مدين فيظهر الخصوم بالسالب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, SupplierPayment
from purchasing.services import create_supplier_payment
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


class SupplierPaymentAutoAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورد", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="PA-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.bank.refresh_from_db()
        self.supplier.refresh_from_db()

    def _posted_invoice(self, quantity=1, cost="100"):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_cost": cost, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        post = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(post.status_code, 200, post.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def test_payment_without_explicit_allocation_links_the_invoice(self):
        invoice = self._posted_invoice()
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=datetime.date.today(),
            amount=invoice.total,
            user=self.user,
            confirm_negative_treasury=True,
        )
        allocations = PaymentAllocation.objects.filter(payment=payment)
        self.assertEqual(allocations.count(), 1)
        self.assertEqual(allocations.first().invoice_id, invoice.pk)
        self.assertEqual(allocations.first().amount, invoice.total)
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        # المستحق على المورد صفر: لا رصيد مدين معلّق في 2000.
        account = get_account(self.company, "2000")
        net = sum((line.debit - line.credit for line in account.journal_lines.all()), Decimal("0"))
        self.assertEqual(net, Decimal("0.00"))
