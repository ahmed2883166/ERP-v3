"""ترقيم المستندات عند الترحيل في المشتريات.

المسودة بلا رقم (number="")، والرقم يُستهلك من عدّاد الشركة لحظة الترحيل
(أو أول خروج من المسودة للمستندات التي لا تُرحَّل)، والمسودات المتعددة
تتعايش على الرقم الفارغ بفضل الفهرس الجزئي. وترحيل مستند بتاريخ أقدم من
آخر مستند مرحّل من النوع نفسه مرفوض برسالة تحمل آخر تاريخ مسموح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReturn,
    SupplierRFQ,
)
from purchasing.services import (
    approve_purchase_order,
    post_purchase_invoice,
    send_rfq,
)
from purchasing.tests import make_approver, make_company
from retail.models import Product


class NumberOnPostBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مرقّم",
            sku="NUM-ON-POST-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )

    def _order(self, order_date=None, number=""):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            order_date=order_date or datetime.date(2026, 1, 10),
            status=PurchaseOrder.Status.DRAFT,
        )
        order.lines.create(
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return order

    def _invoice(self, invoice_date, number=""):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=invoice_date,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return invoice


class DraftHasNoNumberTests(NumberOnPostBase):
    def test_draft_order_has_blank_number_and_display_label(self):
        order = self._order()
        self.assertEqual(order.number, "")
        self.assertEqual(order.display_number, f"مسودة #{order.pk}")
        # مسودتان بلا رقم تتعايشان: الفهرس الجزئي لا يفرض تفرّدًا على "".
        second = self._order()
        self.assertEqual(PurchaseOrder.objects.filter(number="").count(), 2)
        self.assertNotEqual(order.display_number, second.display_number)

    def test_approve_assigns_number_once(self):
        order = self._order()
        approve_purchase_order(order, user=self.approver)
        order.refresh_from_db()
        self.assertEqual(order.number, "PO-00001")
        self.assertEqual(order.display_number, "PO-00001")

    def test_number_is_not_consumed_by_draft_creation(self):
        self._order()
        self._order()
        third = self._order()
        approve_purchase_order(third, user=self.approver)
        third.refresh_from_db()
        # ثلاث مسودات أُنشئت، ورقم واحد فقط استُهلك — للاعتماد.
        self.assertEqual(third.number, "PO-00001")

    def test_legacy_draft_number_is_kept(self):
        order = self._order(number="PO-LEGACY-7")
        approve_purchase_order(order, user=self.approver)
        order.refresh_from_db()
        self.assertEqual(order.number, "PO-LEGACY-7")


class PostingDateGuardTests(NumberOnPostBase):
    def test_posting_before_last_posted_invoice_is_refused(self):
        first = self._invoice(datetime.date(2026, 2, 10))
        post_purchase_invoice(first, user=self.user)

        older = self._invoice(datetime.date(2026, 2, 5))
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(older, user=self.user)
        message = str(ctx.exception)
        # الرسالة تحمل آخر تاريخ مسموح (بصيغة العرض dd/mm/yyyy أو ISO).
        self.assertTrue("آخر تاريخ مسموح" in message, message)
        self.assertTrue(("10/02/2026" in message) or ("2026-02-10" in message), message)
        older.refresh_from_db()
        self.assertEqual(older.status, PurchaseInvoice.Status.DRAFT)
        self.assertEqual(older.number, "")  # لم يُستهلك رقم على ترحيل مرفوض

    def test_same_date_is_allowed(self):
        first = self._invoice(datetime.date(2026, 3, 1))
        post_purchase_invoice(first, user=self.user)
        second = self._invoice(datetime.date(2026, 3, 1))
        post_purchase_invoice(second, user=self.user)
        second.refresh_from_db()
        self.assertEqual(second.number, "PI-00002")

    def test_approving_older_order_is_refused(self):
        newer = self._order(datetime.date(2026, 4, 20))
        approve_purchase_order(newer, user=self.approver)
        older = self._order(datetime.date(2026, 4, 1))
        with self.assertRaises(ValueError) as ctx:
            approve_purchase_order(older, user=self.approver)
        message = str(ctx.exception)
        self.assertTrue("آخر تاريخ مسموح" in message, message)
        self.assertTrue(("20/04/2026" in message) or ("2026-04-20" in message), message)


class ReturnAndRfqNumberingTests(NumberOnPostBase):
    def test_return_gets_number_at_post(self):
        invoice = self._invoice(datetime.date(2026, 5, 1))
        post_purchase_invoice(invoice, user=self.user)
        invoice_line = invoice.lines.get()

        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="",
            return_date=datetime.date(2026, 5, 2),
        )
        purchase_return.lines.create(
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("1"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        self.assertEqual(purchase_return.number, "")
        from purchasing.services import post_purchase_return

        post_purchase_return(purchase_return, user=self.user)
        purchase_return.refresh_from_db()
        self.assertEqual(purchase_return.number, "PR-00001")

    def test_rfq_number_at_send(self):
        rfq = SupplierRFQ.objects.create(
            company=self.company,
            branch=self.branch,
            number="",
            title="طلب عروض",
            rfq_date=datetime.date(2026, 6, 1),
            status=SupplierRFQ.Status.DRAFT,
            created_by=self.user,
        )
        rfq.lines.create(product=self.product, quantity=Decimal("3"))
        self.assertEqual(rfq.number, "")
        send_rfq(rfq, user=self.user)
        rfq.refresh_from_db()
        self.assertEqual(rfq.number, "RFQ-00001")
        self.assertEqual(rfq.status, SupplierRFQ.Status.SENT)
