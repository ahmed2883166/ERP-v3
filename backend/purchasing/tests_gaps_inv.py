"""اختبارات فجوات المشتريات: إذن استلام GRN + سياسة شراء الفرع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from partners.services import create_supplier_with_opening
from purchasing.models import (
    BranchPurchasePolicy,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice, reverse_goods_receipt
from purchasing.tests import make_approver, make_company
from retail.models import Product, Stock


def _journal_amounts(entry):
    rows = {}
    for line in JournalLine.objects.filter(entry=entry).select_related("account"):
        rows[line.account.code] = (line.debit, line.credit)
    return rows


class GoodsReceiptTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد اختبار", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _approved_order(self, qty="10", unit_cost="50"):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseOrder.objects.get(pk=order_id)

    def _create_grn(self, order, qty="10"):
        pol = order.lines.get()
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": self.today,
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": pol.pk, "received_quantity": qty}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return GoodsReceiptNote.objects.get(pk=resp.data["id"])

    def _stock_qty(self):
        rows = Stock.objects.filter(branch=self.branch, product=self.product)
        return sum((r.quantity for r in rows), Decimal("0"))

    def test_grn_post_receives_stock_without_supplier_payable(self):
        order = self._approved_order()
        grn = post_goods_receipt(self._create_grn(order, "10"), user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("10"))
        rows = _journal_amounts(grn.journal_entry)
        self.assertEqual(rows["1200"], (Decimal("500.00"), Decimal("0")))
        self.assertEqual(rows["2020"], (Decimal("0"), Decimal("500.00")))
        self.assertNotIn("2000", rows)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        self.assertEqual(order.lines.get().received_quantity, Decimal("10"))

    def test_invoice_linked_to_grn_no_double_stock_and_clears_grni(self):
        order = self._approved_order()
        grn = post_goods_receipt(self._create_grn(order, "10"), user=self.user)
        grl = grn.lines.get()
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "goods_receipt": grn.pk,
                "invoice_date": self.today,
                "lines": [
                    {
                        "product": self.product.pk,
                        "purchase_order_line": order.lines.get().pk,
                        "goods_receipt_line": grl.pk,
                        "quantity": "10",
                        "unit_cost": "50",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        post_purchase_invoice(invoice, user=self.user)
        # لا استلام ثانٍ: المخزون كما هو.
        self.assertEqual(self._stock_qty(), Decimal("10"))
        rows = _journal_amounts(invoice.journal_entry)
        self.assertEqual(rows["2020"], (Decimal("500.00"), Decimal("0")))
        self.assertEqual(rows["2000"], (Decimal("0"), Decimal("500.00")))
        self.assertNotIn("1200", rows)
        grl.refresh_from_db()
        self.assertEqual(grl.invoiced_quantity, Decimal("10"))

    def test_invoicing_more_than_received_refused(self):
        order = self._approved_order(qty="10")
        grn = post_goods_receipt(self._create_grn(order, "6"), user=self.user)
        grl = grn.lines.get()
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-T-OVER",
            invoice_date=datetime.date.today(),
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grl,
            quantity=Decimal("7"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            post_purchase_invoice(invoice, user=self.user)

    def test_duplicate_grn_lines_cannot_over_invoice_in_aggregate(self):
        order = self._approved_order(qty="10")
        grn = post_goods_receipt(self._create_grn(order, "10"), user=self.user)
        grl = grn.lines.get()
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-T-DUP",
            invoice_date=datetime.date.today(),
        )
        for _ in range(2):
            invoice.lines.create(
                product=self.product,
                purchase_order_line=order.lines.get(),
                goods_receipt_line=grl,
                quantity=Decimal("7"),
                unit_cost=Decimal("50"),
                tax_rate=Decimal("0"),
            )
        with self.assertRaises(ValueError):
            post_purchase_invoice(invoice, user=self.user)

    def test_partial_grn_then_direct_invoice_cannot_double_receive(self):
        order = self._approved_order(qty="10")
        post_goods_receipt(self._create_grn(order, "6"), user=self.user)
        # فاتورة مباشرة بـ 10 تتجاوز المتبقي غير المستلم (4) — تُرفض.
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="PI-T-DIRECT",
            invoice_date=datetime.date.today(),
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            post_purchase_invoice(invoice, user=self.user)
        # والمباشرة بالمتبقي 4 تعمل وتستلم.
        invoice.lines.all().delete()
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # بند ورقة القرار ٢: الفاتورة لا تستلم بضاعة لم يصل إذنها. المخزون
        # يفضل ٦، وقيمة الأربعة المفوترة تُعلَّق على 2020 حتى إذن الاستلام.
        self.assertEqual(self._stock_qty(), Decimal("6"))
        invoice_rows = _journal_amounts(invoice.journal_entry)
        self.assertEqual(invoice_rows["2020"], (Decimal("200.00"), Decimal("0")))
        self.assertNotIn("1200", invoice_rows)
        post_goods_receipt(self._create_grn(order, "4"), user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("10"))

    def test_direct_invoice_without_grn_still_works(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "3", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock_qty(), Decimal("3"))

    def test_grn_over_receipt_refused_and_reverse(self):
        order = self._approved_order(qty="10")
        with self.assertRaises(ValueError):
            post_goods_receipt(self._create_grn(order, "11"), user=self.user)
        grn = post_goods_receipt(self._create_grn(order, "10"), user=self.user)
        reverse_goods_receipt(grn, user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("0"))
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)
        self.assertEqual(order.lines.get().received_quantity, Decimal("0"))

    def test_grn_reverse_refused_after_invoicing(self):
        order = self._approved_order()
        grn = post_goods_receipt(self._create_grn(order, "10"), user=self.user)
        grl = grn.lines.get()
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-T-REV",
            invoice_date=datetime.date.today(),
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grl,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        with self.assertRaises(ValueError):
            reverse_goods_receipt(grn, user=self.user)


class BranchPurchasePolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد مسموح", opening_balance=0)
        cls.other_supplier = create_supplier_with_opening(company=cls.company, name="مورّد آخر", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_supplier.refresh_from_db()
        self.supplier.refresh_from_db()

    def _order_body(self, supplier):
        return {
            "branch": self.branch.pk,
            "supplier": supplier.pk,
            "order_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
        }

    def _invoice_body(self, supplier):
        return {
            "branch": self.branch.pk,
            "supplier": supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
        }

    def test_no_policy_unrestricted(self):
        resp = self.client.post("/api/purchasing/orders/", self._order_body(self.other_supplier), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post("/api/purchasing/invoices/", self._invoice_body(self.other_supplier), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_disabled_policy_refuses_order_and_invoice(self):
        BranchPurchasePolicy.objects.create(company=self.company, branch=self.branch, purchasing_enabled=False)
        resp = self.client.post("/api/purchasing/orders/", self._order_body(self.supplier), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معطّل", str(resp.content, "utf-8"))
        resp = self.client.post("/api/purchasing/invoices/", self._invoice_body(self.supplier), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_allowed_suppliers_restriction(self):
        policy = BranchPurchasePolicy.objects.create(company=self.company, branch=self.branch, purchasing_enabled=True)
        policy.allowed_suppliers.add(self.supplier)
        resp = self.client.post("/api/purchasing/orders/", self._order_body(self.other_supplier), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير مسموح", str(resp.content, "utf-8"))
        resp = self.client.post("/api/purchasing/orders/", self._order_body(self.supplier), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post("/api/purchasing/invoices/", self._invoice_body(self.other_supplier), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_policy_api_crud(self):
        resp = self.client.post(
            "/api/purchasing/branch-purchase-policies/",
            {
                "branch": self.branch.pk,
                "purchasing_enabled": True,
                "allowed_suppliers": [self.supplier.pk],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["allowed_supplier_names"], ["مورّد مسموح"])


class GrnWarehouseReturnTests(GoodsReceiptTests):
    def test_return_from_non_default_grn_warehouse(self):
        """GRN إلى مخزن غير افتراضي + مرتجع: طبقة المخزن نفسه تُخصم،
        لا المخزن الافتراضي (كان يفشل لعدم وجود الطبقة هناك)."""
        from purchasing.models import PurchaseReturn, PurchaseReturnLine
        from purchasing.services import post_purchase_return
        from retail.models import StockCostLayer
        from warehouses.models import Warehouse

        other = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-2", name="مخزن ثانٍ", is_default=False
        )
        order = self._approved_order()
        grn = self._create_grn(order, "10")
        grn.warehouse = other
        grn.save(update_fields=["warehouse"])
        post_goods_receipt(grn, user=self.user)
        grl = grn.lines.get()
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "goods_receipt": grn.pk,
                "invoice_date": self.today,
                "lines": [
                    {
                        "product": self.product.pk,
                        "purchase_order_line": order.lines.get().pk,
                        "goods_receipt_line": grl.pk,
                        "quantity": "10",
                        "unit_cost": "50",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = PurchaseInvoice.objects.get(pk=resp.data["id"])
        post_purchase_invoice(invoice, user=self.user)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-GRN-WH",
            return_date=datetime.date.today(),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, warehouse=other, product=self.product).quantity,
            Decimal("6"),
        )
        self.assertEqual(
            StockCostLayer.objects.get(
                company=self.company, branch=self.branch, warehouse=other, product=self.product
            ).quantity,
            Decimal("6"),
        )
        # المخزن الافتراضي لم يمسّه المرتجع.
        default_stock = Stock.objects.filter(
            company=self.company, branch=self.branch, product=self.product, warehouse__is_default=True
        ).first()
        self.assertTrue(default_stock is None or default_stock.quantity == 0)
