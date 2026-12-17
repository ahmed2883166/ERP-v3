"""مرتجع شراء فاتورة إذن استلام بسعر مختلف عن تكلفة الاستلام:
نصيب الكمية المرتجعة من فرق السعر الأصلي يُعكَس من 5100 بنسبة
الكمية، لا يُخلق إيراد/مصروف على 4200/5200 — ارتفاعًا وانخفاضًا،
على FIFO وAVG."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines
from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder, PurchaseReturn
from purchasing.services import post_goods_receipt, post_purchase_invoice, post_purchase_return
from purchasing.tests import make_approver, make_company
from retail.models import Product, Stock


class PurchaseReturnPriceVarianceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد فرق سعر", opening_balance=0)
        cls.today = datetime.date.today()
        cls._seq = 0

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _scenario(self, method, grn_cost, invoice_cost):
        """استلام 10 بتكلفة الإذن، فاتورة 10 بسعر مختلف، مرتجع 4 ثم 6."""
        self._seq += 1
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {method} {self._seq}",
            sku=f"VAR-{method}-{self._seq}",
            purchase_price=Decimal(grn_cost),
            sale_price=Decimal("200"),
            cost_method=method,
        )
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [{"product": product.pk, "quantity": "10", "unit_cost": grn_cost, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        order = PurchaseOrder.objects.get(pk=order_id)

        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        grn = post_goods_receipt(GoodsReceiptNote.objects.get(pk=resp.data["id"]), user=self.user)

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-VAR-{self._seq}",
            invoice_date=self.today,
        )
        line = invoice.lines.create(
            product=product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal("10"),
            unit_cost=Decimal(invoice_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        line.refresh_from_db()

        variance = (Decimal(invoice_cost) - Decimal(grn_cost)) * 10
        # الفرق مربوط ببند الفاتورة (وبند الإذن) كما رُحّل على 5100.
        self.assertEqual(line.price_variance, variance)
        self.assertEqual(self._gl("5100"), variance)
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5200"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal(grn_cost) * 10)
        self.assertEqual(self._gl("2020"), Decimal("0"))
        self.assertEqual(self._gl("2000"), -Decimal(invoice_cost) * 10)

        def _return(qty):
            pr = PurchaseReturn.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                purchase_invoice=invoice,
                number=f"PR-VAR-{self._seq}-{qty}",
                return_date=self.today,
            )
            pr.lines.create(
                product=product,
                invoice_line=line,
                quantity=Decimal(qty),
                unit_cost=Decimal(invoice_cost),
                tax_rate=Decimal("0"),
            )
            return post_purchase_return(pr, user=self.user)

        # مرتجع جزئي 4: يُعكَس 4/10 من الفرق من 5100 وحده.
        pr = _return("4")
        self.assertEqual(pr.lines.get().removed_cost, Decimal(grn_cost) * 4)
        self.assertEqual(self._gl("5100"), variance * Decimal("0.6"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5200"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal(grn_cost) * 6)
        self.assertEqual(self._gl("2000"), -Decimal(invoice_cost) * 6)
        stock = Stock.objects.get(branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("6"))
        if method == "AVG":
            self.assertEqual(stock.average_cost, Decimal(grn_cost))

        # مرتجع الباقي 6: 5100 يعود صفرًا بالضبط.
        _return("6")
        self.assertEqual(self._gl("5100"), Decimal("0"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("5200"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("0"))
        self.assertEqual(self._gl("2000"), Decimal("0"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("0"))

    def test_fifo_invoice_price_higher_than_receipt(self):
        self._scenario("FIFO", "90", "100")

    def test_fifo_invoice_price_lower_than_receipt(self):
        self._scenario("FIFO", "90", "80")

    def test_avg_invoice_price_higher_than_receipt(self):
        self._scenario("AVG", "90", "100")

    def test_avg_invoice_price_lower_than_receipt(self):
        self._scenario("AVG", "90", "80")
