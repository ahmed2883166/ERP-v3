"""حارس منتج إذن التسليم: المنتج مشتق من بند أمر البيع دائمًا."""

from decimal import Decimal

from accounting.models import JournalEntry
from core.models import Branch
from retail.models import DeliveryNote, Product, Stock, StockMovement
from retail.services import post_delivery_note
from retail.tests_bundle_b import BundleBBase


class DeliveryNoteProductGuardTests(BundleBBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_product = Product.objects.create(
            company=cls.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("70"),
            sale_price=Decimal("140"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.other_product,
            quantity=Decimal("10"),
        )

    def setUp(self):
        super().setUp()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_product.refresh_from_db()

    def _body(self, order, line, **line_kwargs):
        return {
            "branch": self.branch.pk,
            "sales_order": order.pk,
            "delivery_date": self.today,
            "lines": [{"order_line": line.pk, "quantity": "3", **line_kwargs}],
        }

    def test_different_product_rejected_without_movement_or_journal(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        resp = self.client.post(
            "/api/retail/delivery-notes/",
            self._body(order, line, product=self.other_product.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(DeliveryNote.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.filter(source_type="delivery_note").count(), 0)
        self.assertEqual(self._stock(), Decimal("10"))
        other_stock = Stock.objects.get(branch=self.branch, product=self.other_product)
        self.assertEqual(other_stock.quantity, Decimal("10"))
        line.refresh_from_db()
        self.assertEqual(line.delivered_quantity, Decimal("0"))

    def test_omitted_product_derived_from_order_line(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        resp = self.client.post(
            "/api/retail/delivery-notes/",
            self._body(order, line),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["product"], self.product.pk)
        resp = self.client.post(f"/api/retail/delivery-notes/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("7"))

    def test_branch_and_order_line_mismatch_rejected(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        body = self._body(order, line, product=self.product.pk)
        body["branch"] = other_branch.pk
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

        other_order = self._confirmed_order(qty="5")
        body = self._body(other_order, line, product=self.product.pk)
        resp = self.client.post("/api/retail/delivery-notes/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(DeliveryNote.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.filter(source_type="delivery_note").count(), 0)

    def test_corrupted_product_blocked_at_posting_without_effect(self):
        order = self._confirmed_order(qty="10")
        line = order.lines.first()
        resp = self.client.post(
            "/api/retail/delivery-notes/",
            self._body(order, line, product=self.product.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        note = DeliveryNote.objects.get(pk=resp.data["id"])
        # تجاوز حارس النموذج كما لو فسدت البيانات خارج المسار الطبيعي.
        note.lines.update(product=self.other_product)
        with self.assertRaises(ValueError):
            post_delivery_note(note, created_by=self.user)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.filter(source_type="delivery_note").count(), 0)
        self.assertEqual(self._stock(), Decimal("10"))
        other_stock = Stock.objects.get(branch=self.branch, product=self.other_product)
        self.assertEqual(other_stock.quantity, Decimal("10"))
