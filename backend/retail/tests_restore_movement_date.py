"""تاريخ حركة المخزون في مسارات الاستعادة والعكس.

بند ٣ (مراجعة أحمد، ١٥/١٢/٢٠٢٦): صرف بتاريخ ١٠ ديسمبر، عكس بتاريخ
١٥ ديسمبر — التاريخ الممرَّر إلى الاستعادة كان يُهمَل، فتُسجَّل الحركة
بتاريخ الترحيل (created_at) لا بتاريخ العكس، ويظهر أثر الاستعادة في
فترة غلط في دفتر الحركة والتقارير التاريخية.

الاستعادة بلا تاريخ تبقى على السلوك القديم: حركة بلا تاريخ مستند
(movement_date فارغ) فيُقرأ تاريخ إنشائها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.costing import consume_stock_detail, receive_stock, restore_stock, restore_stock_layers
from retail.models import Product, SalesInvoice, SalesReturn, StockMovement
from retail.services import post_sales_return, reverse_sales_invoice
from retail.tests import make_company


def _product(company, sku="MD-1", method="FIFO"):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method=method,
    )


class RestoreMovementDateTests(TestCase):
    """استعادة شرائح الصرف / كمية بتكلفة: التاريخ الممرَّر يصل للحركة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _product(cls.company)
        cls.dec01 = datetime.date(2026, 12, 1)
        cls.dec10 = datetime.date(2026, 12, 10)
        cls.dec15 = datetime.date(2026, 12, 15)
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            movement_date=cls.dec01,
        )
        _total, cls.breakdown = consume_stock_detail(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("4"),
            source_type="test_issue",
            source_id="ISS-1",
            movement_date=cls.dec10,
        )

    def test_restore_stock_layers_records_the_passed_date(self):
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            breakdown=self.breakdown,
            source_type="test_issue_reverse",
            source_id="ISS-1",
            movement_date=self.dec15,
        )
        movement = StockMovement.objects.get(source_type="test_issue_reverse", source_id="ISS-1")
        self.assertEqual(movement.movement_date, self.dec15)

    def test_restore_stock_layers_legacy_chunk_records_the_passed_date(self):
        """شريحة بلا طبقة (رصيد قديم/AVG): تعود كاستلام بتاريخ العكس نفسه."""
        legacy = [{"layer_id": None, "warehouse_id": None, "quantity": "2", "unit_cost": "50.0000"}]
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            breakdown=legacy,
            source_type="test_issue_reverse_legacy",
            source_id="ISS-2",
            movement_date=self.dec15,
        )
        movement = StockMovement.objects.get(source_type="test_issue_reverse_legacy", source_id="ISS-2")
        self.assertEqual(movement.movement_date, self.dec15)

    def test_restore_stock_records_the_passed_date(self):
        restore_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            source_type="test_restore",
            source_id="R-1",
            movement_date=self.dec15,
        )
        movement = StockMovement.objects.get(source_type="test_restore", source_id="R-1")
        self.assertEqual(movement.movement_date, self.dec15)

    def test_restore_without_date_keeps_creation_date(self):
        """بلا تاريخ: الحركة بلا تاريخ مستند فتظهر بتاريخ إنشائها كما قبل."""
        restore_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            source_type="test_restore_undated",
            source_id="R-2",
        )
        movement = StockMovement.objects.get(source_type="test_restore_undated", source_id="R-2")
        self.assertIsNone(movement.movement_date)


class DocumentReversalMovementDateTests(TestCase):
    """المسارات المستندية: الحركة تاخد تاريخ المستند/العكس لا تاريخ الترحيل."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=Decimal("0"))
        cls.product = _product(cls.company, "MD-2")
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            movement_date=datetime.date(2026, 12, 1),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()

    def _posted_invoice(self, invoice_date):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_sales_return_movement_carries_the_return_date(self):
        invoice = self._posted_invoice(datetime.date(2026, 12, 5))
        return_date = datetime.date(2026, 12, 12)
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=return_date,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        movement = StockMovement.objects.get(
            company=self.company,
            source_type="sales_return",
            source_id=ret.number,
            kind=StockMovement.Kind.SALES_RETURN,
        )
        self.assertEqual(movement.movement_date, return_date)

    def test_reversed_invoice_movement_carries_the_reversal_day(self):
        invoice = self._posted_invoice(datetime.date(2026, 12, 5))
        reverse_sales_invoice(invoice, created_by=self.user)
        movement = StockMovement.objects.get(
            company=self.company,
            source_type="sales_invoice_reverse",
            source_id=invoice.number,
            kind=StockMovement.Kind.SALES_RETURN,
        )
        self.assertEqual(movement.movement_date, datetime.date.today())
