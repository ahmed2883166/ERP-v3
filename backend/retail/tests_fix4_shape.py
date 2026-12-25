"""شكل الدفعة الرابعة: فاتورة بيع حديثة + كارت صنف.

سيناريو محاسبي بأرقام النموذج المعتمد: سطور 65,000 − خصم عميل 5%
(3,250) = 61,750 + ضريبة 14% (8,645) = 70,395 — مع مرجع PO وبائع
وشروط محفوظة على المستند، وكارت صنف بحركات ورصيد بعد وربحية.
"""

import base64
import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from partners.models import Customer
from retail.models import Product, SalesInvoice, Stock, StockMovement
from retail.tests import make_company
from warehouses.models import Warehouse

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


class Fix4ShapeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.salesman = User.objects.create_user(
            username="salesman",
            password="pass12345",
            first_name="محمود",
            last_name="سامي",
            company=cls.company,
            branch=cls.branch,
        )
        cls.customer = Customer.objects.create(
            company=cls.company, name="شركة النور للبلاستيك", discount_percent=Decimal("5")
        )
        cls.products = [
            Product.objects.create(
                company=cls.company,
                name=name,
                sku=sku,
                sale_price=Decimal(price),
                purchase_price=Decimal(cost),
                tax_rate=Decimal("14"),
            )
            for name, sku, price, cost in [
                ("كرتون مضلع 5 طبقات", "100214", "45", "32"),
                ("ورق كرافت 80 جرام", "100317", "120", "88"),
                ("شريط لاصق شفاف 48 مم", "100402", "18.50", "11"),
            ]
        ]
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="MAIN", name="المخزن الرئيسي", is_default=True
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_invoice(self, **extra):
        payload = {
            "company": self.company.pk,
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": str(self.today),
            "payment_method": "CREDIT",
            "po_reference": "PO-8841",
            "terms": "السداد خلال 14 يوم من الاستلام",
            "notes": "التسليم على دفعتين بمخزن العميل",
            "salesman": self.salesman.pk,
            "lines": [
                {"product": self.products[0].pk, "quantity": "500", "price": "45"},
                {"product": self.products[1].pk, "quantity": "200", "price": "120"},
                {"product": self.products[2].pk, "quantity": "1000", "price": "18.50"},
            ],
        }
        payload.update(extra)
        return self.client.post("/api/retail/invoices/", payload, format="json")

    def test_invoice_totals_po_terms_salesman(self):
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.subtotal, Decimal("65000.00"))
        self.assertEqual(invoice.discount_total, Decimal("3250.00"))
        self.assertEqual(invoice.tax_total, Decimal("8645.00"))
        self.assertEqual(invoice.total, Decimal("70395.00"))
        self.assertEqual(invoice.po_reference, "PO-8841")
        self.assertEqual(invoice.terms, "السداد خلال 14 يوم من الاستلام")
        self.assertEqual(invoice.salesman_id, self.salesman.pk)
        self.assertEqual(resp.data["salesman_name"], "محمود سامي")

    def test_salesman_from_other_company_rejected(self):
        # make_company ثانية تصطدم باسم admin الفريد عالميًا — شركة أخرى فقط تكفي.
        from core.services import create_company_with_setup
        from core.testing import unique_company_name

        other_company = create_company_with_setup(name=unique_company_name())
        outsider = User.objects.create_user(username="outsider", password="pass12345", company=other_company)
        resp = self._create_invoice(salesman=outsider.pk)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_salesmen_and_next_number(self):
        resp = self.client.get(f"/api/retail/invoices/salesmen/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = {row["name"] for row in resp.data}
        self.assertIn("محمود سامي", names)
        resp = self.client.get(f"/api/retail/invoices/next-number/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertRegex(resp.data["next_number"], r"^INV-\d{5}$")

    def test_product_image_upload_and_reject_svg(self):
        product = self.products[0]
        resp = self.client.post(
            f"/api/retail/products/{product.pk}/image/?company={self.company.pk}",
            {"file": SimpleUploadedFile("p.png", PNG_1PX, content_type="image/png")},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["has_image"])
        resp = self.client.get(f"/api/retail/products/{product.pk}/image/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/png")
        resp = self.client.post(
            f"/api/retail/products/{product.pk}/image/?company={self.company.pk}",
            {"file": SimpleUploadedFile("p.svg", b"<svg onload=alert(1)>", content_type="image/svg+xml")},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_item_card_movements_balance_and_totals(self):
        product = self.products[0]
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            quantity=Decimal("1240"),
            book_value=Decimal("39680"),
        )
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
            quantity=Decimal("1740"),
            unit_cost=Decimal("32"),
            movement_date=self.today - datetime.timedelta(days=2),
            source_type="purchase_invoice",
            source_id="91",
        )
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            kind=StockMovement.Kind.SALE,
            quantity=Decimal("-500"),
            unit_cost=Decimal("32"),
            movement_date=self.today - datetime.timedelta(days=1),
            source_type="sales_invoice",
            source_id="7",
        )
        resp = self.client.get(f"/api/retail/products/{product.pk}/item-card/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data
        self.assertEqual(data["product"]["sku"], "100214")
        self.assertEqual(Decimal(data["totals"]["quantity"]), Decimal("1240"))
        self.assertEqual(Decimal(data["totals"]["quantity_in"]), Decimal("1740"))
        self.assertEqual(Decimal(data["totals"]["quantity_out"]), Decimal("500"))
        self.assertEqual(len(data["stock_by_warehouse"]), 1)
        self.assertEqual(Decimal(data["stock_by_warehouse"][0]["value"]), Decimal("39680"))
        # الأحدث أولًا، والرصيد بعد الحركة تراكمي من أول حركة.
        self.assertEqual(data["movements"][0]["direction"], "out")
        self.assertEqual(Decimal(data["movements"][0]["balance_after"]), Decimal("1240"))
        self.assertEqual(Decimal(data["movements"][1]["balance_after"]), Decimal("1740"))
        # فلتر الصادر فقط لا يعيد حساب الرصيد من الصفر.
        resp = self.client.get(f"/api/retail/products/{product.pk}/item-card/?company={self.company.pk}&direction=out")
        self.assertEqual(len(resp.data["movements"]), 1)
        self.assertEqual(Decimal(resp.data["movements"][0]["balance_after"]), Decimal("1240"))

    def test_item_card_movement_source_is_invoice_number(self):
        # ترحيل البيع يكتب source_id برقم الفاتورة (INV-00001) لا معرفها —
        # الكارت يجب أن يحلّه بالرقم لا أن ينهار 500 على pk__in غير رقمي.
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        invoice.number = "INV-00001"
        invoice.status = SalesInvoice.Status.POSTED
        invoice.save(update_fields=["number", "status"])
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.products[0],
            kind=StockMovement.Kind.SALE,
            quantity=Decimal("-500"),
            unit_cost=Decimal("32"),
            movement_date=self.today,
            source_type="sales_invoice",
            source_id="INV-00001",
        )
        resp = self.client.get(f"/api/retail/products/{self.products[0].pk}/item-card/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        movement = resp.data["movements"][0]
        self.assertEqual(movement["document"], "INV-00001")
        self.assertEqual(movement["partner_name"], "شركة النور للبلاستيك")
        self.assertEqual(resp.data["buyers"][0]["partner_name"], "شركة النور للبلاستيك")
