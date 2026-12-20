"""L-020: العكس المرتبط (فاتورة + مرتجعاتها) كان بلا سبب ولا أثر في التدقيق.

العيب على الكود:
- `POST /retail/invoices/{id}/reverse/` يشترط سببًا مكتوبًا، لكن
  `reverse-with-returns` — وهو أخطر (يعكس الفاتورة **وكل مرتجعاتها**)
  — كان يمرّ بلا سبب ولا تسجيل.
- شاشة نقطة البيع لا تعرض أي مسار إلغاء، فالمستخدم يروح لشاشة أخرى
  ويعكس من هناك بلا سياق.

الإصلاح هنا (الخادم): سبب مكتوب إلزامي في المسارين بنفس الرسالة،
والتدقيق يحمل السبب عبر `reverse_sales_invoice`.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.services import pos_sale, reverse_sales_invoice_and_returns
from retail.tests import make_company
from treasury.models import TreasuryAccount

POS_SESSIONS_URL = "/api/retail/pos-sessions/"


class LinkedReversalReasonTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="L020-1", sale_price=Decimal("100"), cost_method="FIFO"
        )
        # رصيد بطبقة تكلفة حقيقية: العكس بلا تكلفة تاريخية يُرفض الآن،
        # وهذا التست يختبر إلزام السبب لا التكلفة.
        from retail.costing import receive_stock

        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
            source_type="test",
            source_id="l020-seed",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            POS_SESSIONS_URL,
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice = pos_sale(
            company=self.company,
            branch=self.branch,
            payment_method="CASH",
            treasury_account=self.cash,
            items=[{"product": self.product, "quantity": Decimal("1")}],
            created_by=self.user,
        )

    def test_linked_reversal_needs_a_written_reason(self):
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            reverse_sales_invoice_and_returns(self.invoice, created_by=self.user)

    def test_api_linked_reversal_without_reason_is_rejected(self):
        resp = self.client.post(f"/api/retail/invoices/{self.invoice.pk}/reverse-with-returns/", {}, format="json")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سببًا مكتوبًا", str(resp.data))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.POSTED)

    def test_api_linked_reversal_with_reason_passes(self):
        resp = self.client.post(
            f"/api/retail/invoices/{self.invoice.pk}/reverse-with-returns/",
            {"reason": "إلغاء بيع بالخطأ"},
            format="json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.REVERSED)
