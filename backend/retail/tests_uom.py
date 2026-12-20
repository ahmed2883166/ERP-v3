"""اختبارات وحدات القياس ومعامل التحويل (طلب أحمد ٢٠ ديسمبر ٢٠٢٦).

القاعدة المحفوظة في كل اختبار هنا: الكمية على السطر بوحدة الإدخال (كرتونة)،
وكمية المخزون وطبقات التكلفة بالوحدة الأساسية (قطعة)، وإجمالي السطر المالي
لا يتغيّر بالتقريب (١٢ قطعة × ٨٫٣٣٣٣٣٣ = ١٠٠٫٠٠ بالضبط).
"""

import datetime
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from partners.models import Supplier
from partners.services import create_customer_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from retail.models import (
    Product,
    ProductUnit,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    Stock,
    StockCostLayer,
    UnitOfMeasure,
)
from retail.services import post_sales_return
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from retail.uom import factor_to_base, to_base_quantity, to_base_unit_cost


class UomMathTests(SimpleTestCase):
    """تحويل الوحدة الأساسية: بلا تقريب مبكر، والتقريب على إجمالي السطر."""

    def test_factor_twelve_keeps_line_total_exact(self):
        factor = Decimal("12")
        unit_cost = Decimal("100")  # سعر الكرتونة
        base_cost = to_base_unit_cost(unit_cost, factor)
        # تكلفة القطعة بدقة أعلى من القرش — لا ٨٫٣٣
        self.assertEqual(base_cost, Decimal("100") / Decimal("12"))
        self.assertNotEqual(base_cost, Decimal("8.33"))
        # وإجمالي ١٢ قطعة = ١٠٠ بالضبط
        total = (to_base_quantity(Decimal("1"), factor) * base_cost).quantize(Decimal("0.01"))
        self.assertEqual(total, Decimal("100.00"))

    def test_fractional_carton_quantity(self):
        # ٣٫٢٥ كرتونة = ٣٩ قطعة (الكمية الأساسية تُخزَّن بثلاث منازل)
        self.assertEqual(to_base_quantity(Decimal("3.25"), Decimal("12")), Decimal("39.000"))

    def test_unit_without_factor_is_identity(self):
        self.assertEqual(to_base_quantity(Decimal("7"), Decimal("1")), Decimal("7.000"))
        self.assertEqual(to_base_unit_cost(Decimal("15"), Decimal("1")), Decimal("15"))


class UomBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.today = str(datetime.date.today())
        cls.piece = UnitOfMeasure.objects.create(company=cls.company, name="قطعة")
        cls.carton = UnitOfMeasure.objects.create(company=cls.company, name="كرتونة")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بالكرتونة",
            sku="UOM-1",
            unit="قطعة",
            base_unit=cls.piece,
            purchase_price=Decimal("8.3333"),
            sale_price=Decimal("12"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.product_unit = ProductUnit.objects.create(
            product=cls.product,
            unit=cls.carton,
            factor=Decimal("12"),
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد وحدات")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل وحدات", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product.refresh_from_db()

    def _stock_qty(self):
        row = Stock.objects.filter(branch=self.branch, product=self.product).first()
        return row.quantity if row else Decimal("0")

    def _buy_cartons(self, quantity="3", unit_cost="100"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": quantity,
                    "unit": self.carton.pk,
                    "unit_cost": unit_cost,
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _sell(self, quantity="5", unit=None, price="12"):
        line = {"product": self.product.pk, "quantity": quantity, "price": price}
        if unit is not None:
            line["unit"] = unit.pk
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [line],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]


class UomPurchaseTests(UomBase):
    def test_carton_purchase_stocks_base_units(self):
        invoice_id = self._buy_cartons("3", "100")
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        line = invoice.lines.get()
        # الكمية بوحدة الإدخال محفوظة كما أدخلها المستخدم
        self.assertEqual(line.quantity, Decimal("3"))
        self.assertEqual(line.unit_id, self.carton.pk)
        self.assertEqual(line.unit_factor, Decimal("12"))
        self.assertEqual(line.base_quantity(), Decimal("36.000"))
        # المخزون بالوحدة الأساسية: ٣ كراتين = ٣٦ قطعة
        self.assertEqual(self._stock_qty(), Decimal("36.000"))
        # المال: إجمالي البند ٣٠٠ كما أدخله، لا ٣٦ × ١٠٠
        self.assertEqual(line.line_total, Decimal("300"))
        # الطبقات بقيمة ٣٠٠ بالضبط (فرق التقريب لا يتراكم)
        layers_total = sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=self.product)),
            Decimal("0"),
        ).quantize(Decimal("0.01"))
        self.assertEqual(layers_total, Decimal("300.00"))

    def test_factor_snapshot_survives_later_change(self):
        invoice_id = self._buy_cartons("1", "100")
        self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/")
        # تغيير معامل الكرتونة بعد الترحيل لا يغيّر مستندًا قديمًا
        self.product_unit.factor = Decimal("10")
        self.product_unit.save(update_fields=["factor"])
        line = PurchaseInvoiceLine.objects.get(invoice_id=invoice_id)
        self.assertEqual(line.unit_factor, Decimal("12"))
        self.assertEqual(line.base_quantity(), Decimal("12.000"))
        self.assertEqual(self._stock_qty(), Decimal("12.000"))

    def test_unknown_unit_on_line_refused(self):
        other = UnitOfMeasure.objects.create(company=self.company, name="صندوق")
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "1",
                    "unit": other.pk,
                    "unit_cost": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class UomSalesTests(UomBase):
    def _buy_and_post(self, quantity="3", unit_cost="100"):
        invoice_id = self._buy_cartons(quantity, unit_cost)
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_sell_pieces_from_carton_stock(self):
        self._buy_and_post()
        invoice_id = self._sell("5", unit=self.piece, price="12")
        resp = submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock_qty(), Decimal("31.000"))
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.total, Decimal("60"))
        # تكلفة القطعة من الطبقة: ١٠٠/١٢، فتكلفة ٥ قطع ≈ ٤١٫٦٧
        self.assertEqual(invoice.lines.get().cogs_amount, Decimal("41.67"))

    def test_sell_by_carton_converts_stock_and_price(self):
        self._buy_and_post()
        invoice_id = self._sell("1", unit=self.carton, price="150")
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        line = invoice.lines.get()
        self.assertEqual(line.quantity, Decimal("1"))
        self.assertEqual(line.base_quantity(), Decimal("12.000"))
        self.assertEqual(invoice.total, Decimal("150"))
        self.assertEqual(self._stock_qty(), Decimal("24.000"))

    def test_sales_return_in_cartons_restores_base_units(self):
        self._buy_and_post()
        invoice_id = self._sell("1", unit=self.carton, price="150")
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(self._stock_qty(), Decimal("24.000"))
        invoice_line = SalesInvoiceLine.objects.get(invoice_id=invoice_id)
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice_id=invoice_id,
            return_date=self.today,
        )
        sales_return.lines.create(
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("1"),
            unit=self.carton,
            unit_factor=Decimal("12"),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.status, SalesReturn.Status.POSTED)
        self.assertEqual(sales_return.lines.get().base_quantity(), Decimal("12.000"))
        # إعادة ١٢ قطعة للمخزون بالوحدة الأساسية
        self.assertEqual(self._stock_qty(), Decimal("36.000"))


class UomScreenApiTests(UomBase):
    def test_units_screen_lists_and_creates(self):
        resp = self.client.get(f"/api/retail/units/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = {row["name"] for row in resp.data["results"]}
        self.assertIn("كرتونة", names)
        resp = self.client.post("/api/retail/units/", {"company": self.company.pk, "name": "كيلو"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # الاسم المكرر في نفس الشركة مرفوض
        resp = self.client.post("/api/retail/units/", {"company": self.company.pk, "name": "كيلو"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_product_unit_factor_must_be_positive(self):
        resp = self.client.post(
            "/api/retail/product-units/",
            {"product": self.product.pk, "unit": self.piece.pk, "factor": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_product_units_listed_for_product(self):
        resp = self.client.get(f"/api/retail/product-units/?product={self.product.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["factor"]), Decimal("12"))

    def test_factor_resolved_server_side(self):
        unit, factor = None, None
        from retail.uom import resolve_line_unit

        unit, factor = resolve_line_unit(self.product, self.carton)
        self.assertEqual(factor, Decimal("12"))
        with self.assertRaises(ValueError):
            factor_to_base(self.product, UnitOfMeasure.objects.create(company=self.company, name="علبة"))
