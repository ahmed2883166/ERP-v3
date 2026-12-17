"""اختبارات الحزمة (ب): RFQ + مقارنة الأسعار + الترسية، وتخصيص دفعات الموردين،
واستلام التشغيلة/السيريال مع فاتورة الشراء.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.models import Supplier
from purchasing.models import (
    PurchaseOrder,
    SupplierQuote,
    SupplierRFQ,
)
from purchasing.services import (
    award_rfq,
    create_supplier_payment,
    rfq_comparison,
)
from purchasing.tests import make_company
from retail.models import Product, ProductBatch, ProductSerial
from treasury.models import TreasuryAccount


class RfqTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.product2 = Product.objects.create(
            company=cls.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("30"),
            sale_price=Decimal("60"),
            tax_rate=Decimal("0"),
        )
        cls.s1 = Supplier.objects.create(company=cls.company, name="مورد 1")
        cls.s2 = Supplier.objects.create(company=cls.company, name="مورد 2")
        cls.s3 = Supplier.objects.create(company=cls.company, name="مورد 3")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.product2.refresh_from_db()
        self.s1.refresh_from_db()
        self.s2.refresh_from_db()
        self.s3.refresh_from_db()

    def _rfq_with_quotes(self):
        rfq = SupplierRFQ.objects.create(
            company=self.company, branch=self.branch, number="RFQ-1", title="طلب اختبار", rfq_date=datetime.date.today()
        )
        from purchasing.models import SupplierQuoteLine, SupplierRFQLine

        l1 = SupplierRFQLine.objects.create(rfq=rfq, product=self.product, quantity=Decimal("10"))
        l2 = SupplierRFQLine.objects.create(rfq=rfq, product=self.product2, quantity=Decimal("5"))
        # مورد 1: أرخص إجماليًا لكن أبطأ
        q1 = SupplierQuote.objects.create(rfq=rfq, supplier=self.s1, status=SupplierQuote.Status.SENT, delivery_days=10)
        SupplierQuoteLine.objects.create(quote=q1, rfq_line=l1, unit_price=Decimal("40"))
        SupplierQuoteLine.objects.create(quote=q1, rfq_line=l2, unit_price=Decimal("25"))
        # مورد 2: أغلى
        q2 = SupplierQuote.objects.create(rfq=rfq, supplier=self.s2, status=SupplierQuote.Status.SENT, delivery_days=3)
        SupplierQuoteLine.objects.create(quote=q2, rfq_line=l1, unit_price=Decimal("45"))
        SupplierQuoteLine.objects.create(quote=q2, rfq_line=l2, unit_price=Decimal("28"))
        # مورد 3: مسودة — يُستبعد من المقارنة
        q3 = SupplierQuote.objects.create(rfq=rfq, supplier=self.s3, status=SupplierQuote.Status.DRAFT, delivery_days=1)
        SupplierQuoteLine.objects.create(quote=q3, rfq_line=l1, unit_price=Decimal("1"))
        # العروض وصلت: الطلب بحالة QUOTED ليقبل الترسية
        rfq.status = SupplierRFQ.Status.QUOTED
        rfq.save(update_fields=["status"])
        return rfq, q1, q2, q3

    def test_comparison_ranks_price_first(self):
        rfq, q1, q2, q3 = self._rfq_with_quotes()
        comp = rfq_comparison(rfq)
        self.assertEqual(comp["best_overall"]["quote_id"], q1.pk)
        # إجمالي مورد 1: 10×40 + 5×25 = 525؛ مورد 2: 450+140 = 590
        self.assertEqual(Decimal(str(comp["best_overall"]["total"])), Decimal("525"))
        # المسودة مستبعدة: كل بند له عرضان فقط
        self.assertEqual(len(comp["lines"][0]["offers"]), 2)
        # أفضل سعر للبند الأول هو مورد 1 (40 < 45)
        first_line = comp["lines"][0]
        self.assertEqual(first_line["best"]["quote_id"], q1.pk)

    def test_award_creates_draft_po_and_declines_others(self):
        rfq, q1, q2, q3 = self._rfq_with_quotes()
        order = award_rfq(rfq, quote_id=q1.pk, user=self.user)
        self.assertEqual(order.status, PurchaseOrder.Status.DRAFT)
        self.assertEqual(order.supplier_id, self.s1.pk)
        self.assertEqual(order.lines.count(), 2)
        line1 = order.lines.get(product=self.product)
        self.assertEqual(line1.unit_cost, Decimal("40"))
        self.assertEqual(line1.quantity, Decimal("10"))
        rfq.refresh_from_db()
        self.assertEqual(rfq.status, SupplierRFQ.Status.AWARDED)
        q2.refresh_from_db()
        self.assertEqual(q2.status, SupplierQuote.Status.DECLINED)
        q3.refresh_from_db()
        self.assertEqual(q3.status, SupplierQuote.Status.DRAFT)

    def test_award_via_api(self):
        rfq, q1, q2, q3 = self._rfq_with_quotes()
        resp = self.client.post(f"/api/purchasing/rfqs/{rfq.pk}/award/", {"quote": q1.pk}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["supplier"], self.s1.pk)

    def test_api_create_saves_title_and_needed_by(self):
        needed_by = datetime.date.today() + datetime.timedelta(days=7)
        resp = self.client.post(
            "/api/purchasing/rfqs/",
            {
                "branch": self.branch.pk,
                "rfq_date": self.today,
                "title": "قطع غيار خط التعبئة",
                "needed_by": str(needed_by),
                "lines": [{"product": self.product.pk, "quantity": "3"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["title"], "قطع غيار خط التعبئة")
        self.assertEqual(resp.data["needed_by"], str(needed_by))
        rfq = SupplierRFQ.objects.get(pk=resp.data["id"])
        self.assertEqual(rfq.title, "قطع غيار خط التعبئة")
        self.assertEqual(rfq.needed_by, needed_by)

    def test_api_create_without_title_still_accepted(self):
        # نموذج الواجهة لا يرسل عنوانًا: الإنشاء يبقى ناجحًا كما كان.
        resp = self.client.post(
            "/api/purchasing/rfqs/",
            {
                "branch": self.branch.pk,
                "rfq_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SupplierRFQ.objects.get(pk=resp.data["id"]).title, "")


class SupplierAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد اختبار")
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _post_purchase_invoice(self, qty="2"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_payment_allocations_feed_payment_status(self):
        inv1 = self._post_purchase_invoice(qty="2")  # 100
        inv2 = self._post_purchase_invoice(qty="4")  # 200
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal("250"),
            allocations=[
                {"invoice": inv1["id"], "amount": Decimal("100")},
                {"invoice": inv2["id"], "amount": Decimal("150")},
            ],
            confirm_negative_treasury=True,
        )
        self.assertEqual(payment.allocations.count(), 2)
        resp = self.client.get(f"/api/purchasing/invoices/{inv1['id']}/")
        self.assertEqual(resp.data["payment_status"], "paid")
        resp = self.client.get(f"/api/purchasing/invoices/{inv2['id']}/")
        self.assertEqual(resp.data["payment_status"], "partial")
        self.assertEqual(Decimal(resp.data["remaining_amount"]), Decimal("50"))

    def test_payment_over_allocation_refused(self):
        inv1 = self._post_purchase_invoice(qty="2")  # 100
        with self.assertRaises(ValueError):
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                payment_date=datetime.date.today(),
                amount=Decimal("150"),
                allocations=[
                    {"invoice": inv1["id"], "amount": Decimal("150")},
                ],
            )


class PurchaseTrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد اختبار")
        cls.batch_product = Product.objects.create(
            company=cls.company,
            name="صنف تشغيلة",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.serial_product = Product.objects.create(
            company=cls.company,
            name="صنف سيريال",
            sku="S1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.serial_product.refresh_from_db()

    def _post_invoice(self, lines):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": lines,
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        return resp

    def test_batch_receipt_creates_batch(self):
        resp = self._post_invoice(
            [
                {
                    "product": self.batch_product.pk,
                    "quantity": "5",
                    "unit_cost": "50",
                    "tax_rate": "0",
                    "batch_number": "B-100",
                    "expiry_date": str(datetime.date.today() + datetime.timedelta(days=180)),
                }
            ]
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        batch = ProductBatch.objects.get(batch_number="B-100")
        self.assertEqual(batch.quantity, Decimal("5"))
        self.assertEqual(batch.product_id, self.batch_product.pk)

    def test_batch_receipt_without_number_refused(self):
        resp = self._post_invoice(
            [
                {
                    "product": self.batch_product.pk,
                    "quantity": "5",
                    "unit_cost": "50",
                    "tax_rate": "0",
                }
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_serial_receipt_creates_serials(self):
        resp = self._post_invoice(
            [
                {
                    "product": self.serial_product.pk,
                    "quantity": "2",
                    "unit_cost": "50",
                    "tax_rate": "0",
                    "serial_numbers": ["SN-1", "SN-2"],
                }
            ]
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            ProductSerial.objects.filter(product=self.serial_product, status=ProductSerial.Status.AVAILABLE).count(), 2
        )

    def test_serial_count_must_equal_quantity(self):
        resp = self._post_invoice(
            [
                {
                    "product": self.serial_product.pk,
                    "quantity": "2",
                    "unit_cost": "50",
                    "tax_rate": "0",
                    "serial_numbers": ["SN-1"],
                }
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
