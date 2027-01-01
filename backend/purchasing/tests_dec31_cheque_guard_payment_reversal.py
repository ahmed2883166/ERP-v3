"""عكس دفعة مورّد صرفت شيكًا محصَّلًا يُرفض (١ يناير).

`reverse_supplier_payment` ترفض العكس لما يكون فيه شيك صادر محصَّل مربوط
بالدفعة (`Cheque.clearance_payment_id`): العكس كان سيردّ الخزينة والمستحقات
ويترك الشيك «محصَّلًا» بلا مستند سداد — الصحيح ارتداد الشيك أولًا.
الحارس موجود في الخدمة، وهذا التست يثبّته فلا يُحذف في تعديل لاحق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice, reverse_supplier_payment
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class ChequeGuardPaymentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date(2027, 3, 31)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد شيك صادر", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف شيك",
            sku="CKG-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-CKG-1",
            invoice_date=datetime.date(2027, 3, 5),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CKG-1",
            bank_name="بنك الاختبار",
            amount=Decimal("1000"),
            issue_date=datetime.date(2027, 3, 1),
            due_date=datetime.date(2027, 3, 10),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "1000"}],
        )
        # البنك بلا رصيد في الاختبار: نؤكد الترحيل السالب بدل تمويل وهمي.
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED, "الشيك اتحصّل")
        self.assertIsNotNone(cheque.clearance_payment_id, "التحصيل أنشأ دفعة مورّد")
        self.payment_id = cheque.clearance_payment_id

    def test_reversing_the_payment_of_a_cleared_cheque_is_refused(self):
        from purchasing.models import SupplierPayment

        with self.assertRaises(ValueError) as ctx:
            reverse_supplier_payment(SupplierPayment.objects.get(pk=self.payment_id), user=self.user)
        # الصياغة الفعلية للحارس: بيوجّه لعكس التحصيل من شاشة الشيك ويسمّي
        # الشيك والجزء المؤرخ. الرفض نفسه هو المقيس، والنص المطالب به هو
        # نص المنتج الحالي (قرار main: نطابق الرسالة الأوضح لا نخفّف التوقع).
        message = str(ctx.exception)
        self.assertIn("عكسها من شاشة الشيك", message)
        self.assertIn("CKG-1", message)
