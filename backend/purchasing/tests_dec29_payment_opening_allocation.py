"""دفعة مورّد تغطي الرصيد الافتتاحي + فاتورة: التخصيص التلقائي لا يرفضها.

العيب (مراجعة أحمد): التوزيع التلقائي (FIFO) يستهلك من الرصيد الافتتاحي
أولًا ثم يخصص الباقي على الفواتير، لكنه بعد ذلك كان يشترط أن يساوي مجموع
تخصيصات الفواتير مبلغ الدفعة كله. مورد عليه افتتاحي ٥٠٠ وفاتورة ٢٠٠ ودفعة
٧٠٠: يُخصَّص ٢٠٠ على الفاتورة فقط (لأن ٥٠٠ ذهبت للافتتاحي) ثم يُرفض السند
برسالة «مجموع التخصيصات (200) يجب أن يساوي مبلغ الدفعة (700)» — مع أن
المبلغ صحيح والمستحق يكفيه.

القاعدة الآن: المتاح للتخصيص = الرصيد الافتتاحي + الفواتير المفتوحة،
والتخصيص لا يتجاوز مبلغ الدفعة، والباقي يبقى سلفة/رصيدًا دائنًا — نفس
قاعدة التوزيع اليدوي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, SupplierAdvance
from purchasing.services import create_supplier_payment, supplier_outstanding
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


class SupplierPaymentOpeningAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورد افتتاحي", opening_balance=Decimal("500")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك الدفع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف افتتاحي",
            sku="OPEN-ALLOC-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.bank.refresh_from_db()
        self.supplier.refresh_from_db()

    def _posted_invoice(self):
        """فاتورة شراء ٢ × ١٠٠ = ٢٠٠ مرحّلة."""
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": 2, "unit_cost": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        post = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(post.status_code, 200, post.content)
        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        self.assertEqual(Decimal(invoice.total), Decimal("200.00"))
        return invoice

    def test_auto_allocation_covers_opening_balance_and_invoice(self):
        """افتتاحي ٥٠٠ + فاتورة ٢٠٠، دفع ٧٠٠: السند يُرحَّل والتخصيص ٢٠٠ فقط."""
        invoice = self._posted_invoice()

        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=datetime.date.today(),
            amount=Decimal("700"),
            user=self.user,
            confirm_negative_treasury=True,
        )

        allocations = PaymentAllocation.objects.filter(payment=payment)
        self.assertEqual(allocations.count(), 1, "التخصيص على الفاتورة فقط؛ الافتتاحي ليس فاتورة")
        self.assertEqual(allocations.first().invoice_id, invoice.pk)
        self.assertEqual(Decimal(allocations.first().amount), Decimal("200.00"))
        self.assertEqual(Decimal(supplier_outstanding(self.company, self.supplier)), Decimal("0.00"))
        control = get_account(self.company, "2000")
        net = sum((line.debit - line.credit for line in control.journal_lines.all()), Decimal("0"))
        self.assertEqual(net, Decimal("0.00"), "رصيد المورد في الدفتر يجب أن يكون صفرًا")
        # الجزء الذي استهلك الافتتاحي ليس دفعة مقدمة: لا أصل وهمي في 1190.
        self.assertEqual(SupplierAdvance.objects.filter(supplier=self.supplier).count(), 0)
        advance_account = get_account(self.company, "1190")
        advance_net = sum((line.debit - line.credit for line in advance_account.journal_lines.all()), Decimal("0"))
        self.assertEqual(advance_net, Decimal("0.00"))

    def test_manual_allocation_follows_the_same_rule(self):
        """نفس الأرقام بالتخصيص اليدوي: ٢٠٠ على الفاتورة، والباقي يغطي الافتتاحي."""
        invoice = self._posted_invoice()
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=datetime.date.today(),
            amount=Decimal("700"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("200")}],
            manual_allocations=True,
            confirm_negative_treasury=True,
        )
        self.assertEqual(PaymentAllocation.objects.filter(payment=payment).count(), 1)
        self.assertEqual(Decimal(supplier_outstanding(self.company, self.supplier)), Decimal("0.00"))

    def test_remainder_beyond_the_opening_balance_becomes_a_prepayment(self):
        """دفعة ٨٠٠ على افتتاحي ٥٠٠ وفاتورة ٢٠٠: ٥٠٠ سداد افتتاحي و١٠٠ دفعة مقدمة."""
        self._posted_invoice()
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=datetime.date.today(),
            amount=Decimal("800"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        advances = SupplierAdvance.objects.filter(supplier=self.supplier)
        self.assertEqual(advances.count(), 1, "الزائد عن الافتتاحي والفواتير يجب أن يُسجَّل سلفة مستندية")
        self.assertEqual(Decimal(advances.first().amount), Decimal("100.00"))
        self.assertEqual(advances.first().source_payment_id, payment.pk)
        control = get_account(self.company, "2000")
        self.assertEqual(
            sum((line.debit - line.credit for line in control.journal_lines.all()), Decimal("0")),
            Decimal("0.00"),
            "ذمة المورد في الدفتر: الافتتاحي سُدِّد والباقي أُعيد تصنيفه إلى 1190",
        )
        advance_account = get_account(self.company, "1190")
        self.assertEqual(
            sum((line.debit - line.credit for line in advance_account.journal_lines.all()), Decimal("0")),
            Decimal("100.00"),
            "الدفعة المقدمة أصل في 1190",
        )

    def test_payment_above_the_available_amount_is_refused(self):
        """الحارس يبقى قائمًا: ٩٠٠ على مستحق ٧٠٠ مرفوضة."""
        self._posted_invoice()
        with self.assertRaises(ValueError) as caught:
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.bank,
                payment_date=datetime.date.today(),
                amount=Decimal("900"),
                user=self.user,
                confirm_negative_treasury=True,
            )
        self.assertIn("يتجاوز المستحق", str(caught.exception))
