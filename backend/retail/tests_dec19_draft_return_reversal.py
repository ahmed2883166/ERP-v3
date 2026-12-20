"""L-038 — مرتجع بيع مسودة لا يمنع عكس الفاتورة.

قبل الإصلاح: وجود مرتجع مسودة على الفاتورة كان يرفض عكسها برسالة «رحّل
المرتجع أو احذفه أولًا»، والمسودة بلا قيد ولا حركة مخزون — فحجزت الفاتورة
بلا سبب، وترحيل المرتجع ثم عكسه معًا شغل زائد لتصحيح فاتورة.

بعد الإصلاح: العكس يمرّ، والمسودة تبقى كما هي ولا تُرحَّل بعد العكس
(الترحيل يشترط فاتورة مرحّلة)، ومرتجع مرحّل يبقى يمنع العكس المباشر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn
from retail.services import post_sales_return, reverse_sales_invoice, reverse_sales_invoice_and_returns
from retail.tests import make_company
from warehouses.models import Warehouse

TODAY = datetime.date.today()


class DraftReturnReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مرتجع", opening_balance=0)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="L38", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مرتجع",
            sku="L38-P",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed",
            warehouse=cls.warehouse,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_invoice(self, quantity="4"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(TODAY),
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        created = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        posted = self.client.post(f"/api/retail/invoices/{created.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=created.data["id"])

    def _draft_return(self, invoice, quantity="1"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=TODAY,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_draft_return_no_longer_blocks_reversal(self):
        invoice = self._posted_invoice()
        draft = self._draft_return(invoice)
        reverse_sales_invoice(invoice, created_by=self.user, reason="فاتورة خاطئة")
        invoice.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(draft.status, SalesReturn.Status.DRAFT)
        # ولا تُرحَّل بعد العكس: الترحيل يشترط فاتورة مرحّلة.
        with self.assertRaisesMessage(ValueError, "غير مرحّلة"):
            post_sales_return(draft, created_by=self.user)

    def test_posted_return_still_blocks_direct_reversal(self):
        invoice = self._posted_invoice()
        ret = self._draft_return(invoice)
        post_sales_return(ret, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_sales_invoice(invoice, created_by=self.user, reason="عكس")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_linked_reversal_ignores_draft_and_reverses_posted(self):
        invoice = self._posted_invoice()
        posted_return = self._draft_return(invoice, quantity="1")
        post_sales_return(posted_return, created_by=self.user)
        draft = self._draft_return(invoice, quantity="1")
        reverse_sales_invoice_and_returns(invoice, created_by=self.user, reason="إلغاء كامل")
        invoice.refresh_from_db()
        posted_return.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(posted_return.status, SalesReturn.Status.REVERSED)
        self.assertEqual(draft.status, SalesReturn.Status.DRAFT)
